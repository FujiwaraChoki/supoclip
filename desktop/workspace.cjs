const fs = require('node:fs/promises')
const path = require('node:path')

const routes = /^\/(?:sign-in|sign-up|forgot-password|reset-password|list|analytics|settings(?:\/(?:api-keys|social|creator-program))?|tasks\/[\w-]+(?:\/edit)?)?$/
const asset = /^\/(?:assets\/[\w.-]+|(?:billing|tours)\/[\w./-]+|logo\.png|discord-mark\.svg)$/
const types = {
  '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp',
  '.mp4': 'video/mp4', '.woff2': 'font/woff2', '.html': 'text/html',
}
const configured = new WeakSet()

// Keep the service's origin so the shared auth client, streaming API and media
// requests retain their cookie and CORS semantics. Documents always come from disk.
function configureSession(session, origin, directory = path.join(__dirname, 'client')) {
  if (configured.has(session)) return
  configured.add(session)
  // Electron's main-process fetch drops Chromium's Origin on forwarded POSTs.
  // Restore the document origin only for this partition's own API requests.
  session.webRequest.onBeforeSendHeaders((details, callback) => {
    const url = new URL(details.url)
    const headers = details.requestHeaders
    if (url.origin === origin && url.pathname.startsWith('/api/') &&
        !['GET', 'HEAD', 'OPTIONS'].includes(details.method)) {
      if (!headers.Origin || headers.Origin === 'null') headers.Origin = origin
    }
    callback({ requestHeaders: headers })
  })
  session.protocol.handle(new URL(origin).protocol.slice(0, -1), async request => {
    const url = new URL(request.url)
    const name = url.pathname
    if (url.origin === origin && (routes.test(name) || asset.test(name))) {
      const file = routes.test(name) ? 'index.html' : name.slice(1)
      if (file.split('/').includes('..')) return new Response(null, { status: 400 })
      try {
        const bytes = await fs.readFile(path.join(directory, file))
        return new Response(bytes, { headers: {
          'Content-Type': types[path.extname(file)] || 'application/octet-stream',
          'X-Content-Type-Options': 'nosniff',
          'Cache-Control': 'no-store',
        } })
      } catch {
        return new Response(null, { status: 404 })
      }
    }
    if (url.origin === origin && !name.startsWith('/api/')) return new Response(null, { status: 404 })
    return session.fetch(request, { bypassCustomProtocolHandlers: true })
  })
  session.on('will-download', (_, item, contents) => {
    const win = contents?.getOwnerBrowserWindow()
    if (!win) return
    item.on('updated', () => {
      if (!win.isDestroyed()) win.setProgressBar(item.getTotalBytes() ? item.getReceivedBytes() / item.getTotalBytes() : 2)
    })
    item.once('done', () => { if (!win.isDestroyed()) win.setProgressBar(-1) })
  })
}

module.exports = { configureSession, routes }
