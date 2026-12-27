const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('marketApi', Object.freeze({
  request: (path) => ipcRenderer.invoke('market:get', path),
  // Лише для дозволених POST віртуального гаманця (рахунок, paper купівля/продаж);
  // Main додатково перевіряє маршрут і тіло, токен renderer не бачить.
  post: (path, body) => ipcRenderer.invoke('wallet:post', path, body),
  // ПК не засинає під час навчання (екран може гаснути); лише boolean.
  setKeepAwake: (enabled) => ipcRenderer.invoke('power:set-keep-awake', enabled === true),
  // Папка даних програми: показати поточну та перенести (лише режими, без шляхів від renderer).
  getDataDir: () => ipcRenderer.invoke('data-dir:get'),
  migrateDataDir: (mode) => ipcRenderer.invoke('data-dir:migrate', mode),
}));
