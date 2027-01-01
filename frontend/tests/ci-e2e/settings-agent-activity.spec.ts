/**
 * Settings › Agent activity (`/settings/agent-activity`), hermetic.
 *
 * Two lists for one project. The governance ledger (`GET /projects/{id}/agent-runs?agent_id=&limit=&offset=`, 50 a
 * page) has a line for every run of a governed agent. Fix attempts (`GET /projects/{id}/fixer/attempts`, 25 a page)
 * has a line for every fix the Fixer tried; opening one reads that attempt (`GET /fixer/attempts/{id}`).
 *
 *  - A ledger line shows what the server sent: agent, mode, trigger, status, summary, tokens, cost, duration, time.
 *  - Opening a line shows its proposed and taken actions, the prompt digest, the run and a link to its source.
 *  - The agent filter is sent to the server and starts again at the first page; paging asks for the next 50.
 *  - "All projects" has no ledger: the page says so and asks the server for nothing.
 *  - A ledger that cannot be read says so and does not take the fix attempts down with it, and the reverse.
 *  - A fix attempt shows its outcome, its validation reruns and its draft pull request; opening it reads it once.
 *  - The list of attempts is read again every 5 s only while one is still in progress.
 *  - With no attempts the page says whether the Fixer is off or simply has not run.
 *  - A link to `#fix-attempts` brings that section into view.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock: 2026-09-18 12:00 UTC).
 */
import { expect, test, type Locator, type Page } from '@playwright/test'
import { openProductionPage, respond, type ApiHandlers, type ApiRequest, type MockedApi } from '../lib/production-pages'
import { assertHermetic, openRollout, requestsTo } from '../lib/rollout'
import { LAYOUT, NOW, PROJECT_ID, PROJECTS, USER } from '../visual/production/fixtures'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const RUNS_API = `/api/v1/projects/${PROJECT_ID}/agent-runs`
const ATTEMPTS_API = `/api/v1/projects/${PROJECT_ID}/fixer/attempts`
const FIXER_CONFIG_API = `/api/v1/projects/${PROJECT_ID}/agent-configs/fixer`
const attemptApi = (id: string) => `/api/v1/fixer/attempts/${id}`

const RUN_ID = '7c1d2e3f-0000-4000-8000-0000000000aa'
const FIX_ATTEMPTS_LINK = '/settings/agent-activity#fix-attempts'

// ── The ledger ─────────────────────────────────────────────────────────────

const entry = (n: number, over: Record<string, unknown> = {}) => ({
  id: `entry-${n}`, agent_id: 'investigator', project_id: PROJECT_ID, run_id: null, mode: 'shadow', trigger: 'manual',
  status: 'completed', summary: `Ledger line ${n}`, actions_proposed: [], actions_taken: [], tokens: 100 + n, cost_usd: 0,
  duration_ms: 500, prompt_registry_digest: null, created_at: '2026-09-18T09:00:00Z', details_path: null,
  ...over,
})

const INVESTIGATION = entry(1, {
  run_id: RUN_ID, mode: 'suggest', trigger: 'run_ingested', summary: 'Checkout timeouts traced to a slow payment stub',
  actions_proposed: ['Link defect QA-812 to the checkout suite', 'Quarantine test_pay_with_card'], actions_taken: [],
  tokens: 12345, cost_usd: 0.4249, duration_ms: 83_500, prompt_registry_digest: 'sha256:9f2c41d07a', created_at: '2026-09-18T11:30:00Z',
  details_path: `/deep-investigate?run=${RUN_ID}`,
})
const FIX = entry(2, {
  agent_id: 'fixer', trigger: 'schedule', status: 'failed', summary: 'One fix attempted, none validated',
  actions_proposed: [], actions_taken: ['Opened no pull request'], tokens: 900, cost_usd: 0.05, duration_ms: 640,
  created_at: '2026-09-17T23:05:00Z', details_path: FIX_ATTEMPTS_LINK,
})
/** An agent the page does not know by name, and a line with none of the optional details. */
const BARE = entry(3, { agent_id: 'triager', mode: 'act', status: 'cancelled', summary: 'Stopped by a QA lead' })

