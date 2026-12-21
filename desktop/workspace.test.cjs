const test = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { configureSession, routes } = require('./workspace.cjs')

function harness(origin = 'https://example.com') {
  const session = {
    protocol: { handle(scheme, handler) { session.handler = handler; session.scheme = scheme } },
    webRequest: { onBeforeSendHeaders(listener) { session.headers = listener } },
    on() {},
    fetch(request, options) {
      assert.equal(options.bypassCustomProtocolHandlers, true)
      return request
    },
  }
  configureSession(session, origin, path.join(__dirname, 'renderer'))
  return session
}

test('workspace documents always resolve from the bundled app, including deep links', async () => {
  const session = harness()
  for (const route of ['/', '/sign-in', '/sign-up', '/forgot-password', '/list', '/tasks/demo', '/tasks/demo/edit?clip=sample', '/settings', '/analytics']) {
    const response = await session.handler(new Request('https://example.com' + route))
    assert.match(await response.text(), /id="root"/)
  }
  assert.equal(routes.test('/api/tasks'), false)
  for (const name of ['/admin', '/assets/../main.cjs', '/assets/%2e%2e%2fmain.cjs']) {
    assert.equal((await session.handler(new Request('https://example.com' + name))).status, 404)
  }
})

test('forwards API and media requests intact, including ranges and request bodies', async () => {
  const session = harness('http://localhost:13107')
  assert.equal(session.scheme, 'http')
  const media = new Request('http://localhost:13107/api/tasks/demo/clips/sample/file', { headers: { range: 'bytes=10-20' } })
  assert.equal(await session.handler(media), media)
  const post = new Request('http://localhost:13107/api/tasks/create', { method: 'POST', body: '{}' })
  assert.equal(await session.handler(post), post)
  const headers = {}
  for (const url of ['http://example.com/api/tasks', 'http://localhost:13107/assets/logo.svg', post.url]) {
    session.headers({ url, method: 'POST', requestHeaders: headers }, () => {})
    assert.equal(headers.Origin, url === post.url ? 'http://localhost:13107' : undefined)
  }
})
