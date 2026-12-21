const { spawn } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const path = require('node:path')
const os = require('node:os')
const { createServer } = require('node:net')
const { statfs } = require('node:fs/promises')

const localURL = 'http://localhost:13107'
const providers = new Map([
  ['openai', 'OPENAI_API_KEY'], ['google', 'GOOGLE_API_KEY'],
  ['anthropic', 'ANTHROPIC_API_KEY'], ['openrouter', 'OPENROUTER_API_KEY'],
])

function credentials(input, previous) {
  const key = providers.get(input?.provider)
  const valid = value => typeof value === 'string' && /^[!-~]{1,4096}$/.test(value.trim())
  if (!key || !valid(input.apiKey) || !valid(input.assemblyKey)) {
    throw failure('Enter both keys without spaces and choose a provider.', 'keys')
  }
  const secrets = previous?.secrets ?? Object.fromEntries([
    'BETTER_AUTH_SECRET', 'BACKEND_AUTH_SECRET', 'APP_SETTINGS_ENCRYPTION_KEY', 'REDIS_PASSWORD',
    'DESKTOP_DB_PASSWORD',
  ].map(name => [name, randomBytes(32).toString('hex')]))
  return { secrets, ASSEMBLY_AI_API_KEY: input.assemblyKey.trim(), [key]: input.apiKey.trim() }
}

// GUI launches have a different PATH. Keep unrelated API keys and Compose overrides out.
function environment(config, arch) {
  const env = {}
  for (const [key, value] of Object.entries(process.env)) {
    if (/^(home|userprofile|appdata|localappdata|systemroot|windir|temp|tmp|programdata|programfiles|xdg_runtime_dir|dbus_session_bus_address|docker_config|lang)$/i.test(key)) env[key] = value
  }
  env.PATH = [process.env.PATH, '/usr/local/bin', '/opt/homebrew/bin', '/usr/bin',
    path.join(os.homedir(), '.docker', 'bin'),
    process.platform === 'win32' && path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Docker', 'Docker', 'resources', 'bin'),
  ].filter(Boolean).join(path.delimiter)
  const { secrets, ...keys } = config ?? {}
  return { ...env, ...secrets, ...keys, NODE_ENV: 'production', SELF_HOST: 'true',
    BACKEND_PLATFORM: arch === 'aarch64' || arch === 'arm64' ? 'linux/arm64' : 'linux/amd64',
    NEXT_PUBLIC_APP_URL: localURL, BETTER_AUTH_URL: localURL, CORS_ORIGINS: localURL,
    NEXT_PUBLIC_API_URL: 'http://localhost:18000' }
}

function failure(message, reason) {
  return Object.assign(Error(message), { reason })
}

// Map Docker's stderr to a short, actionable message. Never forward raw output: it may contain credentials.
function explain(errors, message, reason) {
  if (/port is already allocated|address already in use|ports are not available/i.test(errors)) {
    return failure('Another app is using local port 13107 or 18000. Quit it, then try again.', 'ports')
  }
  if (/no space left/i.test(errors)) return failure('Docker ran out of disk space. Free some space, then try again.', 'disk')
  if (/permission denied.*docker|docker.*permission denied|access is denied/i.test(errors)) {
    return failure('Your account is not allowed to use Docker.', 'docker-permission')
  }
  if (/cannot connect to the docker daemon|is the docker daemon running|error during connect|docker_engine|dockerdesktop\w*engine|failed to connect to the docker api/i.test(errors)) {
    return failure('Docker is not running.', 'docker-stopped')
  }
  return failure(message, reason)
}

function docker(cwd, args, env, message, timeout = 20000, reason) {
  return new Promise((resolve, reject) => {
    const child = spawn('docker', args, { cwd, env, windowsHide: true, timeout, stdio: ['ignore', 'pipe', 'pipe'] })
    let output = ''
    let errors = ''
    child.stdout.on('data', chunk => { output = (output + chunk).slice(-4096) })
    child.stderr.on('data', chunk => { errors = (errors + chunk).slice(-4096) })
    child.on('error', () => reject(failure('SupoClip could not find Docker on this computer.', 'docker-missing')))
    child.on('close', code => {
      if (code === 0) return resolve(output.trim())
      reject(explain(errors, message, reason))
    })
  })
}

