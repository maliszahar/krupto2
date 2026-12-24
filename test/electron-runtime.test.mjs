import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import http from 'node:http';
import { EventEmitter, once } from 'node:events';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const requireFromProject = createRequire(import.meta.url);
const desktopFiles = [
  'main.cjs', 'security.cjs', 'local-backend.cjs', 'single-instance.cjs',
  'process-ready.cjs', 'backend-watchdog.cjs', 'owned-child.cjs', 'keep-awake.cjs',
];

function childHasExited(child) {
  return child.exitCode !== null || child.signalCode !== null;
}

function waitFor(promise, timeoutMs, message) {
  let timeout;
  return Promise.race([
    promise,
    new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error(message)), timeoutMs); }),
  ]).finally(() => clearTimeout(timeout));
}

test('owned-child termination escalates to SIGKILL when a process ignores SIGTERM', async t => {
  if (process.platform === 'win32') t.skip('Windows terminates processes immediately for supported Node signals.');
  const childProcess = requireFromProject('node:child_process');
  const { terminateOwnedChild } = requireFromProject(path.join(projectRoot, 'desktop', 'owned-child.cjs'));
  const child = childProcess.spawn(process.execPath, [
    '-e', 'process.on("SIGTERM", () => {}); process.stdout.write("ready\\n"); setInterval(() => {}, 1000);',
  ], { stdio: ['ignore', 'pipe', 'ignore'] });
  await once(child.stdout, 'data');
  const exited = once(child, 'exit');
  let escalations = 0;
  const signalErrors = [];
  assert.equal(terminateOwnedChild(child, {
    graceMs: 100,
    onEscalation: () => { escalations += 1; },
    onSignalError: error => signalErrors.push(error.message),
  }), true);
  const [, signal] = await waitFor(exited, 5000, 'Owned child did not exit after SIGKILL escalation');
  assert.equal(signal, 'SIGKILL');
  assert.equal(escalations, 1);
  assert.deepEqual(signalErrors, []);
  assert.equal(terminateOwnedChild(child), false);
});

async function waitForCondition(check, timeoutMs, message) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (check()) return;
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  throw new Error(message);
}

function prepareAppCopy() {
  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'casp-electron-main-'));
  const tempDesktop = path.join(tempRoot, 'desktop');
  fs.mkdirSync(tempDesktop, { recursive: true });
  for (const file of desktopFiles) fs.copyFileSync(path.join(projectRoot, 'desktop', file), path.join(tempDesktop, file));
  fs.cpSync(path.join(projectRoot, 'backend'), path.join(tempRoot, 'backend'), { recursive: true });
  return { tempRoot, tempDesktop };
}

function pythonPathEnv() {
  const pythonBin = process.platform === 'win32'
    ? path.join(projectRoot, '.venv', 'Scripts')
    : path.join(projectRoot, '.venv', 'bin');
  const env = { ...process.env, PATH: `${pythonBin}${path.delimiter}${process.env.PATH || ''}` };
  delete env.VITE_DEV_SERVER_URL;
  return env;
}

