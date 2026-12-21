const test = require('node:test')
const assert = require('node:assert/strict')
const { createServer } = require('node:net')
const { createStack, credentials, explain, freePorts } = require('./stack.cjs')

const input = { provider: 'openai', apiKey: 'demo-model', assemblyKey: 'demo-speech' }

test('key replacement preserves encryption and database access and drops the prior provider', () => {
  const original = credentials(input)
  const changed = credentials({ ...input, provider: 'google' }, original)
  assert.equal(changed.GOOGLE_API_KEY, input.apiKey)
  assert.equal(changed.OPENAI_API_KEY, undefined)
  assert.deepEqual(changed.secrets, original.secrets)
  assert.notDeepEqual(credentials(input).secrets, original.secrets)
  for (const invalid of [{ apiKey: '' }, { assemblyKey: 'a\nb' }, { provider: 'PATH' }]) {
    assert.throws(() => credentials({ ...input, ...invalid }))
  }
})

function harness(overrides = {}) {
  const calls = []
  const answers = { context: 'unix:///docker.sock', info: 'linux/aarch64', compose: 'v2.23.0', ...overrides }
  const stack = createStack('.', async (_, args, env) => {
    calls.push({ args, env })
    if (args[0] === 'image' && !answers.image) throw Error('missing')
    return answers[args[0]]
  }, { services: { backend: { image: 'api' }, frontend: { image: 'web' } } })
  return { stack, calls }
}

test('Docker must run locally with Linux containers and Compose support', async () => {
  for (const [problem, reason] of [[{ context: 'ssh://example.com' }, 'docker-context'],
    [{ info: 'windows/amd64' }, 'docker-windows'], [{ compose: '2.12.0' }, 'compose']]) {
    const { stack, calls } = harness(problem)
    await assert.rejects(stack.start(credentials(input), () => {}), error => error.reason === reason)
    assert.ok(!calls.some(call => call.args.includes('up')))
  }
  assert.deepEqual(await harness().stack.check(), { arch: 'aarch64', compose: '2.23.0' })
})

test('Docker failures become short, actionable reasons without raw output', () => {
  const cases = [
    ['Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?', 'docker-stopped'],
    ['error during connect: this error may indicate that the docker daemon is not running', 'docker-stopped'],
    ['permission denied while trying to connect to the Docker daemon socket', 'docker-permission'],
    ['Bind for 127.0.0.1:13107 failed: port is already allocated', 'ports'],
    ['write /var/lib/docker/tmp: no space left on device', 'disk'],
    ['secret=demo-model unexpected failure', 'build'],
  ]
  for (const [stderr, reason] of cases) {
    const error = explain(stderr, 'The build did not finish.', 'build')
    assert.equal(error.reason, reason)
    assert.ok(!error.message.includes('demo-model'))
    assert.ok(!error.message.includes('/var/'))
  }
})

test('ports held by another app are named; SupoClip\'s own containers do not count', async () => {
  // An ephemeral port, so a running local workspace on this machine can't affect the test.
  const server = createServer()
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address()
  try {
    await assert.rejects(freePorts('.', async () => '', [port]),
      error => error.reason === 'ports' && error.message.includes(String(port)))
    await freePorts('.', async () => '127.0.0.1:' + port + '->3000/tcp', [port])
  } finally {
    await new Promise(resolve => server.close(resolve))
  }
})

test('only startup receives keys, waits for healthy services and selects native ARM images', async () => {
  const { stack, calls } = harness()
  const phases = []
  await stack.start(credentials(input), update => phases.push(update.phase + ':' + update.state))
  assert.deepEqual(phases, ['check:active', 'check:done', 'build:active', 'build:done', 'start:active', 'start:done'])
  const up = calls.at(-1)
  assert.ok(up.args.includes('--wait'))
  assert.equal(up.env.OPENAI_API_KEY, input.apiKey)
  assert.equal(up.env.BACKEND_PLATFORM, 'linux/arm64')
  assert.ok(calls.at(-2).args.includes('build'))
  await stack.stop()
  assert.ok(calls.at(-1).args.includes('stop'))
  for (const call of calls) {
    assert.ok(!call.args.join(' ').includes(input.apiKey))
    if (call !== up) assert.equal(call.env.OPENAI_API_KEY, undefined)
  }
})

test('a returning user with both images skips the build', async () => {
  const { stack, calls } = harness({ image: 'present' })
  const phases = []
  await stack.start(credentials(input), update => phases.push(update.phase + ':' + update.state))
  assert.ok(!calls.some(call => call.args.includes('build')))
  assert.ok(phases.includes('build:skipped'))
})
