const { app, BrowserWindow, ipcMain, dialog, powerSaveBlocker } = require('electron');
const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const os = require('node:os');
const { isAllowedApiRoute, isAllowedWalletPostBody, isAllowedRiskPostBody, isAllowedProtectivePostBody, isAllowedHistoryPostBody, isAllowedPaperCyclePostBody, isAllowedRecoveryPostBody, isAllowedResourcesPostBody, isAllowedInstrumentsPostBody, isAllowedStoragePostBody, isAllowedLimitOrderPostBody, isAllowedLabPostBody, isAllowedSignalsPostBody, isAllowedSignalSettingsPostBody, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, readinessRequestSignature, verifyBackendReadiness, formatLocalApiError } = require('./security.cjs');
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
// 0.2.37: 1.5 с не вистачало під важким фоновим прогоном (GIL-контеншн):
// три провали поспіль — і watchdog рестартував живий backend просто
// під час тренування. Readiness дешевий; 5 с — чесний запас.
const BACKEND_HEARTBEAT_TIMEOUT_MS = 15000; // 0.2.38: запас під пікове навантаження; 0.2.70: 8 с під довгим тренуванням усе одно рвалося (лог користувача) і watchdog убивав живий backend — 15 с чесніше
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
  '/api/history/per-bar-all/status', // 0.2.35
  '/api/system/selfcheck',
  '/api/statistics/coins',
  '/api/signals/top', // SIG-001 (0.2.66): скан тренує моделі по монетах — 8 с мало (лог користувача 0.2.68: тайм-аут на /api/signals/top)
  // 0.2.71: звіт сховища сканує дані на диску — за логом рвався за 8 с на холодному кеші.
  '/api/system/storage',
  '/api/system/storage/cleanup',
  // 0.2.72: СТАРТ масового тренування (POST) — сканує статус історії по сотнях
  // серій і під навантаженням не вкладався у 8 с («Error occurred in handler
  // for 'wallet:post': …/api/history/per-bar-all, 8000 мс» у користувача);
  // статус-опитування давно довге, а старт лишився коротким.
  '/api/history/per-bar-all',
  // 0.2.72: гонка лабораторії рахується в запиті до кінця — той самий клас.
  '/api/lab/race',
  // 0.2.72: ручний прохід paper-циклу по всіх watched-серіях — може йти довше за 8 с.
  '/api/paper-cycle/run-once',
  // DIAG-001n (0.2.84): матриця «модель+монета» — тисячі joint-комірок
  // (відповідь мегабайти, на холодному fallback'у — повний прохід журналу);
  // реєстр експериментів — усі групи по журналу та відповідь >512 КБ.
  // Обидва раніше рвалися за 30 с / за лімітом розміру (живий лог 0.2.83).
  '/api/predictions/joint',
  '/api/predictions/experiments',
  // DIAG-001o (0.2.85): перший холодний status() може один раз прогнати
  // журнали (кеш лічильників далі робить його миттєвим) — 30 с на цьому
  // шляху давали стіну тайм-аутів у живому логу 0.2.84.
  '/api/predictions/status',
  // DIAG-001q (0.2.87): арена віддає ще й глобальний рейтинг із першими місцями.
  '/api/predictions/arena',
  // DIAG-001r (0.2.88): історія всіх угод може перевищувати стандартну стелю.
  '/api/wallet/trades',
  // MY SIGNALS (0.2.89): список сигналів із історією та право голосу
  // (joint-статистика на холодному журналі) не рвуться на стандартних стелях.
  '/api/signals',
  '/api/signals/settings',
  '/api/signals/voting',
]);
function isLongRunningApiRoute(route) {
  return LONG_RUNNING_API_ROUTES.has(String(route).split('?')[0]);
}
// 0.2.37: інтерактивні ринкові/прогнозні GET-и залежать від мережі Binance
// або першого холодного читання великого журналу — 8 с їм мало під фоновим
// прогоном. 30 с — маршрутно, не всім запитам підряд.
const BACKEND_INTERACTIVE_TIMEOUT_MS = 30 * 1000;
const INTERACTIVE_API_ROUTE_PREFIXES = [
  '/api/market/prices',
  '/api/market/candles/',
  '/api/market/universe',
  '/api/predictions/',
  // 0.2.46: статусні опитування UI (гаманець/система/захисні) під фоновим
  // навантаженням ловили 8-с тайм-аут частіше за ринкові; вони теж
  // інтерактивні, тож отримують ті самі 30 с. Backend при цьому винесено
  // в потоки (wallet/protective), тож 30 с — запас, а не норма.
  '/api/wallet/status',
  '/api/wallet/trades',
  '/api/system/status',
  '/api/protective/status',
  // DIAG-001 (27.12): вердикт звірки на холодному старті рахує status()
  // журналу прогнозів; зі застарілим legacy-сайдкаром це довше за базові
  // 8 с, хоча маршрут суто статусний — той самий інтерактивний бюджет 30 с.
  '/api/recovery/status',
  // 0.2.71: поллінг сповіщень кожні 5 с — під тренуванням рвався за 8 с
  // частіше за всіх (спам «Error occurred in handler» у користувача), хоча
  // сам обробник — тривіальне RAM-кільце; проблема лише в бюджеті.
  '/api/notifications',
];
function apiTimeoutForRoute(route) {
  if (isLongRunningApiRoute(route)) return BACKEND_LONG_API_REQUEST_TIMEOUT_MS;
  const path = String(route).split('?')[0];
  if (INTERACTIVE_API_ROUTE_PREFIXES.some(prefix => path.startsWith(prefix))) {
    return BACKEND_INTERACTIVE_TIMEOUT_MS;
  }
  return BACKEND_API_REQUEST_TIMEOUT_MS;
}
function apiMaxResponseBytesForRoute(route) {
  // DIAG-001n (0.2.84): joint-матриця на повному універсі — мегабайти JSON;
  // стандартні 512 КБ і навіть 16 МБ для неї замалі, тож окремий стелювач.
  if (String(route).split('?')[0] === '/api/predictions/joint') return 64 * 1024 * 1024;
  return isLongRunningApiRoute(route) ? 16 * 1024 * 1024 : 524288;
}
const BACKEND_HEARTBEAT_FAILURE_THRESHOLD = 4; // 0.2.38: 3×5с було мало під довгим тренуванням
const projectRoot = path.resolve(__dirname, '..');
const userDataPath = app.isPackaged ? app.getPath('userData') : path.join(projectRoot, '.local');
// 0.2.30: папку даних можна тримати біля програми (запит користувача —
// дані на F: у папці програми, а не в AppData на C:). Вибір зберігається
// у файлі data-folder.txt у корені програми; backend отримує шлях через
// CRYPTO_AI_SCALPER_DATA_DIR при кожному старті. Пріоритет: змінна
// середовища > вказівник біля програми > стандартна папка (AppData).
const DATA_DIR_POINTER_NAME = 'data-folder.txt';
const dataDirPointerPath = path.join(projectRoot, DATA_DIR_POINTER_NAME);
const DATA_DIR_NAME = 'Crypto AI Scalper Pro 2 Z';
let dataDirMigrationInProgress = false;

