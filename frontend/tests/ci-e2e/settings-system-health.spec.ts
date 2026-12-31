/**
 * Settings › System › System health (`/settings/system-health`), hermetic, an ADMIN unless named:
 *
 *  - a working system at 1280 × 900 and 1440 × 900: the verdict, the build, the six dependencies with the
 *    required stores first, the firing alerts with a runbook link, the configured and the unset tools, the
 *    ingestion numbers and the temporary log level; ONE read each of the three admin reads; nothing sideways;
 *  - alerts that were not read say why, and the page never says "No alert";
 *  - the health check unreachable: "Unknown", and no dependency is shown as current;
 *  - one read failing says so in its own panel while the others load;
 *  - a QA lead who opens the URL reads who can open it, asks nothing, and has no `System health` item in the
 *    settings sub-nav (an admin has one, current on its page).
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock `NOW` = 2026-09-18 12:00 UTC, the browser in UTC).
 * `/health/details` and `/health/ingestion` are served at the platform root, so they are routed here.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectMainFits } from '../lib/inPageGeometry'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { LAYOUT } from '../visual/production/fixtures'
import { ROLE_USERS, type WorldRole } from '../visual/production/fixtures-retention'

test.use({ timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce', viewport: { width: 1280, height: 900 } })

const SIGNALS = '/api/v1/admin/system-health/signals'
const LOG_LEVELS = '/api/v1/admin/log-levels'

const h1 = (page: Page) => page.getByRole('heading', { level: 1, name: 'System health', exact: true })
const panel = (page: Page, name: string) => page.locator(`[data-system-health-panel="${name}"]`)

const HEALTH = {
  status: 'healthy',
  version: '0.2.0',
  build: { revision: 'abc1234', built_at: '2026-09-17T08:00:00Z' },
  env: 'production',
  uptime_seconds: 273_600,
  timestamp: '2026-09-18T12:00:00+00:00',
  checks: {
    postgres: { status: 'ok' }, mongo: { status: 'ok' }, redis: { status: 'ok' },
    minio: { status: 'degraded', detail: 'minio probe timed out after 2.5s' },
    ollama: { status: 'skipped', detail: 'AI_OFFLINE_MODE=false — using cloud LLM' },
    chromadb: { status: 'ok' },
  },
}

const INGESTION = {
  status: 'ok',
  redis_reachable: true,
  redis: { used_bytes: 435_159_040, max_bytes: 1_073_741_824, used_pct: 40.5 },
  queues: { ingestion: 12, ai_analysis: 3, notifications: null },
  live_sessions: { active: 4 },
  ai_pipeline: { pending_dispatches: 2 },
  dlq: { persist_live_session: 1, stream: 0 },
  recent: { ingest_count_this_minute: 1840, reject_count_this_minute: 0, active_projects_this_minute: 3 },
  timestamp: '2026-09-18T12:00:00+00:00',
}

const ALERTS_FIRING = {
  source: 'prometheus', total: 3, firing: 2, pending: 1, max_listed: 50,
  alerts: [
    { name: 'TestLookupApiDown', state: 'firing', severity: 'critical', active_at: '2026-09-18T11:42:00Z', summary: 'No API instance answered its scrape for 5 minutes', runbook_url: 'https://docs.example.test/runbooks#testlookupapidown' },
    { name: 'TestLookupQueueBacklog', state: 'firing', severity: 'warning', active_at: '2026-09-18T11:10:00Z', summary: 'The ingestion queue has held more than 1,000 tasks for 15 minutes', runbook_url: null },
    { name: 'TestLookupDiskFilling', state: 'pending', severity: 'warning', active_at: '2026-09-18T11:58:00Z', summary: null, runbook_url: null },
  ],
}

const notRead = (source: string) => ({ source, total: null, firing: null, pending: null, max_listed: 50, alerts: [] })

const TOOLS = [
  { id: 'dashboards', setting: 'OBSERVABILITY_DASHBOARDS_URL', url: 'https://grafana.example.test/d/testlookup' },
  { id: 'alerts', setting: 'OBSERVABILITY_ALERTS_URL', url: 'https://alertmanager.example.test/#/alerts' },
  { id: 'logs', setting: 'OBSERVABILITY_LOGS_URL', url: null },
  { id: 'traces', setting: 'OBSERVABILITY_TRACES_URL', url: 'https://jaeger.example.test/search' },
]

const LOGGING = {
  base_level: 'INFO', poll_seconds: 15, max_ttl_seconds: 3600, max_overrides: 10,
  overrides: [{ logger: 'app.services.ingestion_pipeline', level: 'DEBUG', expires_at: 1_789_733_525, expires_in_seconds: 725, set_by: 'admin' }],
}

interface World {
  role?: WorldRole
  alerts?: unknown
  signals?: 'fails'
  health?: unknown | 'unreachable'
}

async function open(page: Page, world: World = {}) {
  const role = world.role ?? 'ADMIN'
  const admin = role === 'ADMIN'
  const refusal = () => respond(403, { detail: 'Requires at least ADMIN role' })
  await page.route((url) => url.pathname === '/health/details', (route) =>
    world.health === 'unreachable'
      ? route.abort('connectionrefused')
      : route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(world.health ?? HEALTH) }),
  )
  await page.route((url) => url.pathname === '/health/ingestion', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(INGESTION) }),
  )
  const handlers: ApiHandlers = [
    [SIGNALS, () => {
      if (!admin) return refusal()
      if (world.signals === 'fails') return respond(503, { detail: 'Service unavailable' })
      return { tools: TOOLS, alerts: world.alerts ?? ALERTS_FIRING, checked_at: '2026-09-18T12:00:00+00:00' }
    }],
    [LOG_LEVELS, () => (admin ? LOGGING : refusal())],
    ...LAYOUT,
  ]
  const ready = admin ? (p: Page) => panel(p, 'status') : (p: Page) => p.getByText('Only administrators can open System health.')
  const opened = await openRollout(page, '/settings/system-health', { handlers, ready, user: ROLE_USERS[role] })
  await expect(h1(page)).toBeVisible()
  await networkQuiet(page, opened.api)
  return opened
}

for (const width of [1280, 1440]) {
  test(`a working system at ${width} × 900: verdict, dependencies, alerts, tools, ingestion and logging`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const { api, errors } = await open(page)

    const status = panel(page, 'status')
    await expect(status.locator('[data-tone]')).toHaveText('Degraded')
    await expect(status.locator('[data-system-health-verdict]')).toHaveText('Required services are working. Not answering: MinIO.')
    await expect(status.locator('[data-fact] dd')).toHaveText(['0.2.0', 'abc1234', 'Sep 17, 08:00', 'production', '3d 4h', 'Sep 18, 12:00'])

    await expect(panel(page, 'dependencies').locator('[data-dependency]')).toHaveText([
      'PostgreSQLRequiredWorking', 'MongoDBRequiredWorking', 'RedisRequiredWorking',
      'MinIOOptionalNot answeringminio probe timed out after 2.5s',
      'OllamaOptionalNot checkedAI_OFFLINE_MODE=false — using cloud LLM',
      'ChromaDBOptionalWorking',
    ])

    const alerts = panel(page, 'alerts')
    await expect(alerts.locator('[data-system-health-alerts-line]')).toHaveText('2 alerts are firing, 1 pending.')
    await expect(alerts.locator('[data-alert]')).toHaveCount(3)
    const down = alerts.locator('[data-alert="TestLookupApiDown"]')
    await expect(down.locator('[data-tone]')).toHaveText('critical')
    await expect(down.getByRole('link', { name: 'Runbook' })).toHaveAttribute('href', 'https://docs.example.test/runbooks#testlookupapidown')
    await expect(down.getByRole('link', { name: 'Runbook' })).toHaveAttribute('rel', 'noopener noreferrer')
    await expect(alerts.locator('[data-alert="TestLookupDiskFilling"] [data-tone]')).toHaveText('Pending')

    const tools = panel(page, 'tools')
    await expect(tools.getByRole('link', { name: 'Dashboards' })).toHaveAttribute('href', 'https://grafana.example.test/d/testlookup')
    await expect(tools.getByRole('link', { name: 'Traces' })).toHaveAttribute('target', '_blank')
    await expect(tools.locator('[data-tool="logs"] a')).toHaveCount(0)
    await expect(tools.locator('[data-tool="logs"]')).toContainText('Not set. An operator sets OBSERVABILITY_LOGS_URL to show a link here.')

    const ingestion = panel(page, 'ingestion')
    await expect(ingestion.locator('[data-tone]')).toHaveText('Accepting')
    // One queue could not be read, so the total is unknown: never the sum of the others.
    await expect(ingestion.locator('[data-fact] dd')).toHaveText(['40.5%', '0', '4', 'Not read', '2', '1'])

    const logging = panel(page, 'logging')
    await expect(logging.locator('[data-fact] dd')).toHaveText(['INFO'])
    await expect(logging.locator('[data-log-override]')).toHaveText('app.services.ingestion_pipelineDEBUG12m left')

    expect(requestsTo(api, SIGNALS), 'one read of the signals').toHaveLength(1)
    expect(requestsTo(api, LOG_LEVELS), 'one read of the log levels').toHaveLength(1)
    await expectMainFits(page, `System health at ${width}`)
    assertHermetic(api, errors)
  })
}

for (const [source, line] of [
  ['offline_mode', 'Alerts are not read while offline mode is on (AI_OFFLINE_MODE).'],
  ['unavailable', 'Prometheus did not answer, so it is not known whether an alert is firing.'],
] as const) {
  test(`alerts not read (${source}): the reason, and never "No alert"`, async ({ page }) => {
    const { api, errors } = await open(page, { alerts: notRead(source) })
    const alerts = panel(page, 'alerts')
    await expect(alerts.locator('[data-system-health-alerts-line]')).toHaveText(line)
    await expect(alerts.locator('[data-alert]')).toHaveCount(0)
    await expect(alerts).not.toContainText('No alert')
    assertHermetic(api, errors)
  })
}

test('Prometheus answered with none: "No alert is firing or pending."', async ({ page }) => {
  const { api, errors } = await open(page, { alerts: { source: 'prometheus', total: 0, firing: 0, pending: 0, max_listed: 50, alerts: [] } })
  await expect(panel(page, 'alerts').locator('[data-system-health-alerts-line]')).toHaveText('No alert is firing or pending.')
  assertHermetic(api, errors)
})

test('the health check unreachable: Unknown, and no dependency shown as current', async ({ page }) => {
  const { api } = await open(page, { health: 'unreachable' })
  const status = panel(page, 'status')
  await expect(status.locator('[data-tone]')).toHaveText('Unknown')
  await expect(status.locator('[data-system-health-verdict]')).toHaveText('The health check did not answer, so nothing is known about the services below.')
  await expect(status.locator('[data-fact]')).toHaveCount(0)
  await expect(panel(page, 'dependencies')).toHaveCount(0)
  // The admin reads still answer: the panels that do not depend on the health check load.
  await expect(panel(page, 'alerts').locator('[data-alert]')).toHaveCount(3)
  expect(requestsTo(api, SIGNALS)).toHaveLength(1)
})

test('one read failing is said in its own panels while the others load', async ({ page }) => {
  const { api } = await open(page, { signals: 'fails' })
  for (const name of ['alerts', 'tools']) {
    await expect(panel(page, name)).toContainText('Could not load alerts and tool links.')
    await expect(panel(page, name).getByTestId(`system-health-${name}-unavailable`)).toContainText('HTTP 503')
    await expect(panel(page, name)).not.toContainText('No alert')
  }
  await expect(panel(page, 'ingestion').locator('[data-tone]')).toHaveText('Accepting')
  await expect(panel(page, 'logging').locator('[data-log-override]')).toHaveCount(1)
  await expect(panel(page, 'status').locator('[data-tone]')).toHaveText('Degraded')
  expect(requestsTo(api, SIGNALS).length).toBeGreaterThan(0)
})

test('a QA lead reads who can open it, asks nothing, and has no System health item', async ({ page }) => {
  const { api, errors } = await open(page, { role: 'QA_LEAD' })
  await expect(page.locator('[data-system-health]')).toHaveCount(0)
  await expect(page.locator('[data-settings-item="system-health"]')).toHaveCount(0)
  expect(requestsTo(api, /^\/api\/v1\/admin\//), 'no admin read for a QA lead').toEqual([])
  assertHermetic(api, errors)
})

test('an admin has the System health item in Settings › System, current on its page', async ({ page }) => {
  const { api, errors } = await open(page)
  const item = page.locator('[data-settings-group="system"] [data-settings-item="system-health"]')
  await expect(item).toHaveText('System health')
  await expect(item).toHaveAttribute('href', '/settings/system-health')
  await expect(item).toHaveAttribute('aria-current', 'page')
  assertHermetic(api, errors)
})
