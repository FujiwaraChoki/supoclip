const { app, BrowserWindow, Menu, ipcMain, safeStorage, shell } = require('electron')
const { configureSession, routes } = require('./workspace.cjs')
const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { createStack, credentials, freePorts, freeSpace, localURL } = require('./stack.cjs')

// Chromium otherwise selects basic_text on some Linux window managers.
if (process.platform === 'linux' && !/kde/i.test(process.env.XDG_CURRENT_DESKTOP || '') &&
    !app.commandLine.hasSwitch('password-store')) {
  app.commandLine.appendSwitch('password-store', 'gnome-libsecret')
}

const setupURL = pathToFileURL(path.join(__dirname, 'ui', 'index.html')).href
const stackDir = path.join(app.isPackaged ? process.resourcesPath : __dirname, 'stack')
const stack = createStack(stackDir)
const vault = path.join(app.getPath('userData'), 'providers.bin')
const preference = path.join(app.getPath('userData'), 'workspace')
// Which provider was saved and when. Not secret; lets setup describe the saved keys without the keychain.
const summary = path.join(app.getPath('userData'), 'local-setup.json')
let current
let initialState
let busy = false

function write(file, data) {
  fs.writeFileSync(file + '.tmp', data, { mode: 0o600 })
  fs.renameSync(file + '.tmp', file)
}

function external(url) {
  if (new URL(url).protocol === 'https:') shell.openExternal(url).catch(() => {})
}

function switchWorkspace() {
  display('setup')
}

ipcMain.on('workspace-route', (event, name) => {
  event.returnValue = typeof name === 'string' && routes.test(name)
})
// The file chooser requires a user gesture. Only honor a pending native menu command.
let pendingOpen
ipcMain.on('pick-video', event => {
  if (event.sender !== current?.webContents || event.senderFrame !== event.sender.mainFrame ||
      pendingOpen?.sender !== event.sender || pendingOpen.until < Date.now()) return
  pendingOpen = null
  event.sender.executeJavaScript("document.getElementById('video-upload')?.click()", true).catch(() => {})
})
ipcMain.on('switch-workspace', event => {
  if (event.sender === current?.webContents && event.senderFrame === event.sender.mainFrame) switchWorkspace()
})

function display(mode, error) {
  const setup = mode === 'setup'
  const origin = mode === 'local' ? localURL : 'https://www.supoclip.com'
  const previous = current
  const win = new BrowserWindow({
    ...(previous?.getBounds() ?? { width: 1200, height: 810 }),
    minWidth: 900, minHeight: 640, show: false,
    // Setup shares the workspace's 40px title bar so switching never changes the window chrome.
    titleBarStyle: 'hidden',
    titleBarOverlay: process.platform === 'darwin' ? false : { height: 40 },
    autoHideMenuBar: true,
    webPreferences: {
      sandbox: true, contextIsolation: true, nodeIntegration: false,
      partition: setup ? 'setup' : 'persist:' + mode,
      preload: path.join(__dirname, setup ? 'preload.cjs' : 'workspace-preload.cjs'),
    },
  })
  current = win
  const web = win.webContents
  if (!setup) configureSession(web.session, origin)
  function internal(url) {
    const target = new URL(url)
    return !setup && target.origin === origin && routes.test(target.pathname)
  }
  web.session.setPermissionRequestHandler((_web, _permission, respond) => respond(false))
  web.setWindowOpenHandler(({ url }) => {
    if (internal(url)) web.loadURL(url).catch(() => {})
    else external(url)
    return { action: 'deny' }
  })
  function guard(event, url) {
    if (internal(url)) return
    event.preventDefault()
    external(url)
  }
  web.on('will-navigate', guard)
  web.on('will-redirect', guard)
  win.once('ready-to-show', () => {
    if (win === current) win.show()
  })
  win.on('closed', () => { if (win === current) current = null })
  if (setup) initialState = { configured: fs.existsSync(vault), resume: false, error, saved: savedSummary() }
  win.loadURL(setup ? setupURL : origin + '/').catch(() => {
    if (win === current && !setup) display('setup', 'Could not reach SupoClip. Check your connection and try again.')
  })
  previous?.destroy()
}

function handle(name, action) {
  ipcMain.handle(name, async (event, input) => {
    if (event.sender !== current?.webContents || event.senderFrame !== event.sender.mainFrame ||
        event.senderFrame.url !== setupURL) throw Error('Unavailable')
    try {
      return await action(input, event.sender)
    } catch (error) {
      return error.code
        ? { ok: false, reason: 'storage', message: 'SupoClip could not read or write its settings. Check the app data folder permissions.' }
        : { ok: false, reason: error.reason, message: error.message }
    }
  })
}

