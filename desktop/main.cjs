const { app, BrowserWindow, ipcMain, dialog, powerSaveBlocker } = require('electron');
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const { isAllowedApiRoute, isAllowedWalletPostBody, isAllowedRiskPostBody, isAllowedProtectivePostBody, isAllowedHistoryPostBody, isAllowedPaperCyclePostBody, isAllowedRecoveryPostBody, isAllowedResourcesPostBody, isAllowedInstrumentsPostBody, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, readinessRequestSignature, verifyBackendReadiness, formatLocalApiError } = require('./security.cjs');
const { requestLocalBackend } = require('./local-backend.cjs');
const { registerSingleInstance } = require('./single-instance.cjs');
const { waitForBoundPort } = require('./process-ready.cjs');
const { createFailureThresholdMonitor } = require('./backend-watchdog.cjs');
const { ownedChildHasExited, terminateOwnedChild } = require('./owned-child.cjs');
const { createKeepAwake } = require('./keep-awake.cjs');

// ПК не засинає, поки увімкнено (екран може гаснути): для довгого навчання.
const keepAwake = createKeepAwake(powerSaveBlocker);

let backend;
let backendPort;
let sessionToken;
let mainWindow;
let isQuitting = false;
let restartAttempts = 0;
let restartTimer;
let stableTimer;
let stopBackendWatchdog;
let waitingForBackendExitBeforeQuit = false;
const BACKEND_TERMINATION_GRACE_MS = 1500;
const BACKEND_HEARTBEAT_INTERVAL_MS = 5000;
const BACKEND_HEARTBEAT_TIMEOUT_MS = 1500;
const BACKEND_API_REQUEST_TIMEOUT_MS = 8000;
// Довгі операції історії (0.1.69): експорт Parquet на сотні файлів і
// перезбірка датасету на 529 серій не вкладаються у 8 с — IPC падав за
// таймаутом (Windows: «Час очікування локального backend вичерпано»),
// хоча бекенд працював. Короткі запити (ціни, гаманець) лишаються на 8 с.
const BACKEND_LONG_API_REQUEST_TIMEOUT_MS = 15 * 60 * 1000;
const LONG_RUNNING_API_ROUTES = new Set([
  '/api/history/backfill',
  '/api/history/parquet',
  '/api/history/dataset',
  '/api/history/baselines',
  '/api/market/scanner', // Stage 09 (0.1.92): скан універсу триває секунди
  // 0.2.29: статуси сховищ при сотнях серій (холодний кеш контрольних сум)
  // і самоперевірка можуть іти довше за 8 с — інакше оболонка рве запит,
  // хоча backend працює («Час очікування локального backend вичерпано»).
  '/api/history/status',
  '/api/history/parquet/status',
  '/api/history/dataset/status',
  '/api/system/selfcheck',
  '/api/statistics/coins',
]);
function isLongRunningApiRoute(route) {
  return LONG_RUNNING_API_ROUTES.has(String(route).split('?')[0]);
}
function apiTimeoutForRoute(route) {
  return isLongRunningApiRoute(route) ? BACKEND_LONG_API_REQUEST_TIMEOUT_MS : BACKEND_API_REQUEST_TIMEOUT_MS;
}
function apiMaxResponseBytesForRoute(route) {
  return isLongRunningApiRoute(route) ? 16 * 1024 * 1024 : 524288;
}
const BACKEND_HEARTBEAT_FAILURE_THRESHOLD = 3;
const projectRoot = path.resolve(__dirname, '..');
const userDataPath = app.isPackaged ? app.getPath('userData') : path.join(projectRoot, '.local');
const backendLogPath = path.join(userDataPath, 'backend-start.log');
app.setName('Crypto AI Scalper Pro  2 Z');
const ownsSingleInstanceLock = registerSingleInstance(app, () => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
});
if (!ownsSingleInstanceLock) {
  logBackend('Secondary Main process rejected by single-instance lock; exiting.');
}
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

