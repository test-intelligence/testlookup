// The config-file layer: which file is read, what each key sets, and what happens
// when the file cannot be used. A wrong answer here sends results to the wrong
// server or project without an error, so each case checks the resolved values.
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import Module, { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import test, { beforeEach, afterEach } from 'node:test'

import { TestLookupReporter } from '../dist/testlookup-reporter.js'
import { clearTestLookupEnv } from './fake-server.mjs'

const { isConfigured, loadConfig, loadFileConfig } = createRequire(import.meta.url)('../dist/config-loader.js')

const saved = { cwd: process.cwd(), env: { ...process.env }, load: Module._load }
let work
let home

beforeEach(() => {
  clearTestLookupEnv()
  work = mkdtempSync(join(tmpdir(), 'tl-work-'))
  home = mkdtempSync(join(tmpdir(), 'tl-home-'))
  process.env.HOME = process.env.USERPROFILE = home
  process.chdir(work)
})

afterEach(() => {
  process.chdir(saved.cwd)
  for (const key of Object.keys(process.env)) if (!(key in saved.env)) delete process.env[key]
  Object.assign(process.env, saved.env)
  Module._load = saved.load
})

function write(path, text) {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, text)
}

/** Stands in for the optional `yaml` package: installed, or not. */
function yamlPackage(parse) {
  Module._load = function (request, ...rest) {
    if (request !== 'yaml') return saved.load.call(this, request, ...rest)
    if (!parse) throw Object.assign(new Error("Cannot find module 'yaml'"), { code: 'MODULE_NOT_FOUND' })
    return { parse }
  }
}

test('every properties key reaches its setting; junk lines do not', () => {
  write(join(work, 'testlookup.properties'), [
    '# comment', '! comment', '', 'no separator', 'testlookup.unknown=x', 'testlookup.token=',
    'testlookup.endpoint = http://lookup.invalid:8000/a=b', 'testlookup.api.key: key-test-only', 'testlookup.project=p',
    'testlookup.launch=l', 'testlookup.suite=s', 'testlookup.release=2.1', 'testlookup.build=77',
    'testlookup.branch=main', 'testlookup.commit=abc', 'testlookup.framework=jest',
  ].join('\r\n'))
  assert.deepEqual(loadFileConfig(), {
    baseUrl: 'http://lookup.invalid:8000/a=b', apiKey: 'key-test-only', projectId: 'p', launchName: 'l', suiteName: 's',
    releaseName: '2.1', buildNumber: '77', branch: 'main', commitHash: 'abc', framework: 'jest',
  })
})

test('the nearest file wins, in the documented order', () => {
  yamlPackage((text) => ({ ci: { branch: text } }))
  assert.equal(isConfigured(), false)
  assert.deepEqual(loadFileConfig(), {})
  const farthestFirst = [
    [join(home, '.testlookup', 'config.yaml'), 'yaml'],
    [join(home, '.testlookup', 'testlookup.properties'), 'properties'],
    [join(work, '.testlookup', 'config.yaml'), 'yaml'],
    [join(work, 'testlookup.yaml'), 'yaml'],
    [join(work, '.testlookup', 'testlookup.properties'), 'properties'],
    [join(work, 'testlookup.properties'), 'properties'],
  ]
  farthestFirst.forEach(([path, kind], i) => {
    write(path, kind === 'yaml' ? `file-${i}` : `testlookup.branch=file-${i}`)
    assert.equal(loadFileConfig().branch, `file-${i}`, path)
  })
  assert.equal(isConfigured(), true)
})

test('the environment beats the file, setting by setting', () => {
  write(join(work, 'testlookup.properties'), 'testlookup.url=http://file.invalid\ntestlookup.branch=from-file')
  process.env.TESTLOOKUP_URL = 'http://url.invalid'
  assert.deepEqual(loadConfig(), { baseUrl: 'http://url.invalid', branch: 'from-file' })
  process.env.TESTLOOKUP_ENDPOINT = 'http://endpoint.invalid'
  assert.equal(loadConfig().baseUrl, 'http://endpoint.invalid')
})

test('one TESTLOOKUP_* variable is enough to be configured', () => {
  process.env.TESTLOOKUP_PROJECT = 'p'
  assert.equal(isConfigured(), true)
})

test('YAML sections map to settings; a missing or odd section is ignored', () => {
  yamlPackage(JSON.parse)
  write(join(work, 'testlookup.yaml'), JSON.stringify({
    server: { url: 'http://yaml.invalid' }, auth: { api_key: '', token: 'tok-test-only' }, project: 'not a section',
    reporting: { launch_name: 'l', suite_name: 's', release_name: 'r', framework: 'mocha' }, ci: { commit_hash: 'abc', build_number: 77, branch: null },
  }))
  assert.deepEqual(loadFileConfig(), {
    baseUrl: 'http://yaml.invalid', token: 'tok-test-only', launchName: 'l', suiteName: 's', releaseName: 'r',
    framework: 'mocha', commitHash: 'abc', buildNumber: '77',
  })
})

test('a YAML file that cannot be used is skipped, not fatal', () => {
  write(join(work, 'testlookup.yaml'), 'x')
  for (const parse of [null, () => { throw new Error('bad yaml') }, () => null, () => 'text']) {
    yamlPackage(parse)
    assert.deepEqual(loadFileConfig(), {})
  }
})

test('an unreadable config file warns and is skipped', (t) => {
  mkdirSync(join(work, 'testlookup.properties')) // exists, but is a folder
  const warn = t.mock.method(console, 'warn', () => {})
  assert.deepEqual(loadFileConfig(), {})
  assert.equal(warn.mock.callCount(), 1)
})

test('login returns the token, and a refusal is an error', async (t) => {
  const sent = []
  let status = 200
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    sent.push({ url: String(url), body: String(init.body), method: init.method })
    return new Response(JSON.stringify(status === 200 ? { access_token: 'tok-test-only' } : { detail: 'no' }), { status })
  })
  assert.equal(await TestLookupReporter.login('http://lookup.invalid/', 'a b', 'p&q'), 'tok-test-only')
  assert.equal(sent[0].url, 'http://lookup.invalid/api/v1/auth/login')
  assert.equal(sent[0].method, 'POST')
  assert.deepEqual(Object.fromEntries(new URLSearchParams(sent[0].body)), { username: 'a b', password: 'p&q' })
  status = 401
  await assert.rejects(TestLookupReporter.login('http://lookup.invalid', 'a', 'b'), /401/)
})
