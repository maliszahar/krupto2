const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('marketApi', Object.freeze({
  get: (path) => ipcRenderer.invoke('market:get', path),
}));
