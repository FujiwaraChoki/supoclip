const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('desktop', {
  platform: process.platform,
  state: () => ipcRenderer.invoke('state'),
  hosted: () => ipcRenderer.invoke('hosted'),
  local: input => ipcRenderer.invoke('local', input),
  check: () => ipcRenderer.invoke('check'),
  stop: () => ipcRenderer.invoke('stop'),
  onProgress: callback => ipcRenderer.on('progress', (_, message) => callback(message)),
})