function defaultDataDirPath() {
  if (process.platform === 'win32') {
    return path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), DATA_DIR_NAME);
  }
  if (process.platform === 'darwin') {
    return path.join(os.homedir(), 'Library', 'Application Support', DATA_DIR_NAME);
  }
  return path.join(process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share'), DATA_DIR_NAME);
}

function readDataDirPointer() {
  try {
    const value = fs.readFileSync(dataDirPointerPath, 'utf8').trim();
    return value && path.isAbsolute(value) ? path.resolve(value) : null;
  } catch {
    return null;
  }
}

function dataDirInfo() {
  const fromEnv = (process.env.CRYPTO_AI_SCALPER_DATA_DIR || '').trim();
  const pointer = readDataDirPointer();
  const defaultDir = defaultDataDirPath();
  if (fromEnv) return { current: path.resolve(projectRoot, fromEnv), source: 'env', defaultDir, pointerPath: dataDirPointerPath, programDir: projectRoot, programDataDir: path.join(projectRoot, 'data') };
  if (pointer) return { current: pointer, source: 'pointer', defaultDir, pointerPath: dataDirPointerPath, programDir: projectRoot, programDataDir: path.join(projectRoot, 'data') };
  return { current: defaultDir, source: 'default', defaultDir, pointerPath: dataDirPointerPath, programDir: projectRoot, programDataDir: path.join(projectRoot, 'data') };
}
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
let backendLogDirReady = false;
function logBackend(message) {
  try {
    // 0.2.46: каталог логу створюємо один раз, а не mkdirSync на кожен рядок.
    if (!backendLogDirReady) {
      fs.mkdirSync(path.dirname(backendLogPath), { recursive: true });
      backendLogDirReady = true;
    }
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

async function waitForBackend(child, token, port, timeoutMs = 60000) { // 0.2.70: той самий стартовий бюджет, що й bind (було 10 с)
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
  throw new Error(`Backend не пройшов криптографічну перевірку готовності за ${Math.round(timeoutMs / 1000)} секунд.`);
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
    if (dataDirMigrationInProgress) {
      logBackend('Backend stopped on purpose for data folder migration; restart is handled by the migration.');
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
      check: async () => {
        try {
          await checkBackendHeartbeat(child, token, port);
        } catch (error) {
          // 0.2.38: кожен провал — у журнал, щоб було видно картину
          // (повільний backend чи справді мертвий).
          logBackend(`Backend heartbeat check failed: ${error.message}`);
          throw error;
        }
      },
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
    env: { ...process.env, PYTHONPATH: projectRoot, SESSION_TOKEN: token, PYTHONUTF8: '1', ELECTRON_MAIN_PID: String(process.pid), CRYPTO_AI_SCALPER_DATA_DIR: dataDirInfo().current },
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
  if (isQuitting || restartTimer || dataDirMigrationInProgress) return;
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


function sameFsPath(a, b) {
  const norm = p => {
    const resolved = path.resolve(p);
    return process.platform === 'win32' ? resolved.toLowerCase() : resolved;
  };
  return norm(a) === norm(b);
}

function isPathInside(child, parent) {
  const rel = path.relative(path.resolve(parent), path.resolve(child));
  return rel !== '' && !rel.startsWith('..') && !path.isAbsolute(rel);
}

async function dataDirIsEmptyOrMissing(dir) {
  try {
    const entries = await fs.promises.readdir(dir);
    return entries.length === 0;
  } catch (error) {
    if (error.code === 'ENOENT') return true;
    throw error;
  }
}

async function listDataFiles(root) {
  const out = new Map();
  async function walk(dir, rel) {
    let entries;
    try {
      entries = await fs.promises.readdir(dir, { withFileTypes: true });
    } catch (error) {
      if (error.code === 'ENOENT') return;
      throw error;
    }
    for (const entry of entries) {
      const childRel = rel ? `${rel}/${entry.name}` : entry.name;
      const childPath = path.join(dir, entry.name);
      if (entry.isDirectory()) await walk(childPath, childRel);
      else if (entry.isFile()) {
        const st = await fs.promises.stat(childPath);
        out.set(childRel, st.size);
      }
    }
  }
  await walk(root, '');
  return out;
}

async function copyDataDir(source, target) {
  await fs.promises.mkdir(target, { recursive: true });
  let entries;
  try {
    entries = await fs.promises.readdir(source, { withFileTypes: true });
  } catch (error) {
    if (error.code === 'ENOENT') return;
    throw error;
  }
  for (const entry of entries) {
    const from = path.join(source, entry.name);
    const to = path.join(target, entry.name);
    if (entry.isDirectory()) await copyDataDir(from, to);
    else if (entry.isFile()) await fs.promises.copyFile(from, to);
  }
}

async function verifyDataCopy(source, target) {
  const expected = await listDataFiles(source);
  const actual = await listDataFiles(target);
  if (expected.size !== actual.size) {
    throw new Error(`Кількість файлів не збігається (${actual.size} з ${expected.size}).`);
  }
  let bytes = 0;
  for (const [rel, size] of expected) {
    if (actual.get(rel) !== size) throw new Error(`Файл ${rel} скопійовано з іншим розміром.`);
    bytes += size;
  }
  return { files: expected.size, bytes };
}

function waitForChildExit(child, timeoutMs) {
  return new Promise(resolve => {
    if (!child || ownedChildHasExited(child)) return resolve(true);
    const timer = setTimeout(() => resolve(false), timeoutMs);
    child.once('exit', () => { clearTimeout(timer); resolve(true); });
  });
}

async function stopBackendForMigration() {
  if (!backend || ownedChildHasExited(backend)) return;
  dataDirMigrationInProgress = true;
  stopBackendWatchdog?.();
  stopBackendWatchdog = undefined;
  const child = backend;
  const exited = waitForChildExit(child, 20000);
  terminateBackend(child, 'data folder migration');
  if (!(await exited)) {
    throw new Error('Сервер не зупинився — перенесення скасовано, дані не чіпалися.');
  }
}

async function restartBackendNow() {
  dataDirMigrationInProgress = false;
  restartAttempts = 0;
  try {
    await launchBackend(sessionToken);
    logBackend('Backend restarted after data folder migration.');
    return true;
  } catch (error) {
    logBackend(`Backend restart after migration failed: ${error.message}`);
    scheduleBackendRestart(sessionToken);
    return false;
  }
}

function writeDataDirPointer(target) {
  const tmpPath = `${dataDirPointerPath}.tmp-${process.pid}`;
  fs.writeFileSync(tmpPath, `${target}\n`, 'utf8');
  fs.renameSync(tmpPath, dataDirPointerPath);
}

function removeDataDirPointer() {
  try { fs.unlinkSync(dataDirPointerPath); } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
}

async function migrateDataDir(event, mode) {
  if (event.sender !== mainWindow?.webContents) throw new Error('Запит надійшов не з основного вікна.');
  if (!['program', 'custom', 'default'].includes(mode)) throw new Error('Невідомий режим перенесення даних.');
  if (dataDirMigrationInProgress) throw new Error('Перенесення даних уже триває.');
  const info = dataDirInfo();
  const source = info.current;
  let target;
  let removePointerAfter = false;
  if (mode === 'program') {
    target = info.programDataDir;
  } else if (mode === 'default') {
    if (info.source === 'env') throw new Error('Папку задає змінна середовища CRYPTO_AI_SCALPER_DATA_DIR — вона має пріоритет над налаштуванням у програмі.');
    target = info.defaultDir;
    removePointerAfter = true;
  } else {
    const picked = await dialog.showOpenDialog(mainWindow, {
      title: 'Обери папку для даних програми',
      buttonLabel: 'Тут зберігати дані',
      properties: ['openDirectory', 'createDirectory'],
      defaultPath: info.programDir,
    });
    if (picked.canceled || !picked.filePaths.length) return { cancelled: true };
    target = picked.filePaths[0];
  }
  target = path.resolve(target);
  // 0.2.31: обрано саму папку програми — маємо на увазі її підпапку data
  // (користувач каже «у папці програми», а не «поверх коду програми»).
  if (sameFsPath(target, info.programDir)) target = info.programDataDir;
  if (sameFsPath(source, target)) return { already: true, current: source };
  if (isPathInside(target, source) || isPathInside(source, target)) {
    throw new Error('Цільова папка вкладена в поточну папку даних (або навпаки) — обери іншу папку.');
  }
  if (!(await dataDirIsEmptyOrMissing(target))) {
    throw new Error(`Цільова папка не порожня: ${target}. Обери нову або порожню папку, щоб не змішати дані.`);
  }
  const confirmed = await dialog.showMessageBox(mainWindow, {
    type: 'warning',
    buttons: ['Перенести дані', 'Скасувати'],
    defaultId: 1,
    cancelId: 1,
    title: 'Перенесення даних програми',
    message: `Перенести дані в папку:\n${target}\n\nСервер на кілька секунд зупиниться, дані скопіюються та перевіряться. Стара папка (${source}) лишиться резервною копією — нічого не видалятиметься.`,
  });
  if (confirmed.response !== 0) return { cancelled: true };

  await stopBackendForMigration();
  let verified;
  try {
    await copyDataDir(source, target);
    verified = await verifyDataCopy(source, target);
    if (removePointerAfter) removeDataDirPointer();
    else writeDataDirPointer(target);
  } catch (copyError) {
    logBackend(`Data folder migration copy failed: ${copyError.message}`);
    // Ціль перед копіюванням була порожньою/відсутньою (перевірка вище),
    // тож усередині тепер лише наша часткова копія — її прибираємо,
    // щоб наступна спроба не впиралася в «не порожня».
    await fs.promises.rm(target, { recursive: true, force: true }).catch(() => {});
    const recovered = await restartBackendNow();
    throw new Error(`Перенесення не вдалося: ${copyError.message}. Дані лишилися в старій папці${recovered ? ', сервер перезапущено зі старими даними' : ', сервер відновиться автоматично'}.`);
  }
  const restarted = await restartBackendNow();
  logBackend(`Data folder migrated: ${source} -> ${target} (${verified.files} files, ${verified.bytes} bytes, restarted=${restarted}).`);
  mainWindow?.webContents.reload();
  return { ok: true, target, files: verified.files, bytes: verified.bytes, restarted };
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

async function waitForBackendAvailable(timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (!isQuitting) {
    const child = backend;
    if (child && backendPort && !ownedChildHasExited(child)) {
      return { child, port: backendPort };
    }
    if (Date.now() >= deadline) return null;
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return null;
}

async function callLocalBackend(event, route, options = {}) {
  if (event.sender !== mainWindow?.webContents) throw new Error('Запит надійшов не з основного вікна.');
  if (!isAllowedApiRoute(route, options.method ?? 'GET')) {
    logBackend(`Local backend rejected route: ${String(route).slice(0, 160)}`);
    throw new Error('Цей запит не дозволений.');
  }
  // 0.2.38: під час старту/перезапуску backend (і міграції даних) запит
  // тепер чекає готовності до 20 с замість миттєвої помилки «недоступний» —
  // саме ці вікна давали стіну однакових помилок у консолі користувача.
  let available = (backend && backendPort && !ownedChildHasExited(backend))
    ? { child: backend, port: backendPort } : null;
  if (!available) available = await waitForBackendAvailable();
  const token = sessionToken;
  if (!available || !token) throw new Error('Власний локальний backend наразі недоступний.');
  const { child, port } = available;
  const timeoutMs = apiTimeoutForRoute(route);
  let statusCode, body;
  try {
    ({ statusCode, body } = await requestLocalBackend(port, route, {
      headers: { 'x-session-token': token },
      timeoutMs,
      maxResponseBytes: apiMaxResponseBytesForRoute(route),
      method: options.method ?? 'GET',
      body: options.body,
    }));
  } catch (error) {
    // 0.2.37: у журналі backend — який саме маршрут не встиг (раніше було
    // видно лише загальний «market:get» без маршруту).
    if (String(error?.message ?? '').includes('Час очікування')) {
      logBackend(`Local backend timeout: route=${route} timeoutMs=${timeoutMs}`);
    }
    if (String(error?.message ?? '').includes('завелику відповідь')) {
      logBackend(`Local backend response too large: route=${route} maxBytes=${apiMaxResponseBytesForRoute(route)}`);
    }
    throw error;
  }
  if (backend !== child || ownedChildHasExited(child) || backendPort !== port) throw new Error('Власний backend завершився під час запиту.');
  if (statusCode < 200 || statusCode >= 300) throw new Error(formatLocalApiError(statusCode, body));
  return body;
}

// 0.2.46: Electron друкує ПОВНИЙ стек кожного відхиленого handler-а в
// консоль — поллінг цін/статусів під навантаженням топив її однаковими
// стектрейсами (скарга користувача «логи погані»). Для market:get
// пробрасуємо лише повідомлення помилки: інтерфейс отримує той самий
// текст, а консоль лишається читабельною; маршрут тайм-ауту й далі
// пишеться одним рядком у backend-start.log (див. callLocalBackend).
ipcMain.handle('market:get', async (event, route) => {
  try {
    return await callLocalBackend(event, route);
  } catch (error) {
    const message = error?.message ?? String(error);
    const clean = new Error(message);
    clean.stack = message;
    throw clean;
  }
});

ipcMain.handle('power:set-keep-awake', async (_event, enabled) => keepAwake.setEnabled(enabled === true));

// 0.2.30: папка даних (історія, Parquet, журнали, гаманець) — за замовчуванням
// у AppData; користувач може перенести її в папку програми або іншу папку.
ipcMain.handle('data-dir:get', async (event) => {
  if (event.sender !== mainWindow?.webContents) throw new Error('Запит надійшов не з основного вікна.');
  return dataDirInfo();
});
ipcMain.handle('data-dir:migrate', async (event, mode) => migrateDataDir(event, mode));

ipcMain.handle('wallet:post', async (event, route, body) => {
  try {
    const bodyAllowed = typeof route === 'string' && route.startsWith('/api/system/storage/')
      ? isAllowedStoragePostBody(route, body)
      : typeof route === 'string' && route.startsWith('/api/wallet/limit-orders')
      ? isAllowedLimitOrderPostBody(route, body)
      : typeof route === 'string' && route === '/api/signals/settings'
      ? isAllowedSignalSettingsPostBody(route, body)
      : typeof route === 'string' && route.startsWith('/api/signals/')
      ? isAllowedSignalsPostBody(route, body)
      : typeof route === 'string' && route.startsWith('/api/lab/')
      ? isAllowedLabPostBody(route, body)
      : typeof route === 'string' && route.startsWith('/api/system/instruments/')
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
    return await callLocalBackend(event, route, { method: 'POST', body });
  } catch (error) {
    // 0.2.60: як і market:get (0.2.46) — інтерфейс отримує той самий текст,
    // але без стек-трейсу в консолі: автозапуск тренування на свіжій базі
    // чесно отримував 422 «немає монет із 300+ свічок» по кожному інтервалу.
    const message = error?.message ?? String(error);
    const clean = new Error(message);
    clean.stack = message;
    throw clean;
  }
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
