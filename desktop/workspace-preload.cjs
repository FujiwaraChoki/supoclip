const { contextBridge, ipcRenderer } = require('electron')
const local = location.protocol === 'http:'
contextBridge.exposeInMainWorld('workspace', {
  mode: local ? 'local' : 'hosted',
  selfHost: String(local),
  pickVideo: () => ipcRenderer.send('pick-video'),
  switchMode: () => ipcRenderer.send('switch-workspace'),
  supports: path => ipcRenderer.sendSync('workspace-route', path),
  onCommand: callback => {
    const listener = (_, command) => callback(command)
    ipcRenderer.on('workspace-command', listener)
    return () => ipcRenderer.removeListener('workspace-command', listener)
  },
})