/** A ledger that pages and filters as the route does (`agent_investigations.py`). */
function ledger(all: ReturnType<typeof entry>[]): ApiHandlers[number] {
  return [RUNS_API, ({ url }: ApiRequest) => {
    const agent = url.searchParams.get('agent_id')
    const limit = Number(url.searchParams.get('limit'))
    const offset = Number(url.searchParams.get('offset'))
    const matching = agent ? all.filter((e) => e.agent_id === agent) : all
    return { items: matching.slice(offset, offset + limit), total: matching.length, limit, offset }
  }]
}

const many = (count: number, over: (n: number) => Record<string, unknown> = () => ({})) =>
  Array.from({ length: count }, (_, i) => entry(i + 1, over(i + 1)))

// ── Fix attempts ───────────────────────────────────────────────────────────

const attempt = (n: number, over: Record<string, unknown> = {}) => ({
  id: `attempt-${n}`, fixer_run_id: 'fixer-run-1', test_fingerprint: `fp-${n}`, test_name: `tests/checkout.spec.ts::case ${n}`,
  status: 'validated', attempt_no: 1, patch_summary: null, validation: null, pr_url: null, reason: null,
  created_at: '2026-09-18T10:00:00Z', completed_at: '2026-09-18T10:05:00Z',
  ...over,
})

const PR_URL = 'https://github.com/acme/shop/pull/77'
const OPENED = attempt(1, { status: 'pr_opened', attempt_no: 2, validation: { reruns: 5, passed: 5 }, pr_url: PR_URL, created_at: '2026-09-18T10:15:00Z' })
const REJECTED = attempt(2, { status: 'rejected_globs', test_name: 'tests/login.spec.ts::locks after five tries' })
const FLAKY_STILL = attempt(3, { status: 'failed_validation', validation: { reruns: 5, passed: 3 } })

const PATCH = '--- a/tests/checkout.spec.ts\n+++ b/tests/checkout.spec.ts\n-  await page.waitForTimeout(500)\n+  await expect(total).toBeVisible()'
const OPENED_DETAIL = {
  ...OPENED, reason: 'The test raced the totals request; it now waits for the total.', patch: PATCH,
  runner_log_digest: 'sha256:51ab77c0de', ledger_run_id: 'a1b2c3d4-0000-4000-8000-000000000001',
}

const attempts = (items: unknown[], total = items.length): ApiHandlers[number] => [ATTEMPTS_API, () => ({ items, total })]

/** The Fixer's configuration as the agent-config route answers it (`fixerService.getConfig` reads `enabled`). */
const fixerConfig = (enabled: boolean): ApiHandlers[number] => [FIXER_CONFIG_API, () => ({
  agent_id: 'fixer', source: 'default', config_version: 0, valid: true, errors: [], updated_at: null, updated_by: null,
  config: {
    agent_id: 'fixer', enabled, mode: 'shadow',
    extensions: {
      investigator: null,
      fixer: {
        runner: { type: 'none', runner_image: null, command_template: null, workflow_ref: null },
        test_globs: ['tests/**'], schedule: 'off',
        budgets: { max_tests_per_run: 3, max_attempts_per_test: 2, validation_reruns: 5, max_concurrent_open_prs: 2 },
      },
    },
  },
})]

// ── Opening the page ───────────────────────────────────────────────────────

const heading = (p: Page) => p.getByRole('heading', { name: 'Agent Activity', level: 1 })
const ledgerRow = (p: Page, id: string) => p.getByTestId(`ledger-row-${id}`)
const ledgerDetail = (p: Page, id: string) => p.getByTestId(`ledger-detail-${id}`)
const ledgerRows = (p: Page) => p.locator('[data-testid^="ledger-row-"]')
const attemptsSection = (p: Page) => p.getByTestId('fix-attempts-section')
const attemptRow = (p: Page, id: string) => p.getByTestId(`attempt-row-${id}`)
const attemptDetail = (p: Page, id: string) => p.getByTestId(`attempt-detail-${id}`)
const agentFilter = (p: Page) => p.getByLabel('Filter by agent')
/** The ledger's own pager: the card that holds the ledger table (the fix attempts have a second one). */
const ledgerCard = (p: Page) => p.locator('.card', { has: ledgerRows(p) })
const pager = (card: Locator) => ({
  range: card.locator('span.tabular-nums').last(),
  previous: card.getByRole('button', { name: 'Previous', exact: true }),
  next: card.getByRole('button', { name: 'Next', exact: true }),
})

/** The ledger's handler comes first, so a test's own answer wins over the defaults. */
function open(page: Page, handlers: ApiHandlers, path = '/settings/agent-activity') {
  return openRollout(page, path, {
    handlers: [...handlers, ledger([]), attempts([]), fixerConfig(true), ...LAYOUT],
    ready: heading,
  })
}

