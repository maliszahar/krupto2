const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('marketApi', Object.freeze({
  request: (path) => ipcRenderer.invoke('market:get', path),
}));
