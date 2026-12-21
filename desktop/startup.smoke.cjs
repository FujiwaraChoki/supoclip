// Run after bundling, with the frontend and desktop dependencies installed.
const { _electron } = require('../frontend/node_modules/@playwright/test')
const { mkdtemp, rm, writeFile } = require('node:fs/promises')
const { tmpdir } = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function launch(profile) {
  const binary = process.argv[2]
  return _electron.launch({
    executablePath: binary ? path.resolve(binary) : require('electron'),
    args: [...(binary ? [] : [__dirname]), '--user-data-dir=' + profile],
  })
}

async function check(previousMode) {
  const profile = await mkdtemp(path.join(tmpdir(), 'supoclip-startup-'))
  if (previousMode) await writeFile(path.join(profile, 'workspace'), previousMode)
  const app = await launch(profile)
  try {
    const page = await app.firstWindow()
    await page.locator('input[type=email]').waitFor({ timeout: 15000 })
    assert.equal(new URL(page.url()).pathname, '/sign-in')
    assert.equal(await page.evaluate(() => window.workspace.mode), 'hosted')
    assert.equal(await page.locator('#view-choose').count(), 0)
    const opened = app.waitForEvent('window', { timeout: 8000 })
    await page.evaluate(() => window.workspace.switchMode()).catch(error => {
      if (!/destroyed|closed/.test(error.message)) throw error
    })
    const setup = await opened
    await setup.locator('#view-system').waitFor({ timeout: 8000 })
    assert.equal(await setup.locator('#view-choose').count(), 0)
  } finally {
    await app.close()
    await rm(profile, { recursive: true, force: true, maxRetries: 3 })
  }
}

check().then(() => check('setup')).then(() => console.log('Fresh and legacy profiles open directly to sign-in.'))