/** The query of each request to `path`, oldest first. */
const queries = (api: MockedApi, path: string) =>
  requestsTo(api, path).map((line) => Object.fromEntries(new URLSearchParams(line.split('?')[1] ?? '')))

const lastQuery = (api: MockedApi, path: string) => queries(api, path).slice(-1)[0]

const cells = (row: Locator) => row.locator('td').evaluateAll((tds) => tds.map((td) => (td.textContent ?? '').trim()))

// ── Tests ──────────────────────────────────────────────────────────────────

test.describe('Agent activity: the ledger', () => {
  test('a line shows what the server sent, in the column it belongs to', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION, FIX, BARE])])

    await expect(ledgerRows(page)).toHaveCount(3)
    expect(await page.locator('table').first().locator('thead th').allTextContents())
      .toEqual(['Agent', 'Mode', 'Trigger', 'Status', 'Summary', 'Tokens', 'Cost', 'Duration', 'When'])
    expect(await cells(ledgerRow(page, 'entry-1'))).toEqual([
      'investigator', 'suggest', 'run_ingested', 'completed', 'Checkout timeouts traced to a slow payment stub',
      '12,345', '$0.42', '1m 23s', 'Sep 18, 11:30',
    ])
    expect(await cells(ledgerRow(page, 'entry-2'))).toEqual([
      'fixer', 'shadow', 'schedule', 'failed', 'One fix attempted, none validated', '900', '$0.05', '640ms', 'Sep 17, 23:05',
    ])
    // Newest first is the server's order; the page keeps it.
    expect(await ledgerRows(page).evaluateAll((rows) => rows.map((r) => r.getAttribute('data-testid'))))
      .toEqual(['ledger-row-entry-1', 'ledger-row-entry-2', 'ledger-row-entry-3'])

    // The first page of 50, every agent: no agent is named in the request.
    const [first] = queries(api, RUNS_API)
    expect(first.limit).toBe('50')
    expect(first.offset).toBe('0')
    expect(first.agent_id ?? '').toBe('')
    assertHermetic(api, errors)
  })

  test('opening a line shows its actions, prompt digest, run and source link; closing it takes them away', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION, FIX, BARE])])
    const row = ledgerRow(page, 'entry-1')
    await expect(row).toHaveAttribute('aria-expanded', 'false')
    await expect(ledgerDetail(page, 'entry-1')).toHaveCount(0)

    await row.click()

    const detail = ledgerDetail(page, 'entry-1')
    await expect(row).toHaveAttribute('aria-expanded', 'true')
    await expect(detail.getByRole('listitem')).toHaveText(['Link defect QA-812 to the checkout suite', 'Quarantine test_pay_with_card'])
    // Proposed two, took none: the second list says so in words.
    await expect(detail.getByText('Actions taken')).toBeVisible()
    await expect(detail.getByText('none', { exact: true })).toHaveCount(1)
    await expect(detail.getByText('sha256:9f2c41d07a', { exact: true })).toBeVisible()
    await expect(detail.getByText(RUN_ID.slice(0, 8), { exact: true })).toBeVisible()
    await expect(detail.getByText(RUN_ID, { exact: true })).toHaveCount(0)
    await expect(detail.getByRole('link', { name: 'Open details →' })).toHaveAttribute('href', `/deep-investigate?run=${RUN_ID}`)
    // Only the line that was clicked opened.
    await expect(ledgerDetail(page, 'entry-2')).toHaveCount(0)

    await row.click()
    await expect(ledgerDetail(page, 'entry-1')).toHaveCount(0)
    await expect(row).toHaveAttribute('aria-expanded', 'false')
    assertHermetic(api, errors)
  })

  test('a line with no digest, run or source page offers none of them', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION, FIX, BARE])])

    await ledgerRow(page, 'entry-3').click()

    const detail = ledgerDetail(page, 'entry-3')
    await expect(detail.getByText('Actions proposed')).toBeVisible()
    await expect(detail.getByText('none', { exact: true })).toHaveCount(2)
    await expect(detail.getByText('prompt digest')).toHaveCount(0)
    await expect(detail.getByText(/^run /)).toHaveCount(0)
    await expect(detail.getByRole('link')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('the filter lists the governed agents and any other agent seen in the ledger', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION, FIX, BARE])])
    await expect(ledgerRows(page)).toHaveCount(3)

    expect(await agentFilter(page).locator('option').evaluateAll((options) => options.map((o) => (o as HTMLOptionElement).value)))
      .toEqual(['', 'investigator', 'fixer', 'triager'])
    await expect(agentFilter(page)).toHaveValue('')
    assertHermetic(api, errors)
  })

  test('choosing an agent asks the server for that agent\'s lines only', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION, FIX, BARE])])
    await expect(ledgerRows(page)).toHaveCount(3)

    await agentFilter(page).selectOption('fixer')

    await expect(ledgerRows(page)).toHaveCount(1)
    await expect(ledgerRow(page, 'entry-2')).toBeVisible()
    expect(lastQuery(api, RUNS_API)).toMatchObject({ agent_id: 'fixer', limit: '50', offset: '0' })

    await agentFilter(page).selectOption('')
    await expect(ledgerRows(page)).toHaveCount(3)
    assertHermetic(api, errors)
  })

  test('an agent with no lines reads as an empty ledger, and the filter can still be changed back', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION])])
    await expect(ledgerRows(page)).toHaveCount(1)

    await agentFilter(page).selectOption('fixer')

    await expect(page.getByRole('heading', { name: 'No agent activity yet', exact: true })).toBeVisible()
    await expect(ledgerRows(page)).toHaveCount(0)
    await expect(agentFilter(page)).toHaveValue('fixer')

    await agentFilter(page).selectOption('investigator')
    await expect(ledgerRow(page, 'entry-1')).toBeVisible()
    assertHermetic(api, errors)
  })
})

