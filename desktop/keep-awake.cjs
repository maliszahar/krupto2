// Захист від сну системи під час довгих операцій (майбутнє навчання моделей):
// Electron powerSaveBlocker типу 'prevent-app-suspension' не дає ОС заснути,
// але дозволено гасіння екрана — саме як просив користувач («пк не засинав,
// тільки екран»). Модуль не залежить від electron напряму: blocker
// передається з main.cjs, тож логіку покрито юніт-тестами з фейком.
function createKeepAwake(blocker) {
  let blockerId = null;

  function stop() {
    if (blockerId === null) return;
    try {
      if (blocker && typeof blocker.stop === 'function' && blocker.isStarted(blockerId)) {
        blocker.stop(blockerId);
      }
    } catch {
      // Зупинка на виході не повинна ламати завершення застосунку.
    }
    blockerId = null;
  }

  function setEnabled(enabled) {
    if (enabled !== true) {
      stop();
      return { enabled: false, supported: Boolean(blocker && typeof blocker.start === 'function') };
    }
    if (blockerId !== null) return { enabled: true, supported: true };
    if (!blocker || typeof blocker.start !== 'function') {
      return { enabled: false, supported: false };
    }
    blockerId = blocker.start('prevent-app-suspension');
    return { enabled: true, supported: true };
  }

  return {
    setEnabled,
    stop,
    isEnabled: () => blockerId !== null,
  };
}

module.exports = { createKeepAwake };