handle('state', () => initialState)
// Every check runs and reports on its own, so one problem never hides another.
handle('check', async () => {
  const outcome = (promise, detail) => promise.then(
    value => ({ state: 'ok', detail: detail(value) }),
    error => ({ state: 'bad', reason: error.reason, detail: error.code ? 'Could not check this.' : error.message }))
  const docker = await outcome(stack.check(), ({ compose }) => 'Running with Linux containers and Compose ' + compose + '.')
  const items = {
    docker,
    keychain: await outcome(Promise.resolve().then(requireKeychain), () => 'Keys will be encrypted with your system keychain.'),
    ports: await outcome(freePorts(stackDir), () => 'Ports 13107 and 18000 are free.'),
    disk: await outcome(freeSpace(app.getPath('userData')), gib => gib + ' GiB free on this drive.'),
  }
  if (items.disk.state === 'ok' && parseInt(items.disk.detail, 10) < 20) items.disk.state = 'warn'
  const ok = ['docker', 'keychain', 'ports'].every(name => items[name].state === 'ok')
  return { ok, items }
})
handle('hosted', () => {
  write(preference, 'hosted')
  display('hosted')
  return { ok: true }
})

async function manage(action) {
  if (busy) return { ok: false, message: 'A Docker operation is already running.' }
  busy = true
  try {
    await action()
    return { ok: true }
  } finally {
    busy = false
  }
}

handle('stop', () => manage(async () => {
  await stack.stop()
  write(preference, 'hosted')
}))
function requireKeychain() {
  if (!safeStorage.isEncryptionAvailable() ||
      (process.platform === 'linux' && safeStorage.getSelectedStorageBackend() === 'basic_text')) {
    throw Object.assign(Error('No unlocked system keychain was found.'), { reason: 'keychain' })
  }
}

handle('local', (input, sender) => manage(async () => {
  requireKeychain()
  let config
  if (fs.existsSync(vault)) {
    try {
      config = JSON.parse(safeStorage.decryptString(fs.readFileSync(vault)))
    } catch {
      throw Object.assign(Error('Your saved keys could not be unlocked with this keychain.'), { reason: 'keychain' })
    }
  }
  if (input) {
    config = credentials(input, config)
    write(vault, safeStorage.encryptString(JSON.stringify(config)))
    write(summary, JSON.stringify({ provider: input.provider, savedAt: new Date().toISOString() }))
  }
  if (!config) throw Object.assign(Error('Enter your provider keys first.'), { reason: 'keys' })
  await stack.start(config, message => {
    if (!sender.isDestroyed()) sender.send('progress', message)
  })
  if (!sender.isDestroyed()) {
    write(preference, 'local')
    display('local')
  }
}))

function savedSummary() {
  try {
    const { provider, savedAt } = JSON.parse(fs.readFileSync(summary, 'utf8'))
    return { provider: String(provider), savedAt: String(savedAt) }
  } catch {
    return null
  }
}

function openWorkspace() {
  const mode = fs.existsSync(preference) && fs.readFileSync(preference, 'utf8')
  // Setup is a transient screen. Only resume Docker after a successful local start.
  if (mode === 'local' && fs.existsSync(vault)) {
    display('setup')
    initialState.resume = true
  } else {
    display('hosted')
  }
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', () => { current?.restore(); current?.focus() })
  app.whenReady().then(() => {
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      ...(process.platform === 'darwin' ? [{ role: 'appMenu' }] : []),
      { label: 'Workspace', submenu: [
        { label: 'New Generation', accelerator: 'CmdOrCtrl+N', click: () => current?.webContents.send('workspace-command', '/') },
        { label: 'Open Video…', accelerator: 'CmdOrCtrl+O', click() {
          pendingOpen = { sender: current?.webContents, until: Date.now() + 5000 }
          current?.webContents.send('workspace-command', 'open')
        } },
        { label: 'Library', accelerator: 'CmdOrCtrl+L', click: () => current?.webContents.send('workspace-command', '/list') },
        { label: 'Switch Workspace…', accelerator: 'CmdOrCtrl+,', click: switchWorkspace },
        { role: 'quit' },
      ] },
      { role: 'editMenu' },
      { label: 'View', submenu: [
        { role: 'reload' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { role: 'togglefullscreen' },
      ] },
      { role: 'windowMenu' },
    ]))
    openWorkspace()
    app.on('activate', () => { if (!current) openWorkspace() })
  })
  app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit() })
}
