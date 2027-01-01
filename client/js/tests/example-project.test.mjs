// Issue 642: the Jest sample in client/examples/js/jest_smoke is run by hand, not in CI. This holds the parts of it
// that would break without a message: the reporter's name, its settings file, and the placeholder key.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'

const SAMPLE = new URL('../../examples/js/jest_smoke/', import.meta.url)
const require = createRequire(import.meta.url)
const pkg = require('../package.json')
const read = (name) => readFileSync(new URL(name, SAMPLE), 'utf8')

test('the sample registers a reporter that this package exports', () => {
  const { reporters } = require('../../examples/js/jest_smoke/jest.config.js')
  assert.deepEqual(reporters, ['default', 'testlookup-reporter/jest-reporter'])
  const target = pkg.exports['./jest-reporter'].default
  assert.ok(existsSync(new URL(`../${target}`, import.meta.url)), target)
})

test('the sample pins Jest to one version that this package supports', () => {
  const { devDependencies } = JSON.parse(read('package.json'))
  assert.match(devDependencies.jest, /^\d+\.\d+\.\d+$/)
  assert.ok(Number(devDependencies.jest.split('.')[0]) >= Number(/\d+/.exec(pkg.peerDependencies.jest)[0]))
})

test('the sample ships placeholders, and its guide installs the version that npm pack writes', () => {
  const settings = Object.fromEntries(
    read('testlookup.properties').split('\n').filter((line) => /^[^#]+=/.test(line)).map((line) => line.trim().split('=')),
  )
  assert.equal(settings['testlookup.endpoint'], 'https://testlookup.example.com')
  assert.equal(settings['testlookup.api.key'], 'qai_your_api_key_here')
  assert.ok(settings['testlookup.project'])
  assert.ok(read('README.md').includes(`testlookup-reporter-${pkg.version}.tgz`))
})
