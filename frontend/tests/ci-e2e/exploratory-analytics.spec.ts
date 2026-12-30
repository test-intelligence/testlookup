/** December 29 regressions through the real router/UI with fail-closed API fixtures.
 * These assert browser behavior, not the server's aggregation or persistence.
 */
import { expect, test, type Page } from '@playwright/test'
import type { ApiHandlers } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { NOW, OVERVIEW_ON, PROJECT_ID, SUMMARY_REPORT_ON, runs, summaryReport } from '../visual/production/fixtures'
import { flakyHandlers } from '../visual/production/fixtures-pages'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const metric = (page: Page, title: string) => page.locator('[data-metric-card]').filter({ has: page.getByText(title, { exact: true }) })
const SUMMARY = '/api/v1/metrics/summary'
const TRENDS = '/api/v1/metrics/trends'

function dashboard(initial: 'empty' | 'zero' | 'inconsistent') {
  let state = initial
  const oldRun = { ...runs()[0], created_at: '2026-08-13T09:00:00Z', start_time: '2026-01-01T00:00:00Z' }
  const handlers: ApiHandlers = [
    ['/api/v1/runs', ({ url }) => {
      const currentRun = { ...oldRun, created_at: NOW.toISOString(), start_time: NOW.toISOString(),
        passed_tests: 0, failed_tests: 5, skipped_tests: 0, broken_tests: 0, unknown_tests: 0,
        total_tests: 5, pass_rate: 0, status: 'FAILED' }
      const items = state === 'zero' ? [currentRun] : url.searchParams.get('days') === '0' ? [oldRun] : []
      return { items, total: items.length, page: 1, size: Number(url.searchParams.get('size') ?? 1), pages: items.length }
    }],
    [SUMMARY, () => ({
      release_readiness: 'RED',
      total_executions_7d: { value: state === 'zero' ? 5 : 0 },
      avg_pass_rate_7d: { value: 0, basis: 'executions', basis_label: 'per test execution' },
      active_defects: { value: 0 }, flaky_test_count: { value: 0 },
      new_failures_24h: { value: 0 }, avg_duration_ms: { value: 0 },
    })],
    [TRENDS, ({ url }) => ({ period_days: Number(url.searchParams.get('days') ?? 30), data: state === 'empty' ? [] : [
      { date: '2026-09-18', total: 5, passed: 0, failed: 5, broken: 0, skipped: 0, pass_rate: 0 },
    ] })],
    ...OVERVIEW_ON,
  ]
  return { handlers, reconcile: () => { state = 'zero' } }
}

test('TL-03 TL-04: an empty sample is unavailable and both latest-run ages use received time', async ({ page }) => {
  const { api, errors } = await openRollout(page, '/overview', {
    handlers: dashboard('empty').handlers, days: 14,
    ready: p => p.getByTestId('overview-empty-window'),
  })
  await expect(metric(page, 'Avg pass rate')).not.toContainText('0%')
  await expect(metric(page, 'Avg pass rate')).toContainText('—')
  await expect(page.getByTestId('overview-empty-window')).toContainText('36 days ago')
  await expect(page.locator('[data-page-header]')).toContainText('Last run 36 days ago')
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TL-04 control: five failed executions have a measured zero percent pass rate', async ({ page }) => {
  const { api, errors } = await openRollout(page, '/overview', {
    handlers: dashboard('zero').handlers,
    ready: p => p.getByText('Total executions', { exact: true }),
  })
  await expect(metric(page, 'Total executions')).toContainText('5')
  await expect(metric(page, 'Avg pass rate')).toContainText('0%')
  await expect(page.getByTestId('overview-empty-window')).toHaveCount(0)
  await expect(page.getByTestId('overview-aggregate-conflict')).toHaveCount(0)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TL-27: inconsistent aggregates explain the conflict and Refresh re-reads both sources', async ({ page }) => {
  const world = dashboard('inconsistent')
  const { api, errors } = await openRollout(page, '/overview', {
    handlers: world.handlers,
    ready: p => p.getByTestId('overview-aggregate-conflict'),
  })
  await expect(page.getByTestId('overview-aggregate-conflict')).toContainText('not an empty window')
  await expect(page.getByTestId('overview-empty-window')).toHaveCount(0)
  await networkQuiet(page, api)
  const before = [requestsTo(api, SUMMARY).length, requestsTo(api, TRENDS).length]
  world.reconcile()
  await page.getByRole('button', { name: 'Refresh dashboard' }).click()
  await expect(page.getByTestId('overview-aggregate-conflict')).toHaveCount(0)
  await expect(metric(page, 'Total executions')).toContainText('5')
  await networkQuiet(page, api)
  expect(requestsTo(api, SUMMARY).length).toBeGreaterThan(before[0])
  expect(requestsTo(api, TRENDS).length).toBeGreaterThan(before[1])
  assertHermetic(api, errors)
})

