import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { fileURLToPath } from 'node:url'
import net from 'node:net'

const run = promisify(execFile)
const cwd = fileURLToPath(new URL('../', import.meta.url))
// Exercise the standard Playwright setup with closed stdin and CI=1.
// An occupied port must fail, never reuse a user server.
test('CI webServer starts with closed stdin and exits without leaving its port occupied', { timeout: 70000 }, async () => {
  const { stdout } = await run(process.execPath, [
    'node_modules/@playwright/test/cli.js', 'test', '--config', 'playwright.ci.config.ts',
    'tests/ci-e2e/web-server-lifecycle.spec.ts', '--retries=0', '--reporter=line', '--global-timeout=45000',
  ], { cwd, env: { ...process.env, CI: '1' }, timeout: 60000, maxBuffer: 1024 * 1024 })
  assert.match(stdout, /1 passed/)
  const port = net.createServer()
  await new Promise((resolve, reject) => { port.once('error', reject); port.listen(4179, '127.0.0.1', resolve) })
  await new Promise((resolve, reject) => port.close(error => error ? reject(error) : resolve()))
})

test('an occupied port fails without taking ownership of the existing server', { timeout: 70000 }, async () => {
  const existing = net.createServer()
  await new Promise((resolve, reject) => { existing.once('error', reject); existing.listen(4179, '127.0.0.1', resolve) })
  try {
    await assert.rejects(run(process.execPath, [
      'node_modules/@playwright/test/cli.js', 'test', '--config', 'playwright.ci.config.ts',
      'tests/ci-e2e/web-server-lifecycle.spec.ts', '--reporter=line', '--global-timeout=45000',
    ], { cwd, env: { ...process.env, CI: '1' }, timeout: 60000 }), error => {
      assert.match(error.stdout + error.stderr, /Port 4179 is already in use/)
      return true
    })
    assert.equal(existing.listening, true)
  } finally {
    await new Promise((resolve, reject) => existing.close(error => error ? reject(error) : resolve()))
  }
})
