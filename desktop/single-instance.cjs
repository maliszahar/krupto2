function registerSingleInstance(app, onSecondInstance) {
  if (typeof app?.requestSingleInstanceLock !== 'function') {
    throw new TypeError('Electron single-instance lock API is unavailable.');
  }
  if (!app.requestSingleInstanceLock()) {
    app.quit();
    return false;
  }
  app.on('second-instance', onSecondInstance);
  return true;
}

module.exports = { registerSingleInstance };
