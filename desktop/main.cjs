const { app, BrowserWindow, ipcMain, shell } = require('electron');
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { pathToFileURL } = require('node:url');

let backend;
let mainWindow;
const projectRoot = path.resolve(__dirname, '..');
const tokenPath = app.isPackaged
  ? path.join(app.getPath('userData'), 'session.token')
  : path.join(projectRoot, '.local', 'session.token');
const allowedApiRoutes = [
  /^\/api\/health$/,
  /^\/api\/system\/status$/,
  /^\/api\/market\/symbols$/,
  /^\/api\/market\/status$/,
  /^\/api\/market\/prices\/(BTCUSDT|ETHUSDT|SOLUSDT|BNBUSDT|XRPUSDT)$/,
  /^\/api\/market\/candles\/(BTCUSDT|ETHUSDT|SOLUSDT|BNBUSDT|XRPUSDT)\?interval=(1m|3m|5m|15m|30m|1h|2h|4h|1d)&limit=(\d{1,3})$/,
];

function pythonPath() {
  const venvPython = process.platform === 'win32'
    ? path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(projectRoot, '.venv', 'bin', 'python');
  return fs.existsSync(venvPython) ? venvPython : (process.platform === 'win32' ? 'python' : 'python3');
}

function waitForBackend(timeoutMs = 20000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const check = () => {
      const request = http.get('http://127.0.0.1:8765/api/health', (response) => {
        response.resume();
        if (response.statusCode === 200) resolve();
        else retry();
      });
      request.on('error', retry);
      request.setTimeout(800, () => request.destroy());
    };
    const retry = () => {
      if (Date.now() - started > timeoutMs) reject(new Error('Сервер даних не запустився за відведений час.'));
      else setTimeout(check, 250);
    };
    check();
  });
}

async function startBackend() {
  fs.mkdirSync(path.dirname(tokenPath), { recursive: true });
  const token = randomBytes(32).toString('hex');
  fs.writeFileSync(tokenPath, token, { mode: 0o600 });
  backend = spawn(pythonPath(), ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8765', '--no-access-log'], {
    cwd: projectRoot,
    env: { ...process.env, PYTHONPATH: projectRoot, SESSION_TOKEN: token, PYTHONUTF8: '1' },
    stdio: 'ignore',
    windowsHide: true,
  });
  backend.on('error', (error) => console.error('Backend process error:', error.message));
  await waitForBackend();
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
    ? "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self' ws://localhost:5173 http://localhost:5173"
    : "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'";
  mainWindow.webContents.session.webRequest.onHeadersReceived((details, callback) => {
    callback({ responseHeaders: { ...details.responseHeaders, 'Content-Security-Policy': [csp] } });
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://')) shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('will-navigate', (event, url) => {
    let allowed = false;
    try {
      const target = new URL(url);
      allowed = devOrigin ? target.origin === devOrigin : url === pathToFileURL(path.join(projectRoot, 'dist', 'index.html')).href;
    } catch {}
    if (!allowed) event.preventDefault();
  });
  if (process.env.VITE_DEV_SERVER_URL) await mainWindow.loadURL(process.env.VITE_DEV_SERVER_URL);
  else await mainWindow.loadFile(path.join(projectRoot, 'dist', 'index.html'));
}

ipcMain.handle('market:get', async (_event, route) => {
  if (typeof route !== 'string' || !allowedApiRoutes.some((pattern) => pattern.test(route))) {
    throw new Error('Цей запит не дозволений.');
  }
  const token = fs.readFileSync(tokenPath, 'utf8').trim();
  const response = await fetch(`http://127.0.0.1:8765${route}`, {
    method: 'GET', headers: { 'x-session-token': token }, signal: AbortSignal.timeout(8000),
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
    console.error(error);
    app.quit();
  }
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('before-quit', () => {
  if (backend && !backend.killed) backend.kill();
  try { fs.rmSync(tokenPath, { force: true }); } catch {}
});
