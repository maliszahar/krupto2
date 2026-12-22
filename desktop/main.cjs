const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const { spawn } = require('node:child_process');
const { randomBytes, createHmac, timingSafeEqual } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const { isAllowedApiRoute, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, parseUvicornBoundPort, readinessMatchesSpawnedProcess } = require('./security.cjs');
const { requestLocalBackend } = require('./local-backend.cjs');

let backend;
let backendPort;
let sessionToken;
let mainWindow;
let isQuitting = false;
let restartAttempts = 0;
let restartTimer;
let stableTimer;
const projectRoot = path.resolve(__dirname, '..');
const userDataPath = app.isPackaged ? app.getPath('userData') : path.join(projectRoot, '.local');
const tokenPath = path.join(userDataPath, 'session.token');
const backendLogPath = path.join(userDataPath, 'backend-start.log');
app.setName('Crypto AI Scalper Pro  2 Z');
function logBackend(message) {
  try {
    fs.mkdirSync(path.dirname(backendLogPath), { recursive: true });
    fs.appendFileSync(backendLogPath, `${new Date().toISOString()} ${message}\n`, 'utf8');
  } catch (error) {
    console.error('Could not append backend log:', error.message);
  }
}

function pythonPath() {
  const venvPython = process.platform === 'win32'
    ? path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(projectRoot, '.venv', 'bin', 'python');
  return fs.existsSync(venvPython) ? venvPython : (process.platform === 'win32' ? 'python' : 'python3');
}

function reserveLoopbackPort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(error => error ? reject(error) : resolve(port));
    });
  });
}

function waitForBoundPort(child, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    let output = '';
    const timer = setTimeout(() => finish(new Error('Backend не підтвердив bind loopback-порту за 10 секунд.')), timeoutMs);
    const onData = data => {
      output = (output + data.toString()).slice(-8192);
      const port = parseUvicornBoundPort(output);
      if (port) finish(null, port);
    };
    const onExit = (code, signal) => finish(new Error(`Backend завершився до bind (code=${code}, signal=${signal}).`));
    const finish = (error, port) => {
      clearTimeout(timer);
      child.stdout.off('data', onData);
      child.stderr.off('data', onData);
      child.off('exit', onExit);
      error ? reject(error) : resolve(port);
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', onData);
    child.once('exit', onExit);
    if (child.exitCode !== null) onExit(child.exitCode, null);
  });
}

async function waitForBackend(child, token, port, timeoutMs = 10000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (child.exitCode !== null || backend !== child) throw new Error('Дочірній backend завершився до перевірки готовності.');
    const nonce = randomBytes(32).toString('hex');
    try {
      const requestProof = createHmac('sha256', token).update(`request:${nonce}`).digest('hex');
      const { statusCode, body } = await requestLocalBackend(
        port,
        `/api/system/readiness?nonce=${nonce}`,
        { headers: { 'x-readiness-signature': requestProof } },
      );
      if (statusCode === 200) {
        const parentPidsText = Array.isArray(body.parent_pids) ? body.parent_pids.join(',') : '';
        const expected = createHmac('sha256', token).update(`response:${nonce}:${body.pid}:${parentPidsText}`).digest();
        const supplied = typeof body.proof === 'string' && /^[0-9a-f]{64}$/.test(body.proof)
          ? Buffer.from(body.proof, 'hex') : Buffer.alloc(0);
        const processMatches = readinessMatchesSpawnedProcess(body.pid, body.parent_pids, child.pid);
        const proofMatches = supplied.length === expected.length && timingSafeEqual(supplied, expected);
        if (processMatches && proofMatches && child.exitCode === null && backend === child) return;
        logBackend(`Readiness rejected: reportedPid=${String(body.pid)}, childPid=${String(child.pid)}, processMatches=${processMatches}, proofMatches=${proofMatches}, childAlive=${child.exitCode === null}, activeChild=${backend === child}.`);
        throw new Error('Readiness proof або PID не збігається з дочірнім backend. Перевірте детальний журнал для діагностики.');
      }
      logBackend(`Readiness returned HTTP ${statusCode}.`);
    } catch (error) {
      if (error.message.includes('proof') || error.message.includes('PID') || error.message.includes('завершився')) throw error;
    }
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  throw new Error('Backend не пройшов криптографічну перевірку готовності за 10 секунд.');
}

function attachBackendSupervisor(child, token) {
  let ready = false;
  child.once('exit', (code, signal) => {
    if (isQuitting || backend !== child) return;
    backend = undefined;
    backendPort = undefined;
    logBackend(`Backend exited unexpectedly (code=${code}, signal=${signal}).`);
    if (stableTimer) clearTimeout(stableTimer);
    if (ready) scheduleBackendRestart(token);
  });
  if (stableTimer) clearTimeout(stableTimer);
  stableTimer = setTimeout(() => {
    if (backend === child && ready) restartAttempts = 0;
  }, 60000);
  return () => { ready = true; };
}