test.describe('Agent activity: paging the ledger', () => {
  test('Next asks for the next 50 and Previous is off on the first page, Next on the last', async ({ page }) => {
    const { api, errors } = await open(page, [ledger(many(120))])
    const { range, previous, next } = pager(ledgerCard(page))

    await expect(ledgerRows(page)).toHaveCount(50)
    await expect(range).toHaveText('1–50 of 120')
    await expect(previous).toBeDisabled()
    await expect(next).toBeEnabled()

    await next.click()
    await expect(range).toHaveText('51–100 of 120')
    await expect(ledgerRow(page, 'entry-51')).toBeVisible()
    await expect(ledgerRow(page, 'entry-50')).toHaveCount(0)
    expect(lastQuery(api, RUNS_API)).toMatchObject({ limit: '50', offset: '50' })
    await expect(previous).toBeEnabled()

    await next.click()
    await expect(range).toHaveText('101–120 of 120')
    await expect(ledgerRows(page)).toHaveCount(20)
    expect(lastQuery(api, RUNS_API)).toMatchObject({ offset: '100' })
    await expect(next).toBeDisabled()

    await previous.click()
    await expect(range).toHaveText('51–100 of 120')
    await expect(ledgerRow(page, 'entry-51')).toBeVisible()
    assertHermetic(api, errors)
  })

  test('exactly one page of lines has no next page', async ({ page }) => {
    const { api, errors } = await open(page, [ledger(many(50))])
    const { range, previous, next } = pager(ledgerCard(page))

    await expect(range).toHaveText('1–50 of 50')
    await expect(next).toBeDisabled()
    await expect(previous).toBeDisabled()
    assertHermetic(api, errors)
  })

  test('changing the agent on a later page starts again at the first page', async ({ page }) => {
    // 60 investigator lines then 60 fixer lines: page 2 of "all" is not page 2 of "fixer".
    const lines = many(120, (n) => (n > 60 ? { agent_id: 'fixer' } : {}))
    const { api, errors } = await open(page, [ledger(lines)])
    const { range, next } = pager(ledgerCard(page))
    await next.click()
    await expect(range).toHaveText('51–100 of 120')

    await agentFilter(page).selectOption('fixer')

    await expect(range).toHaveText('1–50 of 60')
    await expect(ledgerRow(page, 'entry-61')).toBeVisible()
    expect(lastQuery(api, RUNS_API)).toMatchObject({ agent_id: 'fixer', offset: '0' })
    assertHermetic(api, errors)
  })
})