for (const legacyRate of [null, 100]) {
  test(`TL-15 TL-16: flaky history stays a count with ${legacyRate === null ? 'unavailable' : 'legacy'} rate; denominator labels survive aggregation changes`, async ({ page }) => {
    const handlers: ApiHandlers = [
      ['/api/v1/reports/summary', request => {
        const report = summaryReport(request)
        return { ...report, flaky_test_count: 73, flaky_rate_pct: legacyRate,
          suites: [{ ...report.suites[0], total: 10, passed: 4, failed: 1, skipped: 5, broken: 0,
            pass_rate_pct: 40, weighted_pass_rate_pct: 80 }], top_failing_tests: [], run_count: 1, totals: {
          ...report.totals, total_test_cases: 10, passed: 4, failed: 1, skipped: 5, broken: 0, evaluated: 5,
          pass_rate_pct: 40, weighted_pass_rate_pct: 80, fail_rate_pct: 10, skip_rate_pct: 50, broken_rate_pct: 0,
        } }
      }],
      ...SUMMARY_REPORT_ON,
    ]
    const { api, errors } = await openRollout(page, '/reports/summary', {
      handlers, ready: p => p.getByRole('region', { name: 'Summary KPIs' }),
    })
    for (const mode of ['Latest run per suite', 'All runs in window']) {
      if (mode === 'All runs in window') await page.getByRole('radio', { name: mode }).click()
      const flaky = page.locator('[data-summary-flaky]')
      await expect(flaky).toContainText('73')
      await expect(flaky).toContainText("history, all releases: each test's last 10 runs")
      await expect(flaky).not.toContainText('%')
      await expect(metric(page, 'Pass % · all tests')).toContainText('40.0%')
      await expect(page.locator('[data-summary-weighted]')).toHaveText('evaluated 80.0%')
      await expect(page.getByRole('columnheader', { name: 'Pass % · all tests', exact: true })).toBeVisible()
    }
    await networkQuiet(page, api)
    expect(requestsTo(api, '/api/v1/reports/summary').some(line => line.includes('mode=window'))).toBe(true)
    assertHermetic(api, errors)
  })
}

for (const timestamp of [null, '2026-09-17T06:00:00Z']) {
  test(`TL-08: ${timestamp ? 'cached timestamp' : 'unknown freshness'} becomes a refresh receipt and survives a new read`, async ({ page }) => {
    const base = flakyHandlers()
    const path = `/api/v1/projects/${PROJECT_ID}/flaky-coach`
    const handler = base.find(([matcher]) => matcher === path)
    if (!handler) throw new Error('Flaky fixture must implement the coach endpoint')
    const coach = handler[1]
    let analysisAsOf = timestamp
    const writes: string[] = []
    const handlers: ApiHandlers = [
      [path, request => ({ ...coach(request) as object, analysis_as_of: analysisAsOf })],
      [`${path}/refresh`, ({ url }) => {
        writes.push(url.searchParams.get('days') ?? '')
        analysisAsOf = NOW.toISOString()
        return { status: 'completed', flaky_tests_found: 9 }
      }, 'POST'],
      ...base,
    ]
    const { api, errors } = await openRollout(page, '/flaky', {
      handlers, ready: p => p.locator('[data-flaky-freshness]'),
    })
    const freshness = page.locator('[data-flaky-freshness]')
    await expect(freshness).toContainText(timestamp ? `Cached analysis as of ${timestamp}` : 'Analysis timestamp unavailable')
    await page.getByRole('button', { name: 'Refresh', exact: true }).click()
    await expect(freshness).toContainText('Analysis refreshed at')
    expect(writes).toEqual(['30'])
    await page.reload()
    await expect(freshness).toContainText(`Cached analysis as of ${NOW.toISOString()}`)
    await networkQuiet(page, api)
    assertHermetic(api, errors)
  })
}
