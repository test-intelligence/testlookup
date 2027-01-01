import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import process from 'node:process'
import console from 'node:console'

// Minimum inventory: a narrowed grep, deleted file, skip or expected failure
// must not turn this required regression lane green. Update with reviewed tests.
export const requiredFiles = {
  'exploratory-administration.spec.ts': 4,
  'exploratory-analytics.spec.ts': 7,
  'exploratory-release-gate.spec.ts': 1,
  'exploratory-search-defects.spec.ts': 1,
  'exploratory-test-management.spec.ts': 3,
  'qa-mobile-failure-detail.spec.ts': 2,
  'getting-started-journey.spec.ts': 3,
  'settings-notifications.spec.ts': 7,
  'test-case-similar.spec.ts': 12,
  'test-case-http-exchanges.spec.ts': 7,
}

export function verify(report) {
  const failures = []
  const counts = {}
  let total = 0
  function visit(suite) {
    for (const spec of suite.specs ?? []) {
      const file = (spec.file ?? suite.file ?? '').split(/[\\/]/).at(-1)
      for (const test of spec.tests ?? []) {
        total++
        counts[file] = (counts[file] ?? 0) + 1
        if (test.expectedStatus !== 'passed' || test.status !== 'expected' || test.results?.length !== 1 ||
            test.results[0].status !== 'passed' || test.results[0].retry !== 0) {
          failures.push(`${file}: ${spec.title} did not pass once without retry`)
        }
      }
    }
    for (const child of suite.suites ?? []) visit(child)
  }
  visit(report)
  for (const [file, minimum] of Object.entries(requiredFiles)) {
    if ((counts[file] ?? 0) < minimum) failures.push(`${file}: expected at least ${minimum}, found ${counts[file] ?? 0}`)
  }
  if (report.errors?.length) failures.push('Playwright reported global errors')
  if (report.stats?.expected !== total || ['unexpected', 'flaky', 'skipped'].some(key => report.stats?.[key] !== 0)) {
    failures.push('Summary is missing or contains failures, flakes, skips or unexecuted tests')
  }
  if (failures.length) throw new Error(failures.join('\n'))
  return total
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const report = JSON.parse(readFileSync('test-results/exploratory-regression/results.json', 'utf8'))
  console.log(`Verified ${verify(report)} first-attempt regression passes; no skips or retries.`)
}
