const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('marketApi', Object.freeze({
  request: (path) => ipcRenderer.invoke('market:get', path),
  // Лише для єдиного дозволеного POST (створення віртуального рахунку);
  // Main додатково перевіряє маршрут і тіло, токен renderer не бачить.
  post: (path, body) => ipcRenderer.invoke('wallet:post', path, body),
}));
