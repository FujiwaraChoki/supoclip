// Package only build inputs from version control. Never copy a checkout wholesale.
const fs = require('node:fs')
const path = require('node:path')
const { execFileSync } = require('node:child_process')
const yaml = require('yaml')
const root = path.resolve(__dirname, '..')
const out = path.join(__dirname, 'stack')
const inputs = [
  'LICENSE', 'CHANGELOG.md', 'init.sql', '.dockerignore',
  'frontend', 'backend/Dockerfile', 'backend/LICENSE', 'backend/pyproject.toml',
  'backend/uv.lock', 'backend/src', 'backend/fonts', 'backend/transitions',
]
const hash = require('node:crypto').createHash('sha256')
let files = execFileSync('git', ['ls-files', '-z', '--', ...inputs], { cwd: root, encoding: 'utf8' })
// Local development may import a new module before it has been staged.
if (process.argv.includes('--dev')) {
  files += execFileSync('git', ['ls-files', '-z', '--others', '--exclude-standard', '--',
    'backend/src/**/*.py', 'backend/src/migrations/sql/*.sql', 'frontend/src/**/*.ts',
    'frontend/src/**/*.tsx', 'frontend/prisma/migrations/*/migration.sql',
  ], { cwd: root, encoding: 'utf8' })
}
fs.rmSync(out, { recursive: true, force: true })
for (const file of files.split('\0')) {
  if (!file || /(^|\/)\.env|^frontend\/(tests|e2e)\//.test(file)) continue
  const source = path.join(root, file)
  if (!fs.lstatSync(source).isFile()) throw Error('Expected a regular build input')
  const target = path.join(out, file)
  fs.mkdirSync(path.dirname(target), { recursive: true })
  hash.update(file).update(fs.readFileSync(source))
  fs.copyFileSync(source, target)
}
fs.mkdirSync('build', { recursive: true })
fs.copyFileSync('stack/frontend/src/app/icon.png', 'build/icon.png')

// Derive the desktop project from the same pinned Dockerfiles and health checks.
const compose = yaml.parse(fs.readFileSync(path.join(root, 'docker-compose.yml'), 'utf8'))
const tag = hash.update(JSON.stringify(compose)).update(fs.readFileSync(__filename)).digest('hex').slice(0, 16)
const services = {}
for (const name of ['postgres', 'redis', 'backend', 'worker', 'ai-worker', 'frontend']) {
  const service = services[name] = compose.services[name]
  delete service.container_name
  service.healthcheck.interval = '10s'
  if (name !== 'postgres') service.volumes = service.volumes.filter(v => !v.startsWith('.'))
  if (name === 'redis') delete service.ports
  if (service.platform) {
    service.image = 'supoclip-desktop-backend:' + tag
    if (name !== 'backend') delete service.build
    else service.build.args.BACKEND_CPU_ONLY = 'true'
  }
}
services.backend.ports = ['127.0.0.1:18000:8000']
services.frontend.ports = ['127.0.0.1:13107:3107']
services.frontend.image = 'supoclip-desktop-frontend:' + tag
services.frontend.build.target = 'runner'
const volumes = { uploads: {}, clips: {}, redis_data: {}, postgres_data: {} }
fs.writeFileSync(path.join(out, 'compose.json'), JSON.stringify({ services, volumes }).replaceAll('supoclip_password', '${DESKTOP_DB_PASSWORD}'))