// Ports SupoClip's own containers already hold count as free.
async function freePorts(cwd, run = docker, ports = [13107, 18000]) {
  const ours = await run(cwd, ['ps', '--filter', 'label=com.docker.compose.project=supoclip-desktop',
    '--format', '{{.Ports}}'], environment(), 'Could not list Docker containers.').catch(() => '')
  const busy = []
  for (const port of ports) {
    if (ours.includes('127.0.0.1:' + port + '->')) continue
    await new Promise(resolve => {
      const server = createServer()
      server.once('error', () => { busy.push(port); resolve() })
      server.listen(port, '127.0.0.1', () => server.close(resolve))
    })
  }
  if (busy.length) {
    throw failure((busy.length > 1 ? 'Ports ' + busy.join(' and ') + ' are' : 'Port ' + busy[0] + ' is') +
      ' in use by another app. Quit it, then check again.', 'ports')
  }
}

async function freeSpace(dir) {
  const disk = await statfs(dir)
  return Math.floor(disk.bavail * disk.bsize / 1024 ** 3)
}

function createStack(cwd, run = docker, project = require(path.resolve(cwd, 'compose.json'))) {
  // Resolves to { arch, compose } or rejects with an Error carrying a `reason` the setup screen explains.
  async function check() {
    const env = environment()
    const step = (args, message, reason) => run(cwd, args, env, message, undefined, reason).catch(error => {
      error.reason ??= reason
      throw error
    })
    const endpoint = await step(['context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
      'Docker has no usable context.', 'docker-context')
    if (!/^(unix|npipe):/.test(endpoint)) throw failure('Docker points at a remote machine.', 'docker-context')
    const info = await step(['info', '--format', '{{.OSType}}/{{.Architecture}}'], 'Docker is not running.', 'docker-stopped')
    if (!info.startsWith('linux/')) throw failure('Docker is set to Windows containers.', 'docker-windows')
    const message = 'Docker Compose 2.17 or newer is missing.'
    const version = await step(['compose', 'version', '--short'], message, 'compose')
    const [, major, minor] = /^v?(\d+)\.(\d+)/.exec(version) || []
    if (!(major > 2 || (Number(major) === 2 && minor >= 17))) throw failure(message, 'compose')
    return { arch: info.split('/')[1], compose: version.replace(/^v/, '') }
  }

  const compose = (args, env, message, timeout, reason) =>
    run(cwd, ['compose', '-p', 'supoclip-desktop', '-f', 'compose.json', ...args], env, message, timeout, reason)
  return {
    check,
    // progress receives { phase: 'check' | 'build' | 'start', state: 'active' | 'done' | 'skipped', text }.
    async start(config, progress) {
      progress({ phase: 'check', state: 'active', text: 'Checking Docker…' })
      const { arch } = await check()
      progress({ phase: 'check', state: 'done', text: 'Docker is ready.' })
      const images = [project.services.backend.image, project.services.frontend.image]
      const built = await run(cwd, ['image', 'inspect', '--format', '{{.Id}}', ...images],
        environment(), 'Images missing').then(() => true, () => false)
      if (built) {
        progress({ phase: 'build', state: 'skipped', text: 'Images are up to date.' })
      } else {
        progress({ phase: 'build', state: 'active', text: 'Downloading and building images…' })
        await compose(['build', 'backend', 'frontend'], environment(null, arch),
          'The build did not finish.', 3600000, 'build')
        progress({ phase: 'build', state: 'done', text: 'Images built.' })
      }
      progress({ phase: 'start', state: 'active', text: 'Starting the database, queue, API, workers and web app…' })
      await compose(['up', '-d', '--no-build', '--wait', '--wait-timeout', '300'], environment(config, arch),
        'The services did not pass their health checks in time.', 900000, 'unhealthy')
      progress({ phase: 'start', state: 'done', text: 'All services are healthy.' })
    },
    async stop() {
      await check()
      await compose(['stop'], environment(), 'SupoClip could not stop its services.', 120000)
    },
  }
}

module.exports = { createStack, credentials, explain, freePorts, freeSpace, localURL }