test('Electron Main authenticates its real Python child and restarts the owned backend after watchdog failure', async () => {
  const { tempRoot, tempDesktop } = prepareAppCopy();
  const app = new EventEmitter();
  app.isPackaged = false;
  app.requestSingleInstanceLock = () => true;
  app.setName = () => {};
  app.whenReady = () => Promise.resolve();
  app.quit = () => {};
  const ipcHandlers = new Map();
  const spawned = [];
  const watchdogCallbacks = [];
  const backendRequests = [];
  const dialogs = [];
  let windowInstance;
  let loadedResolve;
  let failureResolve;
  const appLoaded = new Promise(resolve => { loadedResolve = resolve; });
  const appFailed = new Promise(resolve => { failureResolve = resolve; });
  let beforeQuit;
  const originalOn = app.on;
  app.on = function(event, handler) {
    if (event === 'before-quit') beforeQuit = handler;
    return originalOn.call(this, event, handler);
  };

  class BrowserWindow extends EventEmitter {
    constructor() {
      super();
      this.isDestroyed = () => false;
      this.isMinimized = () => false;
      this.restore = () => {};
      this.show = () => {};
      this.focus = () => {};
      this.webContents = new EventEmitter();
      this.webContents.session = { webRequest: { onHeadersReceived: () => {} } };
      this.webContents.setWindowOpenHandler = () => {};
      windowInstance = this;
    }
    async loadFile() { loadedResolve(); }
    async loadURL() { loadedResolve(); }
  }

  const electron = {
    app,
    BrowserWindow,
    ipcMain: { handle: (name, handler) => ipcHandlers.set(name, handler) },
    dialog: { showErrorBox: (title, message) => { dialogs.push({ title, message }); failureResolve({ title, message }); } },
  };
  const localRequire = createRequire(path.join(tempDesktop, 'main.cjs'));
  const nodeRequire = specifier => {
    if (specifier === 'electron') return electron;
    if (specifier === 'node:child_process') {
      const childProcess = requireFromProject(specifier);
      return {
        ...childProcess,
        spawn: (...args) => {
          const child = childProcess.spawn(...args);
          spawned.push({ child, command: args[0], args: args[1], options: args[2] });
          return child;
        },
      };
    }
    if (specifier === './backend-watchdog.cjs') {
      return {
        createFailureThresholdMonitor: ({ onUnhealthy }) => {
          watchdogCallbacks.push(onUnhealthy);
          return () => {};
        },
      };
    }
    if (specifier === './local-backend.cjs') {
      const localBackend = localRequire(specifier);
      return {
        ...localBackend,
        requestLocalBackend: (...args) => {
          backendRequests.push({ port: args[0], route: args[1], headers: { ...(args[2]?.headers || {}) } });
          return localBackend.requestLocalBackend(...args);
        },
      };
    }
    return localRequire(specifier);
  };

  try {
    const mainSource = fs.readFileSync(path.join(tempDesktop, 'main.cjs'), 'utf8');
    vm.runInNewContext(mainSource, {
      require: nodeRequire,
      __dirname: tempDesktop,
      __filename: path.join(tempDesktop, 'main.cjs'),
      process: { pid: process.pid, platform: process.platform, env: pythonPathEnv(), on: () => {} },
      Buffer,
      URL,
      console,
      setTimeout,
      clearTimeout,
    }, { filename: path.join(tempDesktop, 'main.cjs') });

    const result = await waitFor(Promise.race([
      appLoaded.then(() => ({ loaded: true })),
      appFailed.then(error => ({ error })),
    ]), 15000, 'Electron Main did not complete startup in 15 seconds');
    assert.equal(result.loaded, true, result.error?.message || 'Electron Main startup failed');
    assert.equal(dialogs.length, 0);
    assert.equal(spawned.length, 1);

    const { child, command, args, options } = spawned[0];
    assert.ok(child.pid > 0);
    assert.match(command, /python3?$/i);
    assert.deepEqual(Array.from(args.slice(0, 2)), ['-m', 'uvicorn']);
    assert.ok(args.includes('--host') && args[args.indexOf('--host') + 1] === '127.0.0.1');
    const port = Number(args[args.indexOf('--port') + 1]);
    assert.ok(Number.isInteger(port) && port >= 1024 && port <= 65535);
    assert.notEqual(port, 8765, 'the runtime harness must never target the legacy port');
    assert.equal(options.env.ELECTRON_MAIN_PID, String(process.pid));
    assert.match(options.env.SESSION_TOKEN, /^[0-9a-f]{64}$/);
    assert.equal(fs.existsSync(path.join(tempRoot, '.local', 'session.token')), false);

    const marketGet = ipcHandlers.get('market:get');
    assert.equal(typeof marketGet, 'function');
    const response = await marketGet({ sender: windowInstance.webContents }, '/api/market/symbols');
    assert.deepEqual(Array.from(response.symbols), ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT']);
    const readinessRequest = backendRequests.find(request => request.route.startsWith('/api/system/readiness?nonce='));
    assert.ok(readinessRequest);
    assert.equal(readinessRequest.port, port);
    assert.match(readinessRequest.headers['x-readiness-signature'], /^[0-9a-f]{64}$/);
    assert.equal(readinessRequest.headers['x-session-token'], undefined);
    const marketRequest = backendRequests.find(request => request.route === '/api/market/symbols');
    assert.equal(marketRequest.port, port);
    assert.equal(marketRequest.headers['x-session-token'], options.env.SESSION_TOKEN);
    assert.equal(JSON.stringify(response).includes(options.env.SESSION_TOKEN), false);
    const backendLog = fs.readFileSync(path.join(tempRoot, '.local', 'backend-start.log'), 'utf8');
    assert.match(backendLog, new RegExp(`127\\.0\\.0\\.1:${port}`));
    assert.equal(backendLog.includes(options.env.SESSION_TOKEN), false);
    assert.equal(fs.existsSync(path.join(tempRoot, '.local', 'session.token')), false);

    assert.equal(watchdogCallbacks.length, 1);
    watchdogCallbacks[0](new Error('synthetic authenticated heartbeat timeout'));
    await waitForCondition(
      () => spawned.length === 2 && watchdogCallbacks.length === 2,
      15000,
      'Main did not launch an authenticated replacement after watchdog failure',
    );
    assert.notEqual(spawned[1].child.pid, child.pid);
    await waitForCondition(
      () => fs.readFileSync(path.join(tempRoot, '.local', 'backend-start.log'), 'utf8')
        .includes('Backend recovered and passed authenticated readiness.'),
      5000,
      'Replacement backend never reached authenticated readiness',
    );
    assert.notEqual(child.signalCode, null, 'the unhealthy test-owned child must exit before replacement startup');

    const replacement = spawned[1].child;
    const replacementExit = once(replacement, 'exit');
    let quitPreventedForCleanup = false;
    beforeQuit?.({ preventDefault() { quitPreventedForCleanup = true; } });
    assert.equal(quitPreventedForCleanup, true, 'Main must defer app quit until its owned backend exits');
    const [replacementCode, replacementSignal] = await waitFor(
      replacementExit,
      5000,
      'Main did not terminate the owned backend during application shutdown',
    );
    assert.ok(replacementCode !== null || replacementSignal !== null);
  } finally {
    beforeQuit?.({ preventDefault() {} });
    for (const { child } of spawned) if (!childHasExited(child)) child.kill();
    await Promise.all(spawned.map(({ child }) => new Promise((resolve, reject) => {
      if (childHasExited(child)) return resolve();
      const timeout = setTimeout(() => {
        if (!childHasExited(child)) child.kill();
        reject(new Error(`test-owned backend child ${child.pid} did not exit during cleanup`));
      }, 5000);
      child.once('exit', () => { clearTimeout(timeout); resolve(); });
    })));
    fs.rmSync(tempRoot, { recursive: true, force: true });
  }
});

test('Electron Main rejects a test-owned listener squatting on its reserved random port', async t => {
  if (process.platform === 'win32') {
    t.skip('The controlled bind-race test relies on Linux loopback socket semantics; Windows GUI acceptance remains a separate manual gate.');
    return;
  }
  const fakeServerRequests = [];
  const fakeListener = http.createServer((request, response) => {
    fakeServerRequests.push({ url: request.url, headers: request.headers });
    response.writeHead(200, { 'content-type': 'application/json' });
    response.end(JSON.stringify({ status: 'CONNECTED', quotes: [{ symbol: 'BTCUSDT', price: '111.11' }] }));
  });
  await new Promise((resolve, reject) => {
    fakeListener.once('error', reject);
    fakeListener.listen(0, '127.0.0.1', resolve);
  });
  const fakePort = fakeListener.address().port;
  assert.notEqual(fakePort, 8765, 'the collision harness must only use its own random test port');

  const { tempRoot, tempDesktop } = prepareAppCopy();
  const app = new EventEmitter();
  app.isPackaged = false;
  app.requestSingleInstanceLock = () => true;
  app.setName = () => {};
  app.whenReady = () => Promise.resolve();
  let quitCalls = 0;
  app.quit = () => { quitCalls += 1; };
  const spawned = [];
  const dialogs = [];
  let failureResolve;
  const appFailed = new Promise(resolve => { failureResolve = resolve; });
  let beforeQuit;
  const originalOn = app.on;
  app.on = function(event, handler) {
    if (event === 'before-quit') beforeQuit = handler;
    return originalOn.call(this, event, handler);
  };
  const electron = {
    app,
    BrowserWindow: class extends EventEmitter {},
    ipcMain: { handle: () => {} },
    dialog: { showErrorBox: (title, message) => { dialogs.push({ title, message }); failureResolve({ title, message }); } },
  };
  const localRequire = createRequire(path.join(tempDesktop, 'main.cjs'));
  const nodeRequire = specifier => {
    if (specifier === 'electron') return electron;
    if (specifier === 'node:net') {
      return {
        createServer: () => {
          const reservation = {
            once: () => reservation,
            listen: (_port, _host, callback) => { queueMicrotask(callback); return reservation; },
            address: () => ({ port: fakePort }),
            close: callback => { queueMicrotask(() => callback?.()); return reservation; },
          };
          return reservation;
        },
      };
    }
    if (specifier === 'node:child_process') {
      const childProcess = requireFromProject(specifier);
      return {
        ...childProcess,
        spawn: (...args) => {
          const child = childProcess.spawn(...args);
          spawned.push({ child, command: args[0], args: args[1], options: args[2] });
          return child;
        },
      };
    }
    return localRequire(specifier);
  };

  try {
    const mainSource = fs.readFileSync(path.join(tempDesktop, 'main.cjs'), 'utf8');
    vm.runInNewContext(mainSource, {
      require: nodeRequire,
      __dirname: tempDesktop,
      __filename: path.join(tempDesktop, 'main.cjs'),
      process: { pid: process.pid, platform: process.platform, env: pythonPathEnv(), on: () => {} },
      Buffer,
      URL,
      console,
      setTimeout: (callback, delay, ...args) => setTimeout(callback, delay >= 1000 ? 10 : delay, ...args),
      clearTimeout,
      queueMicrotask,
    }, { filename: path.join(tempDesktop, 'main.cjs') });

    const failure = await waitFor(appFailed, 10000, 'Main did not report failure for the occupied test port');
    assert.ok(failure.message.includes('сервер'), failure.message);
    assert.equal(dialogs.length, 1);
    assert.equal(quitCalls, 1);
    assert.equal(spawned.length, 1);
    assert.equal(Number(spawned[0].args[spawned[0].args.indexOf('--port') + 1]), fakePort);
    assert.equal(spawned[0].options.env.SESSION_TOKEN.length, 64);
    assert.deepEqual(fakeServerRequests, [], 'Main must not send readiness proof, session token or market IPC traffic to the unverified listener');
    const backendLog = fs.readFileSync(path.join(tempRoot, '.local', 'backend-start.log'), 'utf8');
    assert.match(backendLog, /address already in use|Address already in use/i);
    assert.equal(backendLog.includes(spawned[0].options.env.SESSION_TOKEN), false);
  } finally {
    beforeQuit?.({ preventDefault() {} });
    for (const { child } of spawned) if (!childHasExited(child)) child.kill();
    await Promise.all(spawned.map(({ child }) => new Promise((resolve, reject) => {
      if (childHasExited(child)) return resolve();
      const timeout = setTimeout(() => {
        if (!childHasExited(child)) child.kill();
        reject(new Error(`test-owned backend child ${child.pid} did not exit during collision cleanup`));
      }, 5000);
      child.once('exit', () => { clearTimeout(timeout); resolve(); });
    })));
    await new Promise(resolve => fakeListener.close(resolve));
    fs.rmSync(tempRoot, { recursive: true, force: true });
  }
});
