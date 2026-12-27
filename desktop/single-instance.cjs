function registerSingleInstance(app, onSecondInstance) {
  if (typeof app?.requestSingleInstanceLock !== 'function') {
    throw new TypeError('Electron single-instance lock API is unavailable.');
  }
  if (!app.requestSingleInstanceLock()) {
    // Owner is still running: the caller decides (takeOverSingleInstance).
    return false;
  }
  app.on('second-instance', onSecondInstance);
  return true;
}

/**
 * Newer launch wins: wait until the previous instance has quit and release
 * its lock, then take ownership. Resolves false if the lock is still held
 * after `timeoutMs`, so the caller can exit instead of running two copies.
 */
async function takeOverSingleInstance(app, onSecondInstance, options = {}) {
  const timeoutMs = options.timeoutMs ?? 20000;
  const intervalMs = options.intervalMs ?? 250;
  const now = options.now ?? Date.now;
  const sleep = options.sleep ?? (ms => new Promise(resolve => setTimeout(resolve, ms)));
  const deadline = now() + timeoutMs;
  for (;;) {
    if (app.requestSingleInstanceLock()) {
      app.on('second-instance', onSecondInstance);
      return true;
    }
    if (now() >= deadline) return false;
    await sleep(intervalMs);
  }
}

module.exports = { registerSingleInstance, takeOverSingleInstance };
