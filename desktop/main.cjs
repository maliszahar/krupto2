const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { isAllowedApiRoute, isAllowedNavigation, restartDelayMs } = require('./security.cjs');

let backend;
let mainWindow;
let isQuitting = false;
let restartAttempts = 0;
let restartTimer;
let stableTimer;
const projectRoot = path.resolve(__dirname, '..');
const userDataPath = app.isPackaged ? app.getPath('userData') : path.join(projectRoot, '.local');
const tokenPath = path.join(userDataPath, 'session.token');
const backendLogPath = path.join(userDataPath, 'backend-start.log');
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

async function waitForBackend(token, timeoutMs = 20000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const response = await fetch('http://127.0.0.1:8765/api/system/status', {
        headers: { 'x-session-token': token },
        signal: AbortSignal.timeout(900),
      });
      if (response.status === 401) throw new Error('Порт 8765 зайнятий іншим backend або session token не збігається.');
      if (response.ok) return;
      logBackend(`Readiness returned HTTP ${response.status}.`);
    } catch (error) {
      if (error.message.includes('Порт 8765')) throw error;
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error('Backend не відповів на авторизовану перевірку готовності за 20 секунд.');
}

function attachBackendSupervisor(child, token) {
  child.once('exit', (code, signal) => {
    if (isQuitting || backend !== child) return;
    backend = undefined;
    logBackend(`Backend exited unexpectedly (code=${code}, signal=${signal}).`);
    if (stableTimer) clearTimeout(stableTimer);
    scheduleBackendRestart(token);
  });
  if (stableTimer) clearTimeout(stableTimer);
  stableTimer = setTimeout(() => {
    if (backend === child) restartAttempts = 0;
  }, 60000);
}

async function launchBackend(token) {
  const child = spawn(pythonPath(), ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8765', '--no-access-log'], {
    cwd: projectRoot,
    env: { ...process.env, PYTHONPATH: projectRoot, SESSION_TOKEN: token, PYTHONUTF8: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  backend = child;
  child.stdout.on('data', data => logBackend(data.toString().trimEnd()));
  child.stderr.on('data', data => logBackend(data.toString().trimEnd()));
  child.once('error', error => logBackend(`Backend process error: ${error.message}`));
  try {
    await waitForBackend(token);
  } catch (error) {
    if (!child.killed) child.kill();
    if (backend === child) backend = undefined;
    throw error;
  }
  attachBackendSupervisor(child, token);
}

function scheduleBackendRestart(token) {
  if (isQuitting || restartTimer) return;
  if (restartAttempts >= 5) {
    const message = `Backend не відновився після п'яти спроб. Перегляньте журнал:\n${backendLogPath}`;
    logBackend(message);
    dialog.showErrorBox('Crypto AI Scalper Pro — помилка сервера', message);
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
    ? "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self' ws://127.0.0.1:5173 http://127.0.0.1:5173"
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
  const token = fs.readFileSync(tokenPath, 'utf8').trim();
  const response = await fetch(`http://127.0.0.1:8765${route}`, {
    method: 'GET',
    headers: { 'x-session-token': token },
    signal: AbortSignal.timeout(8000),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.detail || `Помилка локального сервера (${response.status}).`);
  return body;
});

app.whenReady().then(async () => {
  try {
    await startBackend();
    await createWindow();
  } catch (error) {
    logBackend(`Application startup failed: ${error.message}`);
    dialog.showErrorBox('Crypto AI Scalper Pro — не вдалося запустити', `${error.message}\n\nДокладний журнал: ${backendLogPath}`);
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
});
