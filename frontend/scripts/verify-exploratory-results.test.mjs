import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { requiredFiles, verify } from './verify-exploratory-results.mjs'

function report() {
  const specs = Object.entries(requiredFiles).flatMap(([file, count]) => Array.from({ length: count }, (_, i) => ({
    file, title: `case ${i}`, tests: [{ expectedStatus: 'passed', status: 'expected', results: [{ status: 'passed', retry: 0 }] }],
  })))
  return { suites: [{ specs }], errors: [], stats: { expected: specs.length, unexpected: 0, flaky: 0, skipped: 0 } }
}

test('accepts the complete first-attempt inventory', () => assert.equal(verify(report()), 47))
for (const [name, change] of [
  ['missing file', r => { r.suites[0].specs = r.suites[0].specs.filter(s => s.file !== 'exploratory-analytics.spec.ts'); r.stats.expected -= 7 }],
  ['skipped case', r => { r.suites[0].specs[0].tests[0].results[0].status = 'skipped'; r.stats.skipped = 1 }],
  ['pass on retry', r => { r.suites[0].specs[0].tests[0].results[0].retry = 1 }],
  ['expected failure', r => { r.suites[0].specs[0].tests[0].expectedStatus = 'failed' }],
  ['global error', r => { r.errors.push({ message: 'web server stopped' }) }],
  ['collection only', r => { for (const s of r.suites[0].specs) s.tests[0].results = [] }],
]) {
  test(`rejects ${name}`, () => { const r = report(); change(r); assert.throws(() => verify(r)) })
}