async function checkBackendHeartbeat(child, token, port) {
  const nonce = randomBytes(32).toString('hex');
  const requestProof = readinessRequestSignature(token, nonce);
  const { statusCode, body } = await requestLocalBackend(
    port,
    `/api/system/readiness?nonce=${nonce}`,
    { headers: { 'x-readiness-signature': requestProof }, timeoutMs: BACKEND_HEARTBEAT_TIMEOUT_MS },
  );
  if (statusCode !== 200 || !verifyBackendReadiness(body, nonce, token, child.pid)
    || ownedChildHasExited(child) || backend !== child) {
    throw new Error(`Backend heartbeat rejected (HTTP ${statusCode}).`);
  }
}

async function waitForBackend(child, token, port, timeoutMs = 10000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (ownedChildHasExited(child) || backend !== child) throw new Error('Дочірній backend завершився до перевірки готовності.');
    const nonce = randomBytes(32).toString('hex');
    try {
      const requestProof = readinessRequestSignature(token, nonce);
      const { statusCode, body } = await requestLocalBackend(
        port,
        `/api/system/readiness?nonce=${nonce}`,
        { headers: { 'x-readiness-signature': requestProof } },
      );
      if (statusCode === 200) {
        if (verifyBackendReadiness(body, nonce, token, child.pid) && !ownedChildHasExited(child) && backend === child) return;
        logBackend(`Readiness rejected: reportedPid=${String(body.pid)}, childPid=${String(child.pid)}, childAlive=${!ownedChildHasExited(child)}, activeChild=${backend === child}.`);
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

function terminateBackend(child, reason) {
  if (ownedChildHasExited(child)) return false;
  logBackend(`Requesting graceful termination of owned backend PID ${child.pid} (${reason}).`);
  return terminateOwnedChild(child, {
    graceMs: BACKEND_TERMINATION_GRACE_MS,
    onEscalation: () => logBackend(`Owned backend PID ${child.pid} ignored SIGTERM; escalating to SIGKILL.`),
    onSignalError: error => logBackend(`Could not terminate owned backend PID ${child.pid}: ${error.message}`),
  });
}

function attachBackendSupervisor(child, token) {
  let ready = false;
  let stopWatchdog;
  child.once('exit', (code, signal) => {
    stopWatchdog?.();
    if (stopBackendWatchdog === stopWatchdog) stopBackendWatchdog = undefined;
    if (backend === child) {
      backend = undefined;
      backendPort = undefined;
    }
    if (isQuitting) {
      if (waitingForBackendExitBeforeQuit) {
        waitingForBackendExitBeforeQuit = false;
        app.quit();
      }
      return;
    }
    if (backend !== undefined) return;
    logBackend(`Backend exited unexpectedly (code=${code}, signal=${signal}).`);
    if (stableTimer) clearTimeout(stableTimer);
    if (ready) scheduleBackendRestart(token);
  });
  if (stableTimer) clearTimeout(stableTimer);
  stableTimer = setTimeout(() => {
    if (backend === child && ready) restartAttempts = 0;
  }, 60000);
  return () => {
    ready = true;
    const port = backendPort;
    if (!port || isQuitting) return;
    stopWatchdog = createFailureThresholdMonitor({
      intervalMs: BACKEND_HEARTBEAT_INTERVAL_MS,
      failureThreshold: BACKEND_HEARTBEAT_FAILURE_THRESHOLD,
      check: () => checkBackendHeartbeat(child, token, port),
      onUnhealthy: error => {
        if (isQuitting || backend !== child || ownedChildHasExited(child)) return;
        logBackend(`Backend failed ${BACKEND_HEARTBEAT_FAILURE_THRESHOLD} authenticated heartbeat checks; restarting owned child: ${error.message}`);
        // Escalate only this Main-owned ChildProcess if it ignores graceful SIGTERM.
        terminateBackend(child, 'authenticated heartbeat failure');
      },
    });
    stopBackendWatchdog = stopWatchdog;
  };
}

async function launchBackend(token) {
  const port = await reserveLoopbackPort();
  const child = spawn(pythonPath(), ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', String(port), '--no-access-log'], {
    cwd: projectRoot,
    env: { ...process.env, PYTHONPATH: projectRoot, SESSION_TOKEN: token, PYTHONUTF8: '1', ELECTRON_MAIN_PID: String(process.pid) },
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
    if (child.pid && !ownedChildHasExited(child)) {
      const exited = new Promise(resolve => {
        if (ownedChildHasExited(child)) resolve();
        else child.once('exit', resolve);
      });
      terminateBackend(child, 'startup failure');
      await exited;
    }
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
  const token = randomBytes(32).toString('hex');
  sessionToken = token;
  let lastError;
  for (let attempt = 0; attempt < 5; attempt += 1) {
    try {
      await launchBackend(token);
      return;
    } catch (error) {
      lastError = error;
      logBackend(`Initial backend start ${attempt + 1}/5 failed: ${error.message}`);
      if (error.code === 'ENOENT') {
        lastError = new Error('Не знайдено Python. Запустіть SETUP.bat і спробуйте ще раз.');
        break;
      }
      if (error.code === 'BACKEND_EXIT_BEFORE_BIND') {
        lastError = new Error(`Локальний сервер завершився під час запуску. ${error.message} Перевірте пакети через SETUP.bat.`);
        break;
      }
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

async function callLocalBackend(event, route, options = {}) {
  if (event.sender !== mainWindow?.webContents) throw new Error('Запит надійшов не з основного вікна.');
  if (!isAllowedApiRoute(route, options.method ?? 'GET')) {
    throw new Error('Цей запит не дозволений.');
  }
  const child = backend;
  const port = backendPort;
  const token = sessionToken;
  if (ownedChildHasExited(child) || !port || !token) throw new Error('Власний локальний backend наразі недоступний.');
  const { statusCode, body } = await requestLocalBackend(port, route, {
    headers: { 'x-session-token': token },
    timeoutMs: apiTimeoutForRoute(route),
    maxResponseBytes: apiMaxResponseBytesForRoute(route),
    method: options.method ?? 'GET',
    body: options.body,
  });
  if (backend !== child || ownedChildHasExited(child) || backendPort !== port) throw new Error('Власний backend завершився під час запиту.');
  if (statusCode < 200 || statusCode >= 300) throw new Error(formatLocalApiError(statusCode, body));
  return body;
}

ipcMain.handle('market:get', async (event, route) => callLocalBackend(event, route));

ipcMain.handle('power:set-keep-awake', async (_event, enabled) => keepAwake.setEnabled(enabled === true));

ipcMain.handle('wallet:post', async (event, route, body) => {
  const bodyAllowed = typeof route === 'string' && route.startsWith('/api/system/instruments/')
    ? isAllowedInstrumentsPostBody(route, body)
    : typeof route === 'string' && route.startsWith('/api/system/resources')
    ? isAllowedResourcesPostBody(route, body)
    : typeof route === 'string' && route.startsWith('/api/recovery/')
    ? isAllowedRecoveryPostBody(route, body)
    : typeof route === 'string' && route.startsWith('/api/paper-cycle/')
    ? isAllowedPaperCyclePostBody(route, body)
    : typeof route === 'string' && route.startsWith('/api/risk/')
    ? isAllowedRiskPostBody(route, body)
    : typeof route === 'string' && route.startsWith('/api/protective/')
      ? isAllowedProtectivePostBody(route, body)
      : typeof route === 'string' && route.startsWith('/api/history/')
        ? isAllowedHistoryPostBody(route, body)
        : isAllowedWalletPostBody(route, body);
  if (!isAllowedApiRoute(route, 'POST') || !bodyAllowed) {
    throw new Error('Цей запит не дозволений.');
  }
  return callLocalBackend(event, route, { method: 'POST', body });
});

if (ownsSingleInstanceLock) {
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
}
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('before-quit', event => {
  if (isQuitting) {
    if (backend && !ownedChildHasExited(backend)) event?.preventDefault?.();
    return;
  }
  isQuitting = true;
  keepAwake.stop();
  stopBackendWatchdog?.();
  stopBackendWatchdog = undefined;
  if (restartTimer) clearTimeout(restartTimer);
  if (stableTimer) clearTimeout(stableTimer);
  sessionToken = undefined;
  backendPort = undefined;
  if (backend && !ownedChildHasExited(backend)) {
    waitingForBackendExitBeforeQuit = true;
    event?.preventDefault?.();
    terminateBackend(backend, 'application shutdown');
  }
});