async function launchBackend(token) {
  const port = await reserveLoopbackPort();
  const child = spawn(pythonPath(), ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', String(port), '--no-access-log'], {
    cwd: projectRoot,
    env: { ...process.env, PYTHONPATH: projectRoot, SESSION_TOKEN: token, PYTHONUTF8: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  backend = child;
  backendPort = undefined;
  child.stdout.on('data', data => logBackend(data.toString().trimEnd()));
  child.stderr.on('data', data => logBackend(data.toString().trimEnd()));
  child.once('error', error => logBackend(`Backend process error: ${error.message}`));
  const markBackendReady = attachBackendSupervisor(child, token);
  try {
    const boundPort = await waitForBoundPort(child);
    if (boundPort !== port) throw new Error('Uvicorn повідомив неочікуваний loopback-порт.');
    await waitForBackend(child, token, boundPort);
    backendPort = boundPort;
    markBackendReady();
  } catch (error) {
    if (backend === child) {
      backend = undefined;
      backendPort = undefined;
    }
    if (child.exitCode === null && !child.killed) child.kill();
    throw error;
  }
}

function scheduleBackendRestart(token) {
  if (isQuitting || restartTimer) return;
  if (restartAttempts >= 5) {
    const message = `Backend не відновився після п'яти спроб. Перегляньте журнал:\n${backendLogPath}`;
    logBackend(message);
    dialog.showErrorBox('Crypto AI Scalper Pro  2 Z — помилка сервера', message);
    app.quit();
    return;
  }
  const delayMs = restartDelayMs(restartAttempts);
  restartAttempts += 1;
  logBackend(`Scheduled backend restart attempt ${restartAttempts}/5 in ${delayMs} ms.`);
  restartTimer = setTimeout(async () => {
    restartTimer = undefined;
    try {
      await launchBackend(token);
      logBackend('Backend recovered and passed authenticated readiness.');
    } catch (error) {
      logBackend(`Backend restart attempt failed: ${error.message}`);
      scheduleBackendRestart(token);
    }
  }, delayMs);
}

async function startBackend() {
  fs.mkdirSync(userDataPath, { recursive: true });
  fs.writeFileSync(tokenPath, randomBytes(32).toString('hex'), { mode: 0o600, flag: 'w' });
  const token = fs.readFileSync(tokenPath, 'utf8').trim();
  sessionToken = token;
  let lastError;
  for (let attempt = 0; attempt < 5; attempt += 1) {
    try {
      await launchBackend(token);
      return;
    } catch (error) {
      lastError = error;
      logBackend(`Initial backend start ${attempt + 1}/5 failed: ${error.message}`);
      if (attempt < 4) await new Promise(resolve => setTimeout(resolve, 1000 * (2 ** attempt)));
    }
  }
  throw new Error(`Не вдалося запустити локальний сервер: ${lastError?.message || 'невідома помилка'}. Журнал: ${backendLogPath}`);
}

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440, height: 960, minWidth: 860, minHeight: 650,
    backgroundColor: '#090d14', show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  mainWindow.once('ready-to-show', () => mainWindow.show());
  const devOrigin = process.env.VITE_DEV_SERVER_URL ? new URL(process.env.VITE_DEV_SERVER_URL).origin : null;
  const csp = process.env.VITE_DEV_SERVER_URL
    ? buildDevelopmentCsp(devOrigin)
    : "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'";
  mainWindow.webContents.session.webRequest.onHeadersReceived((details, callback) => {
    callback({ responseHeaders: { ...details.responseHeaders, 'Content-Security-Policy': [csp] } });
  });
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  mainWindow.webContents.on('will-navigate', (event, url) => {
    const packagedIndex = path.join(projectRoot, 'dist', 'index.html');
    if (!isAllowedNavigation(url, devOrigin, packagedIndex)) event.preventDefault();
  });
  if (process.env.VITE_DEV_SERVER_URL) await mainWindow.loadURL(process.env.VITE_DEV_SERVER_URL);
  else await mainWindow.loadFile(path.join(projectRoot, 'dist', 'index.html'));
}

ipcMain.handle('market:get', async (event, route) => {
  if (event.sender !== mainWindow?.webContents) throw new Error('Запит надійшов не з основного вікна.');
  if (!isAllowedApiRoute(route)) {
    throw new Error('Цей запит не дозволений.');
  }
  const child = backend;
  const port = backendPort;
  const token = sessionToken;
  if (!child || child.exitCode !== null || !port || !token) throw new Error('Власний локальний backend наразі недоступний.');
  const { statusCode, body } = await requestLocalBackend(port, route, {
    headers: { 'x-session-token': token },
    timeoutMs: 8000,
  });
  if (backend !== child || child.exitCode !== null || backendPort !== port) throw new Error('Власний backend завершився під час запиту.');
  if (statusCode < 200 || statusCode >= 300) throw new Error(body.detail || `Помилка локального сервера (${statusCode}).`);
  return body;
});

app.whenReady().then(async () => {
  try {
    await startBackend();
    await createWindow();
  } catch (error) {
    logBackend(`Application startup failed: ${error.message}`);
    dialog.showErrorBox('Crypto AI Scalper Pro  2 Z — не вдалося запустити', `${error.message}\n\nДокладний журнал: ${backendLogPath}`);
    app.quit();
  }
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('before-quit', () => {
  isQuitting = true;
  if (restartTimer) clearTimeout(restartTimer);
  if (stableTimer) clearTimeout(stableTimer);
  if (backend && !backend.killed) backend.kill();
  try { fs.rmSync(tokenPath, { force: true }); } catch {}
  sessionToken = undefined;
  backendPort = undefined;
});