test.describe('Agent activity: without a ledger', () => {
  test('a project with no runs says what will appear here', async ({ page }) => {
    const { api, errors } = await open(page, [])

    await expect(page.getByRole('heading', { name: 'No agent activity yet', exact: true })).toBeVisible()
    await expect(page.locator('table')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('"All projects" has no ledger: the page says so and asks for neither list', async ({ page }) => {
    // "All Projects" is offered to a member of two or more projects; with one, the top bar selects it.
    const second = { ...PROJECTS[0], id: '00000000-0000-4000-8000-0000000000b2', name: 'Payments', slug: 'payments' }
    const { api, errors } = await openProductionPage(page, '/settings/agent-activity', {
      theme: 'signal', now: NOW, me: USER, user: USER, projectId: 'all',
      handlers: [['/api/v1/projects', () => [...PROJECTS, second]], ledger([INVESTIGATION]), attempts([OPENED]), fixerConfig(true), ...LAYOUT],
      ready: heading,
    })
    await expect(page.getByLabel('Select project')).toHaveValue('all')

    await expect(page.getByText('The activity ledger is per-project — select a specific project from the top bar.')).toBeVisible()
    await expect(ledgerRows(page)).toHaveCount(0)
    await expect(attemptsSection(page)).toHaveCount(0)
    await expect(page.getByRole('heading', { name: 'No agent activity yet', exact: true })).toHaveCount(0)
    expect(requestsTo(api, /\/agent-runs$/)).toEqual([])
    expect(requestsTo(api, /\/fixer\/attempts/)).toEqual([])
    assertHermetic(api, errors)
  })

  test('a ledger that cannot be read says so, and the fix attempts are still shown', async ({ page }) => {
    const { api, errors } = await open(page, [[RUNS_API, () => respond(500, { detail: 'ledger unavailable' })], attempts([OPENED])])

    await expect(page.getByText('Could not load agent activity.', { exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'No agent activity yet', exact: true })).toHaveCount(0)
    await expect(attemptRow(page, 'attempt-1')).toBeVisible()
    assertHermetic(api, errors)
  })
})

test.describe('Agent activity: fix attempts', () => {
  test('an attempt shows its outcome, its attempt number, its reruns and its draft pull request', async ({ page }) => {
    const { api, errors } = await open(page, [attempts([OPENED, REJECTED, FLAKY_STILL])])

    expect(await cells(attemptRow(page, 'attempt-1'))).toEqual([
      'tests/checkout.spec.ts::case 1', 'pr opened', '2', '5/5 reruns', 'draft PR', 'Sep 18, 10:15',
    ])
    expect(await cells(attemptRow(page, 'attempt-2'))).toEqual([
      'tests/login.spec.ts::locks after five tries', 'rejected globs', '1', '—', '—', 'Sep 18, 10:00',
    ])
    expect((await cells(attemptRow(page, 'attempt-3')))[3]).toBe('3/5 reruns')

    const link = attemptRow(page, 'attempt-1').getByRole('link', { name: 'draft PR' })
    await expect(link).toHaveAttribute('href', PR_URL)
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', /noopener/)
    // The outcome that is not self-explanatory says why on hover.
    await expect(attemptRow(page, 'attempt-2').getByTestId('attempt-status-rejected_globs'))
      .toHaveAttribute('title', /outside the allowed test globs/)

    expect(queries(api, ATTEMPTS_API)[0]).toMatchObject({ limit: '25', offset: '0' })
    // The link sits inside the row, and a click on the row opens it. A click on the link is not one: the row
    // stays closed. (The click is stopped from leaving for GitHub; the page's own handlers still see it.)
    await link.evaluate((a) => {
      a.addEventListener('click', (event) => event.preventDefault())
      ;(a as HTMLElement).click()
    })
    await expect(attemptRow(page, 'attempt-1')).toHaveAttribute('aria-expanded', 'false')
    await expect(attemptDetail(page, 'attempt-1')).toHaveCount(0)
    // Nothing was opened, so no single attempt was read.
    expect(requestsTo(api, /^\/api\/v1\/fixer\/attempts\//)).toEqual([])
    assertHermetic(api, errors)
  })

  test('opening an attempt reads it once and shows its reasoning, patch, log digest and ledger run', async ({ page }) => {
    const { api, errors } = await open(page, [
      attempts([OPENED, REJECTED]),
      [attemptApi('attempt-1'), () => OPENED_DETAIL],
    ])

    await attemptRow(page, 'attempt-1').click()

    const detail = attemptDetail(page, 'attempt-1')
    await expect(detail.getByTestId('fix-attempt-reason')).toContainText('The test raced the totals request; it now waits for the total.')
    await expect(detail.locator('pre code')).toHaveText(PATCH)
    await expect(detail.getByText('sha256:51ab77c0de', { exact: true })).toBeVisible()
    await expect(detail.getByText('a1b2c3d4', { exact: true })).toBeVisible()
    await expect(detail.getByRole('link', { name: 'Open draft PR' })).toHaveAttribute('href', PR_URL)
    expect(requestsTo(api, attemptApi('attempt-1'))).toHaveLength(1)

    await attemptRow(page, 'attempt-1').click()
    await expect(attemptDetail(page, 'attempt-1')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('an attempt that produced no patch says so', async ({ page }) => {
    const { api, errors } = await open(page, [
      attempts([REJECTED]),
      [attemptApi('attempt-2'), () => ({ ...REJECTED, reason: null, patch: null, runner_log_digest: null, ledger_run_id: null })],
    ])

    await attemptRow(page, 'attempt-2').click()

    const detail = attemptDetail(page, 'attempt-2')
    await expect(detail.getByText('No patch was produced for this attempt.', { exact: true })).toBeVisible()
    await expect(detail.getByTestId('fix-attempt-reason')).toHaveCount(0)
    await expect(detail.getByText('runner log')).toHaveCount(0)
    await expect(detail.getByText('ledger run')).toHaveCount(0)
    await expect(detail.getByRole('link')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('an attempt that cannot be read says so and leaves the list as it was', async ({ page }) => {
    const { api, errors } = await open(page, [
      attempts([OPENED, REJECTED]),
      [attemptApi('attempt-1'), () => respond(404, { detail: 'Fix attempt not found' })],
    ])

    await attemptRow(page, 'attempt-1').click()

    await expect(attemptDetail(page, 'attempt-1').getByText('Could not load this attempt.', { exact: true })).toBeVisible()
    await expect(attemptDetail(page, 'attempt-1').locator('pre')).toHaveCount(0)
    await expect(attemptRow(page, 'attempt-2')).toBeVisible()
    assertHermetic(api, errors)
  })

  test('attempts that cannot be listed say so, and the ledger is still shown', async ({ page }) => {
    const { api, errors } = await open(page, [ledger([INVESTIGATION]), [ATTEMPTS_API, () => respond(500, { detail: 'attempts unavailable' })]])

    await expect(attemptsSection(page).getByText('Could not load fix attempts.', { exact: true })).toBeVisible()
    await expect(attemptsSection(page).getByTestId('fix-attempts-empty')).toHaveCount(0)
    await expect(ledgerRow(page, 'entry-1')).toBeVisible()
    assertHermetic(api, errors)
  })

  test('the attempts page 25 at a time', async ({ page }) => {
    const all = Array.from({ length: 40 }, (_, i) => attempt(i + 1))
    const { api, errors } = await open(page, [[ATTEMPTS_API, ({ url }: ApiRequest) => {
      const offset = Number(url.searchParams.get('offset'))
      return { items: all.slice(offset, offset + Number(url.searchParams.get('limit'))), total: all.length }
    }]])
    const { range, previous, next } = pager(attemptsSection(page))

    await expect(range).toHaveText('1–25 of 40')
    await expect(previous).toBeDisabled()

    await next.click()
    await expect(range).toHaveText('26–40 of 40')
    await expect(attemptRow(page, 'attempt-26')).toBeVisible()
    await expect(attemptRow(page, 'attempt-25')).toHaveCount(0)
    await expect(next).toBeDisabled()
    expect(lastQuery(api, ATTEMPTS_API)).toMatchObject({ limit: '25', offset: '25' })
    assertHermetic(api, errors)
  })
})

test.describe('Agent activity: fix attempts in progress', () => {
  test('the list is read again while an attempt is in progress, and stops when it has finished', async ({ page }) => {
    let reads = 0
    const { api, errors } = await open(page, [[ATTEMPTS_API, () => {
      reads += 1
      // In progress for the first two reads, finished from the third.
      return { items: [attempt(1, reads < 3 ? { status: 'validating', completed_at: null } : { status: 'validated', validation: { reruns: 5, passed: 5 } })], total: 1 }
    }]])
    const row = attemptRow(page, 'attempt-1')
    await expect(row.getByTestId('attempt-status-validating')).toBeVisible()
    expect(reads).toBe(1)

    // Not before the interval: a refresh every second would also "update". The pause lets a request that
    // the clock set off reach the fixture before it is counted.
    await page.clock.fastForward(4_000)
    await page.waitForTimeout(400)
    expect(reads).toBe(1)

    await page.clock.fastForward(1_500)
    await expect.poll(() => reads).toBe(2)
    await expect(row.getByTestId('attempt-status-validating')).toBeVisible()

    await page.clock.fastForward(5_500)
    await expect(row.getByTestId('attempt-status-validated')).toBeVisible()
    await expect(row).toContainText('5/5 reruns')
    expect(reads).toBe(3)

    // Finished: three more intervals pass and nothing is asked.
    await page.clock.fastForward(16_000)
    await expect(row.getByTestId('attempt-status-validated')).toBeVisible()
    expect(reads).toBe(3)
    assertHermetic(api, errors)
  })

  test('a list with only finished attempts is read once', async ({ page }) => {
    let reads = 0
    const { api, errors } = await open(page, [[ATTEMPTS_API, () => { reads += 1; return { items: [OPENED, REJECTED, FLAKY_STILL], total: 3 } }]])
    await expect(attemptRow(page, 'attempt-1')).toBeVisible()

    await page.clock.fastForward(16_000)

    await expect(attemptRow(page, 'attempt-1')).toBeVisible()
    expect(reads).toBe(1)
    assertHermetic(api, errors)
  })
})

test.describe('Agent activity: no fix attempts', () => {
  test('with the Fixer off, the page says it is off and links to where it is turned on', async ({ page }) => {
    const { api, errors } = await open(page, [fixerConfig(false)])

    const empty = attemptsSection(page).getByTestId('fixer-disabled-empty')
    await expect(empty.getByRole('heading', { name: 'The Fixer is disabled', exact: true })).toBeVisible()
    await expect(attemptsSection(page).getByTestId('fix-attempts-empty')).toHaveCount(0)
    await expect(empty.getByRole('link', { name: 'Admin → AI → AI agents' })).toHaveAttribute('href', '/settings/ai-agents')
    assertHermetic(api, errors)
  })

  test('with the Fixer on, the page says it has not attempted a fix yet', async ({ page }) => {
    const { api, errors } = await open(page, [fixerConfig(true)])

    const empty = attemptsSection(page).getByTestId('fix-attempts-empty')
    await expect(empty.getByRole('heading', { name: 'No fix attempts yet', exact: true })).toBeVisible()
    await expect(attemptsSection(page).getByTestId('fixer-disabled-empty')).toHaveCount(0)
    await expect(empty.getByRole('link', { name: 'Admin → AI → AI agents' })).toHaveAttribute('href', '/settings/ai-agents')
    assertHermetic(api, errors)
  })
})

test.describe('Agent activity: the link to the fix attempts', () => {
  test('a Fixer line\'s "Open details" brings the fix attempts into view on the same page', async ({ page }) => {
    // The Fixer's line first, then enough lines to put the section below the fold.
    const lines = [FIX, ...many(30).slice(2)]
    const { api, errors } = await open(page, [ledger(lines), attempts([OPENED])])
    await expect(attemptsSection(page)).not.toBeInViewport()

    await ledgerRow(page, 'entry-2').click()
    const link = ledgerDetail(page, 'entry-2').getByRole('link', { name: 'Open details →' })
    await expect(link).toHaveAttribute('href', FIX_ATTEMPTS_LINK)
    await link.click()

    await expect(page).toHaveURL(/\/settings\/agent-activity#fix-attempts$/)
    await expect(attemptsSection(page).getByRole('heading', { name: 'Fix Attempts', exact: true })).toBeInViewport()
    // Same page, new position: the line that was opened is still open.
    await expect(ledgerDetail(page, 'entry-2')).toHaveCount(1)
    await expect(heading(page)).toHaveCount(1)
    assertHermetic(api, errors)
  })

  test('arriving on the link from outside shows the fix attempts, not the top of the ledger', async ({ page }) => {
    const { api, errors } = await open(page, [ledger(many(30)), attempts([OPENED])], FIX_ATTEMPTS_LINK)

    await expect(ledgerRows(page)).toHaveCount(30)
    await expect(attemptRow(page, 'attempt-1')).toBeVisible()
    await expect(attemptsSection(page).getByRole('heading', { name: 'Fix Attempts', exact: true })).toBeInViewport()
    assertHermetic(api, errors)
  })
})
