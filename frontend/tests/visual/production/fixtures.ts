/**
 * Deterministic API payloads for the production-page visual baselines
 * (`tests/visual/prod-*.visual.spec.ts`). Not a spec file, so Playwright
 * does not discover it.
 *
 * Every date is derived from `NOW` (never `Date.now()`), and the browser's
 * clock is pinned to the same instant, so "today", "3d ago" and every
 * relative label are the same on every run and every machine. Every number
 * is a literal or a pure function of a day index: no randomness.
 *
 * The shapes are copied from the service types (`src/types/*`,
 * `src/services/*`) and the page tests, not imported: the page modules
 * value-import `@/...`, which Playwright's plain-Node transform cannot
 * resolve, and a fixture that silently tracks a type change would hide the
 * change the baseline exists to show.
 *
 * The data is chosen to make the visuals under migration VISIBLE: broken
 * executions (the Overview chart drops them today), a gap and mixed/failing
 * days in the Trends window, red and green builds with an empty velocity
 * cell on Runs, a P0 on Defects, usage against a budget on Deep
 * investigation, and a floored release-gate decision.
 */
import { respond, type ApiHandler, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { CLUSTER_EPICS_OFF } from '../../lib/w36-fixtures'

/** Friday 2026-09-18, 12:00 UTC. The browser clock is pinned here. */
export const NOW = new Date('2026-09-18T12:00:00Z')
const DAY_MS = 86_400_000

/** `YYYY-MM-DD` of the UTC day `n` days before `NOW`. */
export const daysAgo = (n: number): string => new Date(NOW.getTime() - n * DAY_MS).toISOString().slice(0, 10)
/** An ISO timestamp `n` days (and `hours` hours) before `NOW`. */
export const isoAgo = (n: number, hours = 0): string =>
  new Date(NOW.getTime() - n * DAY_MS - hours * 3_600_000).toISOString()

export const PROJECT_ID = '11111111-1111-4111-8111-111111111111'
export const RUN_ID = '33333333-3333-4333-8333-333333333333'

export const USER = {
  id: '00000000-0000-4000-8000-000000000001',
  email: 'lead@example.test',
  username: 'qa_lead',
  full_name: 'QA Lead',
  role: 'QA_LEAD',
  is_active: true,
  must_change_password: false,
  avatar_color: null,
}

export const PROJECTS = [
  {
    id: PROJECT_ID,
    name: 'Checkout',
    slug: 'checkout',
    description: '',
    is_active: true,
    created_at: '2026-01-05T09:00:00Z',
  },
]

const page = <T>(items: T[], size = 100) => ({
  items,
  total: items.length,
  page: 1,
  size,
  pages: items.length > 0 ? 1 : 0,
})

const intParam = (request: ApiRequest, name: string, fallback: number) => {
  const raw = request.url.searchParams.get(name)
  const n = raw == null ? NaN : Number(raw)
  return Number.isFinite(n) ? n : fallback
}

// ── Layout (sidebar, header, notifications) ────────────────────────────────

const AI_SETTINGS = {
  llm_provider: 'none',
  llm_model: '',
  llm_temperature: 0,
  llm_max_tokens: 0,
  ai_offline_mode: true,
  ai_offline_mode_source: 'override',
  ai_offline_mode_env_pinned: false,
  embedding_provider: 'none',
  embedding_model: '',
  ai_confidence_threshold: 0.7,
  ai_timeout_seconds: 30,
  deep_investigation_enabled: true,
  finetune_enabled: false,
  openai_key_set: false,
  google_key_set: false,
  anthropic_key_set: false,
  openrouter_key_set: false,
  analysis_mode: 'rules',
}

/**
 * W14 AGT-08: the project's default workflow per base (`GET /projects/<P>/workflows/defaults`), none set: both
 * bases run their built-in (`WorkflowDefaultsResponse`; `model_stages` as a project with default agent configs
 * reads them — the built-ins' Root Cause / Summary / Triage call a model, Defect Commander starts disabled).
 */
export function workflowDefaultsBody(projectId: string = PROJECT_ID) {
  const builtin = (base: 'offline' | 'deep') => ({
    base, source: 'builtin', workflow_id: base, workflow_version: null, resolved_ref: `${base}@1`,
    resolved_name: `${base[0].toUpperCase()}${base.slice(1)} workflow`, state: 'ok', reason: null,
    model_stages: ['root_cause_analysis', 'summary', 'triage'], updated_by: null, updated_at: null,
  })
  return { project_id: projectId, defaults: [builtin('offline'), builtin('deep')] }
}

/** What every page's chrome asks for, whatever the page. */
export const LAYOUT: ApiHandlers = [
  ['/api/v1/projects', () => PROJECTS],
  ['/api/v1/settings/ai', () => AI_SETTINGS],
  // The sidebar's Ask AI entry (every role reads the mode; the config is QA lead+).
  ['/api/v1/settings/ai/mode', () => ({ analysis_mode: AI_SETTINGS.analysis_mode })],
  ['/api/v1/releases', () => page([])],
  ['/api/v1/notifications/history/unread-count', () => ({ unread: 0 })],
  ['/api/v1/notifications/history', () => []],
  ['/api/v1/saved-views', () => []],
  // W14 AGT-08: `/agents/workflows` reads the project's defaults on load (the "Use for new runs" switch).
  [`/api/v1/projects/${PROJECT_ID}/workflows/defaults`, () => workflowDefaultsBody()],
]

// ── The shared day series (metrics/trends) ─────────────────────────────────

/**
 * Days (counted back from today = 0) with no runs at all: a 7-day gap
 * inside the Trends 14-day window, so the cadence strip, the daily
 * breakdown and the pass-rate line all show one.
 */
const GAP_DAYS = new Set([5, 6, 7, 8, 9, 10, 11])

export interface TrendPoint {
  date: string
  passed: number
  failed: number
  skipped: number
  broken: number
  total: number
  pass_rate: number
}

/**
 * One day of executions, a pure function of how many days ago it is. Most
 * days have some failures (the cadence strip's "mixed" cell), yesterday is
 * all green, every third day has broken tests (Overview's chart drops
 * them), and day 3 is a bad day (mostly failing).
 */
function trendDay(n: number): TrendPoint {
  const bad = n === 3
  const clean = n === 1
  const passed = bad ? 18 : 150 + ((n * 37) % 60)
  const failed = bad ? 64 : clean ? 0 : 4 + ((n * 11) % 17)
  const skipped = 3 + ((n * 5) % 9)
  const broken = n % 3 === 0 ? 6 + (n % 4) : 0
  const evaluated = passed + failed + broken
  return {
    date: daysAgo(n),
    passed,
    failed,
    skipped,
    broken,
    total: passed + failed + skipped + broken,
    pass_rate: Math.round((passed / evaluated) * 10_000) / 100,
  }
}

/** `GET /metrics/trends?days=N`: the days with runs, oldest first. */
export function trendPoints(days: number): TrendPoint[] {
  const points: TrendPoint[] = []
  for (let n = days - 1; n >= 0; n--) if (!GAP_DAYS.has(n)) points.push(trendDay(n))
  return points
}

const trends = (request: ApiRequest) => {
  const days = intParam(request, 'days', 30)
  return { data: trendPoints(days), period_days: days }
}

const sumOf = (points: TrendPoint[], key: 'passed' | 'failed' | 'skipped' | 'broken' | 'total') =>
  points.reduce((s, p) => s + p[key], 0)

/** `GET /metrics/summary?days=N`, consistent with the day series. */
function summary(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const points = trendPoints(days)
  const passed = sumOf(points, 'passed')
  const evaluated = passed + sumOf(points, 'failed') + sumOf(points, 'broken')
  const passRate = Math.round((passed / evaluated) * 1000) / 10
  // `trend` is the RELATIVE change in percent, as the API sends it.
  const passTrend = -1.8
  return {
    release_readiness: 'AMBER',
    release_readiness_band: 'orange',
    release_readiness_downgrades: [],
    total_executions_7d: { value: sumOf(points, 'total'), trend: 4.2, trend_direction: 'up' },
    avg_pass_rate_7d: {
      value: passRate,
      trend: passTrend,
      trend_direction: 'down',
      // TRND-05: the same move in percentage points, which the API always
      // sends and the Trends pass-rate tile prints. The previous window's rate
      // is passRate / (1 + trend / 100): on the 14-day Trends window 88.0 %
      // against 89.6 %, -1.6 pp.
      pass_rate_delta_pp: Math.round((passRate - passRate / (1 + passTrend / 100)) * 10) / 10,
      basis: 'executions',
      basis_label: 'per test execution',
    },
    active_defects: { value: 7, trend: 2, trend_direction: 'up' },
    flaky_test_count: { value: 5, trend: 0, trend_direction: 'flat' },
    new_failures_24h: { value: 9, trend: 3, trend_direction: 'up' },
    avg_duration_ms: { value: 512_400 },
  }
}

// ── Runs (/runs list) ──────────────────────────────────────────────────────

/**
 * Thirteen builds in the 30-day window (`n` = days ago), newest first, none
 * in the Trends gap. Red and green interleave, so the build strips show
 * both; the newest two are red (a red streak); yesterday's is a 73% build
 * and day 3's a 23% one, so the hub's pass-rate meters cover all three tone
 * bands. Thirteen, not fourteen, leaves one empty cell in the Runs
 * velocity strip.
 */
const RUN_SPECS: { n: number; hours: number; failed: number; broken: number; suite: string }[] = [
  { n: 0, hours: 2, failed: 12, broken: 3, suite: 'Auth' },
  { n: 1, hours: 3, failed: 70, broken: 0, suite: 'Checkout' },
  { n: 2, hours: 1, failed: 0, broken: 0, suite: 'Auth' },
  { n: 3, hours: 4, failed: 64, broken: 9, suite: 'Payments' },
  { n: 4, hours: 2, failed: 0, broken: 0, suite: 'Checkout' },
  { n: 12, hours: 5, failed: 3, broken: 0, suite: 'Auth' },
  { n: 13, hours: 3, failed: 0, broken: 0, suite: 'Payments' },
  { n: 14, hours: 2, failed: 0, broken: 0, suite: 'Checkout' },
  { n: 15, hours: 6, failed: 5, broken: 2, suite: 'Auth' },
  { n: 16, hours: 1, failed: 0, broken: 0, suite: 'Payments' },
  { n: 18, hours: 2, failed: 0, broken: 0, suite: 'Checkout' },
  { n: 20, hours: 3, failed: 9, broken: 0, suite: 'Auth' },
  { n: 22, hours: 4, failed: 0, broken: 0, suite: 'Payments' },
]

export function runs() {
  return RUN_SPECS.map((spec, i) => {
    const build = 240 - i
    // Day 3's build is the bad one (a pass rate in the twenties).
    const passed = spec.n === 3 ? 22 : 180 + ((i * 13) % 40)
    const skipped = 2 + (i % 4)
    const total = passed + spec.failed + skipped + spec.broken
    const evaluated = passed + spec.failed + spec.broken
    const start = isoAgo(spec.n, spec.hours)
    const duration = 420_000 + ((i * 53_000) % 300_000)
    return {
      id: i === 0 ? RUN_ID : `44444444-4444-4444-8444-${String(100000000000 + i)}`,
      project_id: PROJECT_ID,
      project_name: 'Checkout',
      build_number: build,
      jenkins_job: 'checkout-ci',
      branch: 'main',
      status: spec.failed + spec.broken > 0 ? 'FAILED' : 'PASSED',
      passed_tests: passed,
      failed_tests: spec.failed,
      skipped_tests: skipped,
      broken_tests: spec.broken,
      unknown_tests: 0,
      total_tests: total,
      pass_rate: Math.round((passed / evaluated) * 10_000) / 100,
      duration_ms: duration,
      // EXEC-02: the wall clock where the report carried timestamps (two runs in three); the
      // others are summed time only ("derived_sum"), shown as such by the Runs table and the run header.
      wall_clock_ms: i % 3 === 1 ? null : Math.round(duration / 1.9),
      timing_source: i % 3 === 1 ? 'derived_sum' : 'derived',
      exec_started_at: i % 3 === 1 ? null : start,
      exec_finished_at: i % 3 === 1 ? null : new Date(Date.parse(start) + Math.round(duration / 1.9)).toISOString(),
      start_time: start,
      end_time: new Date(Date.parse(start) + duration).toISOString(),
      created_at: start,
      release_name: undefined,
      trigger_source: 'ci',
      ingestion_source: 'sdk',
      primary_suite_name: spec.suite,
      suite_names: [spec.suite],
      run_seq: 60 - i,
    }
  })
}

/**
 * The AI verdict each build's Runs row shows (`RUNS_PAGE`'s `/runs/ai-verdicts`),
 * by `runs()` index: a No-Go awaiting review, a Conditional awaiting review, a
 * reviewed Go, the rest none. W07 FAIL-05: every `/runs` row carries it as
 * `ai_recommendation`, and `?recommendation=` filters on exactly it.
 */
export const RUN_RECOMMENDATIONS: readonly (string | null)[] = RUN_SPECS.map((_, i) =>
  i === 0 ? 'NO_GO' : i === 1 ? 'CONDITIONAL_GO' : i === 2 ? 'GO' : null,
)

type FixtureRun = ReturnType<typeof runs>[number]

/** Whole days between a run's start and `NOW` (a run of `isoAgo(n, h)`, h < 24, is `n`). */
const ageDays = (run: { created_at: string }) => Math.floor((NOW.getTime() - Date.parse(run.created_at)) / DAY_MS)

/**
 * `GET /runs?days=&status=&suite_name=&q=&branch=&recommendation=&page=&size=` over
 * `source` (newest first), as `list_project_runs` answers it: `days` (0 = all
 * time; OMITTED = the server's 30-day default, P11 / D-0001: this fixture used
 * to read an omitted `days` as all time, which hid a probe that forgot it),
 * `status`, `suite_name` (the run's suite; only with `bySuite`: the
 * shared list ignored it before W07 and the committed baselines were shot
 * that way), W07 FAIL-05's `q` (case-insensitive contains on build number,
 * branch and CI job; prefix on the commit hash), `branch` (repeatable, exact)
 * and `recommendation` (`GO` / `CONDITIONAL_GO` / `NO_GO`, or `none` = no
 * verdict), then the page. `total` counts every match (the shared filters).
 */
export function runListOf(
  source: () => FixtureRun[],
  recommendationOf: (run: FixtureRun) => string | null,
  { bySuite = false }: { bySuite?: boolean } = {},
) {
  return (request: ApiRequest) => {
    const params = request.url.searchParams
    const size = intParam(request, 'size', 100)
    const pageNo = Math.max(1, intParam(request, 'page', 1))
    const days = intParam(request, 'days', 30)
    const status = params.get('status')
    const q = (params.get('q') ?? '').trim().toLowerCase()
    const branches = params.getAll('branch')
    const recommendation = params.get('recommendation')
    const suite = bySuite ? (params.get('suite_name') ?? '').trim() : ''
    const all = source()
      .map((run) => ({ ...run, ai_recommendation: recommendationOf(run) }))
      .filter((run) => {
        if (days > 0 && ageDays(run) >= days) return false
        if (status && run.status !== status) return false
        if (suite && run.primary_suite_name !== suite && !run.suite_names.includes(suite)) return false
        if (q) {
          const contains = [String(run.build_number), run.branch, run.jenkins_job].some((v) => (v ?? '').toLowerCase().includes(q))
          const commit = (run as { commit_hash?: string | null }).commit_hash ?? ''
          if (!contains && !commit.toLowerCase().startsWith(q)) return false
        }
        if (branches.length > 0 && !branches.includes(run.branch)) return false
        if (recommendation === 'none' && run.ai_recommendation !== null) return false
        if (recommendation && recommendation !== 'none' && run.ai_recommendation !== recommendation) return false
        return true
      })
    // D-0022: `order=newest` is the run received last first; otherwise the source's own order (newest build
    // first: in `runs()` the build labels fall as time falls, so both orders agree there).
    if (params.get('order') === 'newest') {
      all.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || (a.id < b.id ? 1 : -1))
    }
    const items = all.slice((pageNo - 1) * size, pageNo * size)
    return { items, total: all.length, page: pageNo, size, pages: all.length > 0 ? Math.ceil(all.length / size) : 0 }
  }
}

/** `GET /runs`: the builds above, each with its fixture verdict. */
const runList = runListOf(runs, (run) => RUN_RECOMMENDATIONS[runs().findIndex((r) => r.id === run.id)] ?? null)

export const RUNS: ApiHandlers = [['/api/v1/runs', runList]]

// ── Overview (/overview) ───────────────────────────────────────────────────

const VALUE_MONTHS = ['2026-04-01', '2026-05-01', '2026-06-01', '2026-07-01', '2026-08-01', '2026-09-01']

export function valueMetrics() {
  const monthly = VALUE_MONTHS.map((month, i) => {
    const triage = 6 + i * 3.5
    const quarantine = 2 + ((i * 3) % 5)
    const dedup = 1.5 + i * 1.25
    return {
      month,
      auto_triaged: 20 + i * 9,
      clustered_failures: 14 + i * 4,
      duplicates_absorbed: 3 + i,
      quarantine_suppressed_failures: 5 + ((i * 3) % 7),
      runs_unblocked_proxy: 1 + (i % 3),
      hours_triage: triage,
      hours_quarantine: quarantine,
      hours_dedup: dedup,
      hours_total: triage + quarantine + dedup,
    }
  })
  return {
    period_days: 30,
    project_id: PROJECT_ID,
    triage_time_saved_minutes: 1_560,
    triage_time_saved_hours: 26,
    defects_auto_grouped: 18,
    tests_grouped: 64,
    duplicate_tickets_avoided: 9,
    defects_promoted: 4,
    flaky_tests_identified: 5,
    quarantine_recommended: 3,
    risky_releases_blocked: 2,
    releases_conditional: 3,
    release_overrides: 1,
    intelligence_reports_generated: 12,
    available: true,
    insufficient_data_reason: null,
    headline: { hours_saved_30d: 31.5, fte_equivalent_30d: 0.2 },
    monthly,
    assumptions: { triage_minutes_per_failure: 15, blocked_run_wait_minutes: 30, defect_filing_minutes: 10 },
    assumptions_source: 'default',
    methodology_version: 1,
  }
}

/**
 * W23a FAIL-11: the Overview card's on-load read (single project). The default answer is the quiet one — no row
 * and the four detectors measured, nothing firing — so the card renders its empty state BELOW every existing region
 * and no baseline moves. `fixtures-insights-cadence.ts` (`insightsCadenceWorld`) answers it with rows.
 */
export const INSIGHTS_PATH = /^\/api\/v1\/projects\/[^/]+\/insights$/
export const INSIGHT_DETECTOR_KINDS = ['perf_drift', 'flake_rising', 'coverage_drop', 'cost_budget'] as const

export function emptyInsights(range = '7d') {
  return {
    enabled: true,
    range,
    items: [],
    total: 0,
    dismissed_total: 0,
    detectors: INSIGHT_DETECTOR_KINDS.map((kind) => ({
      kind,
      measured: true,
      reason: null,
      evaluated_at: new Date(NOW.getTime() - 30 * 60_000).toISOString(),
      subjects_measured: 3,
      firing: 0,
    })),
    generated_at: NOW.toISOString(),
  }
}

export const OVERVIEW: ApiHandlers = [
  ...LAYOUT,
  ...RUNS,
  [INSIGHTS_PATH, () => emptyInsights()],
  ['/api/v1/metrics/summary', summary],
  ['/api/v1/metrics/trends', trends],
  [
    '/api/v1/analytics/failure-categories',
    () => ({
      items: [
        { category: 'ASSERTION', count: 21, kind: 'product' },
        { category: 'TIMEOUT', count: 9, kind: 'infrastructure' },
        { category: 'LOCATOR', count: 6, kind: 'test_code' },
      ],
      by_kind: [
        { kind: 'product', count: 21 },
        { kind: 'infrastructure', count: 9 },
        { kind: 'test_code', count: 6 },
        { kind: 'unknown', count: 0 },
      ],
      period_days: 30,
    }),
  ],
  ['/api/v1/value-metrics', valueMetrics],
  [
    /^\/api\/v1\/projects\/[^/]+\/activity$/,
    () => ({ items: [], next_cursor: null, ledger_started_at: null, window: { since: null, until: null } }),
  ],
]

// ── Suite detail (/coverage/suite?name=Auth) ───────────────────────────────

export const SUITE = 'Auth'

function suiteTrend(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const points = []
  // Zero-filled per day, oldest first (the service's contract).
  for (let n = days - 1; n >= 0; n--) {
    const ran = !GAP_DAYS.has(n) && n % 2 === 0
    const passed = ran ? 40 + ((n * 7) % 15) : 0
    const failed = ran ? (n * 3) % 7 : 0
    const skipped = ran ? 1 + (n % 3) : 0
    const broken = ran && n % 4 === 0 ? 2 : 0
    points.push({
      date: daysAgo(n),
      run_count: ran ? 1 + (n % 2) : 0,
      total_tests: passed + failed + skipped + broken,
      passed_count: passed,
      failed_count: failed,
      skipped_count: skipped,
      broken_count: broken,
    })
  }
  return { suite_name: SUITE, days, points }
}

function suiteDetail() {
  const recent = [0, 2, 4, 12, 14, 16, 18, 20].map((n, i) => {
    const failed = (n * 3) % 7
    const passed = 40 + ((n * 7) % 15)
    const skipped = 1 + (n % 3)
    return {
      test_run_id: `55555555-5555-4555-8555-${String(100000000000 + i)}`,
      build_number: String(240 - i * 2),
      run_date: isoAgo(n, 2),
      passed,
      failed,
      skipped,
      pass_rate: Math.round((passed / (passed + failed)) * 1000) / 10,
    }
  })
  const cases = ['login succeeds', 'login rejects bad password', 'token refresh', 'logout clears session'].map(
    (name, i) => ({
      test_fingerprint: `fp-auth-${i}`,
      test_name: name,
      class_name: 'AuthSpec',
      total_executions: 20,
      passed: 20 - i * 2,
      failed: i * 2,
      skipped: 0,
      pass_rate: ((20 - i * 2) / 20) * 100,
      avg_duration_ms: 1_200 + i * 300,
      last_status: i === 3 ? 'FAILED' : 'PASSED',
      last_error: i === 3 ? 'AssertionError: session cookie still present' : null,
      last_run_at: isoAgo(0, 2),
      is_flaky: i === 2,
    }),
  )
  return {
    summary: {
      unique_tests: cases.length,
      total_executions: 80,
      passed: 68,
      failed: 12,
      pass_rate: 85,
      avg_duration_ms: 1_650,
    },
    test_cases: cases,
    recent_runs: recent,
  }
}

// ── The suite page (/suites/:id) and the suites list (/suites), UX P4 ──────
//
// `/coverage/suite?name=Auth` now redirects to `/suites/<SUITE_ID>?tab=charts`
// (resolved by name through `/api/v1/suites`), so the suite detail fixture
// answers the suite page's own reads too: the suite, its catalog (canonical
// cases; four share a fingerprint with the analytics rows above, one has never
// run in the window), and the suites list's per-suite aggregates.

export const SUITE_ID = '66666666-6666-4666-8666-666666666666'
/** A second suite of the project: the default one, with no aggregates (its columns read "—"). */
export const SECOND_SUITE_ID = '77777777-7777-4777-8777-777777777777'

const SUITE_ROW = {
  id: SUITE_ID,
  project_id: PROJECT_ID,
  name: SUITE,
  description: 'Sign-in, sessions and tokens',
  is_default: false,
  tags: null,
  test_case_count: 5,
  created_at: '2026-02-01T00:00:00Z',
  updated_at: null,
}

const SECOND_SUITE_ROW = {
  ...SUITE_ROW,
  id: SECOND_SUITE_ID,
  name: 'All Tests',
  description: null,
  is_default: true,
  test_case_count: 0,
}

/** The newest run of the suite (`suiteDetail().recent_runs[0]`). */
const SUITE_LATEST_RUN_ID = '55555555-5555-4555-8555-100000000000'

function suiteCatalog() {
  const names = ['login succeeds', 'login rejects bad password', 'token refresh', 'logout clears session', 'password reset email']
  const items = names.map((name, i) => ({
    id: `88888888-8888-4888-8888-00000000000${i}`,
    project_id: PROJECT_ID,
    test_suite_id: SUITE_ID,
    test_suite_name: SUITE,
    // The last one never ran in the window: no analytics row shares its fingerprint.
    test_fingerprint: i < 4 ? `fp-auth-${i}` : 'fp-auth-catalog-only',
    test_name: name,
    class_name: 'AuthSpec',
    status: 'active',
    source: i < 4 ? 'execution' : 'managed',
    first_seen_run_id: i < 4 ? SUITE_LATEST_RUN_ID : null,
    last_seen_run_id: i < 4 ? SUITE_LATEST_RUN_ID : null,
    // W13 TCL-07: that run's created_at (`suiteDetail().recent_runs[0]`, 2 hours before NOW).
    last_seen_at: i < 4 ? isoAgo(0, 2) : null,
    last_seen_test_case_id: null,
    deleted_at_run_id: null,
    managed_test_case_id: null,
    review_tag: null,
    tags: null,
    run_count: i < 4 ? 20 : null,
    created_at: '2026-02-01T00:00:00Z',
    updated_at: null,
  }))
  return { items, total: items.length }
}

/** `GET /api/v1/test-management/suites`: one row per suite NAME (the default suite has none). */
function suiteAggregates() {
  return [
    {
      suite_name: SUITE,
      test_count: 4,
      passed_count: 3,
      failed_count: 1,
      last_run_at: isoAgo(0, 2),
      last_run_id: SUITE_LATEST_RUN_ID,
      pass_rate: 75,
      run_count: 12,
      total_executions: 80,
      total_passed: 68,
      total_failed: 10,
      total_skipped: 0,
      total_broken: 2,
      owner_user_id: USER.id,
      owner_email: USER.email,
      owner_full_name: USER.full_name,
      owner_is_fallback: false,
    },
  ]
}

export const SUITE_DETAIL: ApiHandlers = [
  ...LAYOUT,
  ['/api/v1/analytics/suite-detail', suiteDetail],
  [/^\/api\/v1\/test-management\/suites\/[^/]+\/trend$/, suiteTrend],
  ['/api/v1/test-management/suites', suiteAggregates],
  [/^\/api\/v1\/suites\/[^/]+\/test-cases$/, suiteCatalog],
  [/^\/api\/v1\/suites\/[^/]+$/, (request) => (request.path.endsWith(SECOND_SUITE_ID) ? SECOND_SUITE_ROW : SUITE_ROW)],
  [
    '/api/v1/suites',
    () =>
      page([
        SUITE_ROW,
        SECOND_SUITE_ROW,
      ]),
  ],
]

// ── Value metrics (/value-metrics) ─────────────────────────────────────────

/**
 * `GET /api/v1/value-metrics/by-team?project_id=&days=` (TRND-08, §1.3): one
 * row per owning team, Unassigned last, ordered by hours saved. The hours are
 * the headline's own legs: Σ teams' `hours_saved` (27.5) + the runs-unblocked
 * leg no team owns (4.0) = the window headline (31.5, `valueMetrics()`'s
 * `hours_saved_30d`). One team name is hostile: it renders as text.
 */
export function teamValueMetricsBody(days = 30) {
  const team = (name: string, tests: number, executions: number, evaluated: number, passed: number, flaky: number, defects: number, mttr: number | null, triage: number, dedup: number) => ({
    team: name,
    tests,
    executions,
    evaluated,
    passed,
    pass_rate: evaluated > 0 ? Math.round((passed / evaluated) * 1000) / 10 : null,
    flaky_tests: flaky,
    defects,
    mttr_hours: mttr,
    hours_saved: Math.round((triage + dedup) * 100) / 100,
    hours: { triage, dedup },
  })
  return {
    window_days: days,
    measured: true,
    reason: null,
    rules_configured: true,
    teams: [
      team('Payments', 33, 1_240, 1_190, 960, 3, 4, 18.5, 10, 2.5),
      team('Checkout', 57, 2_310, 2_250, 2_190, 1, 2, 6.25, 6.75, 1.5),
      team('Identity', 42, 1_520, 1_480, 1_410, 2, 1, null, 3.5, 0.5),
      team(HOSTILE_NAME, 4, 60, 60, 58, 0, 0, null, 0, 0),
      team('Unassigned', 37, 980, 940, 850, 1, 1, 30, 2.25, 0.5),
    ],
    not_attributable_hours: 4,
    headline_hours: 31.5,
    meta: {
      ...chartMeta(days),
      ignored_filters: [
        { dimension: 'release', reason: 'Value metrics are not release-scoped.' },
        { dimension: 'suite', reason: 'Value metrics are not suite-scoped.' },
      ],
    },
  }
}

export const VALUE_BY_TEAM_PATH = '/api/v1/value-metrics/by-team'

export const VALUE_METRICS: ApiHandlers = [
  ...LAYOUT,
  ['/api/v1/value-metrics', valueMetrics],
  [VALUE_BY_TEAM_PATH, (request) => teamValueMetricsBody(intParam(request, 'days', 30))],
]

// ── Runs (/runs) ───────────────────────────────────────────────────────────

/**
 * W07 FAIL-04: ONE `GET /runs/ai-verdicts?run_id=…` (≤ 25 ids) answers the
 * Runs table's AI-verdict column (`src/pages/runsList/aiVerdict.ts`
 * `aiVerdictFromBatch`): per run the stored snapshot's slim `verdict_inputs`
 * (contract §1.2) and its review state. By build, newest first: a No-Go
 * awaiting review, a Conditional awaiting review (the widest cell), a reviewed
 * Go (rows 0-2, `RUN_RECOMMENDATIONS`); row 3 analysed with no recommendation;
 * row 4 analysed but not summarised yet (no snapshot: "—", `not-summarised`);
 * the rest never analysed. An id that is not a fixture run is `unavailable`.
 */
export function verdictItem(i: number) {
  const runId = runs()[i].id
  const recommendation = RUN_RECOMMENDATIONS[i]
  if (recommendation) {
    return {
      run_id: runId,
      snapshot: true,
      stale: false,
      generated_at: isoAgo(RUN_SPECS[i].n, RUN_SPECS[i].hours - 1),
      analysed: true,
      verdict_inputs: {
        structured_summary: null,
        release_decision: { recommendation },
        intelligence_available: true,
        top_analyses: [],
      },
      review: { state: i === 2 ? 'accepted' : 'pending_review' },
    }
  }
  if (i === 3) {
    return {
      run_id: runId,
      snapshot: true,
      stale: false,
      generated_at: isoAgo(RUN_SPECS[i].n, RUN_SPECS[i].hours - 1),
      analysed: true,
      verdict_inputs: { structured_summary: null, release_decision: null, intelligence_available: true, top_analyses: [] },
      review: { state: 'pending_review' },
    }
  }
  return { run_id: runId, snapshot: false, stale: null, generated_at: null, analysed: i === 4, verdict_inputs: null, review: null }
}

function aiVerdicts(request: ApiRequest) {
  const ids = Array.from(new Set(request.url.searchParams.getAll('run_id')))
  if (ids.length < 1 || ids.length > 25) return respond(422, { detail: 'run_id: between 1 and 25 run ids.' })
  const all = runs()
  const items: ReturnType<typeof verdictItem>[] = []
  const unavailable: string[] = []
  for (const id of ids) {
    const i = all.findIndex((run) => run.id === id)
    if (i < 0) unavailable.push(id)
    else items.push(verdictItem(i))
  }
  return { items, unavailable, max_ids: 25 }
}

/** One failure signature of a run (`RunSignatureEntry`): the error's normalised signature, its raw first line. */
export interface SignatureSpec {
  signature: string
  label: string
  count: number
  tests: string[]
}

export const SIGNATURE = {
  assertion: {
    signature: 'assertionerror: expected # but was #',
    label: 'AssertionError: expected 3 but was 4',
  },
  npe: {
    signature: 'nullpointerexception at checkoutservice.total',
    label: 'NullPointerException at CheckoutService.total',
  },
  timeout: { signature: 'timeout after #s', label: 'Timeout after 30s' },
  refused: { signature: 'connection refused: db.internal:#', label: 'Connection refused: db.internal:5432' },
  noMessage: { signature: '__NO_MESSAGE__', label: '' },
} as const

/**
 * The failing rows of each failed build, grouped by signature (most first),
 * by `runs()` index. Four builds share the assertion (one test fails with it
 * in all of them), one build fails on a NullPointerException, one carries no
 * message: three groups over six failed builds (diversity 50).
 */
export const RUN_SIGNATURES: Readonly<Record<number, SignatureSpec[]>> = {
  0: [
    { ...SIGNATURE.assertion, count: 12, tests: ['login keeps session', 'login rejects bad password', 'token refresh'] },
    { ...SIGNATURE.timeout, count: 3, tests: ['sso callback'] },
  ],
  1: [{ ...SIGNATURE.npe, count: 70, tests: ['apply coupon', 'checkout total includes tax', 'guest checkout'] }],
  3: [
    { ...SIGNATURE.assertion, count: 50, tests: ['card declined shows reason', 'login keeps session', 'refund webhook retried'] },
    { ...SIGNATURE.refused, count: 23, tests: ['refund webhook retried'] },
  ],
  5: [{ ...SIGNATURE.assertion, count: 3, tests: ['login keeps session'] }],
  8: [{ ...SIGNATURE.noMessage, count: 7, tests: ['mfa prompt', 'password reset mail'] }],
  11: [{ ...SIGNATURE.assertion, count: 9, tests: ['login keeps session', 'token refresh'] }],
}

/** A `RunSignatureItem` from a run and its signature specs (the server's §1.4 shape). */
export function signatureItem(run: FixtureRun, specs: readonly SignatureSpec[] | undefined) {
  const failing = run.failed_tests + run.broken_tests
  const entries = (specs ?? []).slice(0, 3).map((s) => ({
    signature: s.signature,
    label: s.label,
    count: s.count,
    test_count: s.tests.length,
    tests: [...s.tests].sort().slice(0, 3),
  }))
  return {
    run_id: run.id,
    failing_tests: failing,
    read: Math.min(failing, 500),
    capped: failing > 500,
    dominant: entries[0]?.signature ?? null,
    signatures: entries,
  }
}

/** `GET /runs/failure-signatures?run_id=…` (≤ 50 ids) over `source`, signatures by run index. */
export function failureSignaturesOf(source: () => FixtureRun[], specsOf: (i: number) => readonly SignatureSpec[] | undefined) {
  return (request: ApiRequest) => {
    const ids = Array.from(new Set(request.url.searchParams.getAll('run_id')))
    if (ids.length < 1 || ids.length > 50) return respond(422, { detail: 'run_id: between 1 and 50 run ids.' })
    const all = source()
    const items: ReturnType<typeof signatureItem>[] = []
    const unavailable: string[] = []
    for (const id of ids) {
      const i = all.findIndex((run) => run.id === id)
      if (i < 0) unavailable.push(id)
      else items.push(signatureItem(all[i], specsOf(i)))
    }
    return { items, unavailable, max_ids: 50, rows_per_run_cap: 500 }
  }
}

/** W07 FAIL-05: `GET /runs/branches?project_id=&days=`: the project's branches in the window, newest first. */
export function runBranches(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const items = [
    { branch: 'main', runs: runs().filter((run) => days <= 0 || ageDays(run) < days).length, last_run_at: runs()[0].created_at },
    { branch: 'release/2.4', runs: 2, last_run_at: isoAgo(6, 4) },
  ]
  return { items, total: items.length, truncated: false, window_days: days > 0 ? days : null }
}

export const RUNS_PAGE: ApiHandlers = [
  ...LAYOUT,
  ...RUNS,
  ['/api/v1/runs/ai-verdicts', aiVerdicts],
  ['/api/v1/runs/failure-signatures', failureSignaturesOf(runs, (i) => RUN_SIGNATURES[i])],
  ['/api/v1/runs/branches', runBranches],
]

// ── Coverage and flaky tests (shared by Trends, Coverage, Failures) ────────

/**
 * W08 TRND-07: each suite row's newest run (`last_run_at` ISO UTC, as
 * `_row_dict` writes it, and `last_run_id`). Auth, Checkout and Payments are
 * the fixture builds of their suite (`RUN_SPECS`: 2 h, 1 d and 3 d ago);
 * Search and Notifications ran outside the run list (13 d and 2 d ago). The
 * project's median gap between active days is 1 day, so the chip is amber for
 * Payments, Search and Notifications.
 */
const COVERAGE_LAST_RUN: Record<string, { at: string; id: string }> = {
  Auth: { at: isoAgo(0, 2), id: RUN_ID },
  Checkout: { at: isoAgo(1, 3), id: '44444444-4444-4444-8444-100000000001' },
  Payments: { at: isoAgo(3, 4), id: '44444444-4444-4444-8444-100000000003' },
  Search: { at: isoAgo(13, 6), id: '44444444-4444-4444-8444-100000000090' },
  Notifications: { at: isoAgo(2, 5), id: '44444444-4444-4444-8444-100000000091' },
}

const COVERAGE_SUITES = [
  { suite_name: 'Auth', unique_tests: 42, passed: 610, failed: 38, skipped: 12 },
  { suite_name: 'Checkout', unique_tests: 57, passed: 820, failed: 21, skipped: 9 },
  { suite_name: 'Payments', unique_tests: 33, passed: 240, failed: 190, skipped: 14 },
  { suite_name: 'Search', unique_tests: 25, passed: 300, failed: 96, skipped: 4 },
  { suite_name: 'Notifications', unique_tests: 12, passed: 150, failed: 0, skipped: 2 },
].map((s) => ({
  ...s,
  pass_rate: Math.round((s.passed / (s.passed + s.failed)) * 10_000) / 100,
  last_run_at: COVERAGE_LAST_RUN[s.suite_name].at,
  last_run_id: COVERAGE_LAST_RUN[s.suite_name].id,
}))

function coverage(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const points = trendPoints(days)
  return {
    summary: {
      unique_tests: COVERAGE_SUITES.reduce((s, x) => s + x.unique_tests, 0),
      suite_count: COVERAGE_SUITES.length,
      total_executions: sumOf(points, 'total'),
      avg_pass_rate: 86.4,
      days_with_runs: points.length,
    },
    suites: COVERAGE_SUITES,
  }
}

const FLAKY_TESTS = {
  items: [
    {
      test_fingerprint: 'fp-flaky-1',
      test_name: 'token refresh',
      suite_name: 'Auth',
      class_name: 'AuthSpec',
      total_runs: 12,
      fail_count: 4,
      failure_rate_pct: 33.3,
      source: 'auto',
      likely_cause: 'Timing-sensitive wait',
      likely_cause_code: 'timing',
    },
    {
      test_fingerprint: 'fp-flaky-2',
      test_name: 'apply coupon',
      suite_name: 'Checkout',
      class_name: 'CouponSpec',
      total_runs: 10,
      fail_count: 2,
      failure_rate_pct: 20,
      source: 'auto',
      likely_cause: null,
      likely_cause_code: null,
    },
  ],
}

// ── W08: the trend summary, timeline notes, coverage history, untagged tests ─

/** `trend_summary_service.UNTAGGED_SUITE_NAMES`, compared after strip().lower(). */
const UNTAGGED_SUITE_NAMES = ['', 'unknown suite', 'unknown', 'untagged']
/** `half_up`: JS `Math.round` for x >= 0 (Python's `round` is banker's). */
const halfUp = (x: number) => Math.floor(x + 0.5)
const roundTo = (x: number, dp: number) => Math.round(x * 10 ** dp) / 10 ** dp
const meanOf = (xs: number[]) => xs.reduce((s, x) => s + x, 0) / xs.length

/**
 * `GET /api/v1/analytics/trend-summary?days=N` (TRND-06, contract §1.3):
 * `summarize()` over the SAME two reads the page makes — `trendPoints(days)`
 * (`/metrics/trends`) and `COVERAGE_SUITES` (`/analytics/coverage`) — by the
 * contract's algorithm, which is the page's former `computeConfidenceModel` +
 * `pickVerdict`. So the Trends regions draw the numbers they drew before the
 * page stopped deriving them (a moved region is a finding).
 */
export function trendSummaryBody(days: number, suites: readonly { suite_name: string; passed: number; failed: number; skipped: number }[] = COVERAGE_SUITES) {
  const rows = trendPoints(days)
  const today = daysAgo(0)
  const byDate = new Map(rows.map((row) => [row.date.slice(0, 10), row]))
  const cells = Array.from({ length: days }, (_, i) => {
    const iso = daysAgo(days - 1 - i)
    const row = byDate.get(iso)
    return {
      iso,
      ex: row ? row.passed + row.failed + row.skipped + row.broken : 0,
      passed: row?.passed ?? 0,
      failed: row?.failed ?? 0,
      broken: row?.broken ?? 0,
    }
  })
  const active = cells.filter((c) => c.ex > 0)
  const daysWithRuns = active.length
  const passed = sumOf(rows, 'passed')
  const failed = sumOf(rows, 'failed')
  const skipped = sumOf(rows, 'skipped')
  const broken = sumOf(rows, 'broken')
  const total = passed + failed + skipped + broken
  const evaluated = passed + failed + broken
  const perDay = active.map((c) => (c.passed + c.failed + c.broken > 0 ? (c.passed / (c.passed + c.failed + c.broken)) * 100 : 0))
  let stability = 0
  let sd: number | null = null
  if (perDay.length === 1) stability = 45
  else if (perDay.length > 1) {
    const m = meanOf(perDay)
    sd = Math.sqrt(meanOf(perDay.map((x) => (x - m) ** 2)))
    stability = Math.max(0, Math.min(100, 100 - (sd / 30) * 100))
  }
  const untaggedSum = suites
    .filter((s) => UNTAGGED_SUITE_NAMES.includes(s.suite_name.trim().toLowerCase()))
    .reduce((acc, s) => acc + s.passed + s.failed + s.skipped, 0)
  const allSum = suites.reduce((acc, s) => acc + s.passed + s.failed + s.skipped, 0)
  const untaggedShare = allSum > 0 ? untaggedSum / allSum : 0
  const dimensions = [
    { id: 'data_coverage', label: 'Data coverage', score: days > 0 ? Math.min(100, (daysWithRuns / days) * 100) : 0, weight: 0.4 },
    { id: 'sample_size', label: 'Sample size', score: Math.min(100, (total / 100) * 100), weight: 0.25 },
    { id: 'variance_stability', label: 'Variance stability', score: stability, weight: 0.2 },
    { id: 'tag_quality', label: 'Tag quality', score: Math.max(0, 100 - untaggedShare * 100), weight: 0.15 },
  ]
  const score = halfUp(dimensions.reduce((s, d) => s + d.score * d.weight, 0))
  const isos = active.map((c) => c.iso).sort()
  let gap: { silent_days: number; start: string; end: string; ongoing: boolean; expected_runs_missed: number } | null = null
  if (daysWithRuns > 0 && daysWithRuns < days) {
    let best = { len: 0, start: -1, end: -1 }
    let runStart = -1
    for (let i = 0; i <= cells.length; i++) {
      const empty = i < cells.length && cells[i].ex === 0
      if (empty && runStart === -1) runStart = i
      if (!empty && runStart !== -1) {
        if (i - runStart > best.len) best = { len: i - runStart, start: runStart, end: i - 1 }
        runStart = -1
      }
    }
    gap = {
      silent_days: best.len,
      start: cells[best.start].iso,
      end: cells[best.end].iso,
      ongoing: cells[best.end].iso === today,
      expected_runs_missed: best.len,
    }
  }
  let verdict: string
  if (total === 0) verdict = 'PENDING'
  else if (score < 33 || daysWithRuns < 3) verdict = 'INSUFFICIENT'
  else {
    const half = Math.max(1, Math.floor(perDay.length / 2))
    const recent = meanOf(perDay.slice(-half))
    const prior = meanOf(perDay.slice(0, half))
    verdict = recent < prior - 10 ? 'DECLINING' : score >= 66 ? 'HEALTHY' : 'MIXED'
  }
  return {
    window_days: days,
    today,
    measured: total > 0,
    reason: total > 0 ? null : 'No executions in this window.',
    days_with_runs: daysWithRuns,
    empty_days: days - daysWithRuns,
    active_day_share: days > 0 ? roundTo(daysWithRuns / days, 4) : 0,
    executions: { total, passed, failed, broken, skipped, evaluated },
    pass_rate: evaluated > 0 ? roundTo((passed / evaluated) * 100, 1) : null,
    variance: { stddev_pp: sd === null ? null : roundTo(sd, 2), stability: roundTo(stability, 2) },
    gap,
    last_run_day: isos.length > 0 ? isos[isos.length - 1] : null,
    previous_run_day: isos.length > 1 ? isos[isos.length - 2] : null,
    untagged_share: roundTo(untaggedShare, 4),
    confidence: {
      score,
      dimensions: dimensions.map((d) => ({ ...d, score: roundTo(d.score, 2) })),
      verdict,
      band: score >= 66 ? 'High' : score >= 33 ? 'Moderate' : 'Low',
    },
    meta: chartMeta(days, { definitions: { grain: 'run_aggregate' } }),
  }
}

export const TREND_SUMMARY_PATH = '/api/v1/analytics/trend-summary'
const trendSummary = (request: ApiRequest) => trendSummaryBody(intParam(request, 'days', 14))

/** `GET /api/v1/projects/{p}/timeline-notes` (TRND-04): the path of every project's notes. */
export const TIMELINE_NOTES_PATH = /^\/api\/v1\/projects\/[^/]+\/timeline-notes$/

/** The window a notes list was asked for (`start` / `end` echo `from` / `to`). */
export function timelineNotesList(request: ApiRequest, items: readonly unknown[] = []) {
  const q = request.url.searchParams
  return { items: [...items], total: items.length, truncated: false, start: q.get('from') ?? daysAgo(13), end: q.get('to') ?? daysAgo(0) }
}

/** Days (counted back from today) with no coverage snapshot: the beat missed them (gaps in the history line). */
const SNAPSHOT_GAPS = new Set([20, 21, 47])
/** The first snapshot, 89 days ago: a 90-day window starts on it. */
const FIRST_SNAPSHOT_DAYS_AGO = 89

/**
 * `GET /api/v1/analytics/coverage/history?days=N` (TRND-07, §1.3): one point
 * per stored snapshot day, ascending; a day the beat missed is ABSENT (a gap).
 * The catalogue grows from 150 to 169 tests; about 85 % of it is exercised in
 * the 30 days ending each day.
 */
export function coverageHistoryBody(days: number) {
  const points: { day: string; catalogue_tests: number; exercised_tests: number; exercised_pct: number | null; suites: number }[] = []
  for (let n = Math.min(days - 1, FIRST_SNAPSHOT_DAYS_AGO); n >= 1; n--) {
    if (SNAPSHOT_GAPS.has(n)) continue
    const catalogue = 150 + Math.floor((FIRST_SNAPSHOT_DAYS_AGO - n) / 5)
    const exercised = Math.round(catalogue * (0.8 + ((n * 7) % 11) / 100))
    points.push({ day: daysAgo(n), catalogue_tests: catalogue, exercised_tests: exercised, exercised_pct: roundTo((exercised / catalogue) * 100, 1), suites: 5 })
  }
  return {
    window_days: days,
    measured: true,
    reason: null,
    first_snapshot_day: daysAgo(FIRST_SNAPSHOT_DAYS_AGO),
    points,
    meta: chartMeta(days, {
      ignored_filters: [
        { dimension: 'release', reason: 'A coverage snapshot is project-wide.' },
        { dimension: 'suite', reason: 'A coverage snapshot is project-wide.' },
      ],
    }),
  }
}

export const COVERAGE_HISTORY_PATH = '/api/v1/analytics/coverage/history'
export const UNTAGGED_TESTS_PATH = '/api/v1/analytics/coverage/untagged-tests'

/** The catalogue suite most untagged tests sit in (`set-default`'s suite of new unlabelled fingerprints). */
const DEFAULT_SUITE = { id: '88888888-8888-4888-8888-000000000001', name: 'Default Suite (checkout)' }

/**
 * `GET /api/v1/analytics/coverage/untagged-tests` (TRND-07, §1.3): the five
 * tests behind the Coverage page's untagged callout, most executions first;
 * the last has no catalogue row yet (`canonical_id: null`).
 */
export const UNTAGGED_TESTS = [
  ['cart total rounds half up', 'CartSpec', 14],
  ['coupon expires at midnight', 'CouponSpec', 11],
  ['guest checkout keeps basket', 'CheckoutSpec', 9],
  ['address form validates postcode', null, 6],
  ['express pay button shows', 'ExpressSpec', 3],
].map(([name, cls, executions], i) => ({
  canonical_id: i === 4 ? null : `cccc0000-0000-4000-8000-00000000000${i + 1}`,
  test_fingerprint: `fp-untagged-${i + 1}`,
  test_name: name as string,
  class_name: cls as string | null,
  catalogue_suite_id: i === 4 ? null : DEFAULT_SUITE.id,
  catalogue_suite: i === 4 ? null : DEFAULT_SUITE.name,
  executions: executions as number,
  last_executed_at: isoAgo(i, 3),
}))

export function untaggedTestsBody(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const pageNo = Math.max(1, intParam(request, 'page', 1))
  const size = intParam(request, 'size', 50)
  if (size < 1 || size > 200) return respond(422, refusal('size_range', 'size'))
  return {
    items: UNTAGGED_TESTS.slice((pageNo - 1) * size, pageNo * size),
    total: UNTAGGED_TESTS.length,
    page: pageNo,
    size,
    window_days: days,
    meta: chartMeta(days),
  }
}

/**
 * Every `/trends` and `/coverage` spec gets these (inside `TRENDS`,
 * `COVERAGE`, `TRENDS_ON`, `COVERAGE_ON`). W08 adds the two reads `/trends`
 * makes on load (the trend summary; the window's notes, EMPTY by default, so
 * no region moves) and the two Coverage reads that only a tab or a panel asks
 * (the history, the untagged tests). W23a TRND-03 adds the expected-runs status
 * that Trends (Volume tab) and Coverage read on load: `configured: false` by
 * default (no cadence), so the Trends callout and the Coverage score keep their
 * measured, unconfigured wording and no region moves.
 */
export const RUN_CADENCE_STATUS_PATH = /^\/api\/v1\/projects\/[^/]+\/run-cadences\/status$/

export function noCadenceStatus(days = 14) {
  return {
    configured: false,
    days,
    window_start: new Date(NOW.getTime() - days * DAY_MS).toISOString(),
    window_end: NOW.toISOString(),
    items: [],
    total: 0,
    expected: 0,
    met: 0,
    missed: 0,
    paused: 0,
  }
}

const ANALYTICS: ApiHandlers = [
  [RUN_CADENCE_STATUS_PATH, (request) => noCadenceStatus(intParam(request, 'days', 14))],
  ['/api/v1/analytics/coverage', coverage],
  ['/api/v1/analytics/flaky-tests', () => FLAKY_TESTS],
  ['/api/v1/metrics/trends', trends],
  ['/api/v1/metrics/summary', summary],
  [TREND_SUMMARY_PATH, trendSummary],
  [TIMELINE_NOTES_PATH, (request) => timelineNotesList(request)],
  [COVERAGE_HISTORY_PATH, (request) => coverageHistoryBody(intParam(request, 'days', 90))],
  [UNTAGGED_TESTS_PATH, untaggedTestsBody],
]

// ── Trends (/trends, which resets the window to 14 days) ───────────────────

export const TRENDS: ApiHandlers = [...LAYOUT, ...RUNS, ...ANALYTICS]

// ── Defects (/defects) ─────────────────────────────────────────────────────

/**
 * The page derives severity from category + AI confidence (a product bug at
 * >= 80% is a P0), so the queue has two open P0s (the older 4 days old: the
 * "Oldest open P0" bar sits past the 2-day warn threshold), P1s, an infra
 * P2, a flaky P3 and three closed rows for the MTTR.
 *
 * W06 (`docs/deferred-scope-2026-10-13/work/W06-contract.md` §1.2, §4.6): every
 * row carries its project and the server's `priority` (the same P0-P3 the
 * page's fallback rule derives, so a row reads the same either way); owners
 * of every kind (an assignee with a team, the defect's own team, a team from
 * the ownership rules, the component map and a test's owner label, and
 * nobody); the third closed row is `INVALID` (the Closed tab's "Invalid": no
 * writer produces the legacy word CLOSED); and one approved, unlinked row
 * whose Jira filing was not attempted because of offline mode.
 */
interface DefectSpec {
  test: string
  suite: string
  category: string
  confidence: number
  status: string
  priority: string
  ageDays: number
  resolvedAfterDays?: number
  jira?: string
  ownerTeam?: string
  ownerSource?: string
  assignee?: { id: string; name: string }
  approval?: string
  filing?: { status: string; reason: string }
}

/** Dana Whitfield, a member of the project (`RELEASE_PEOPLE.dana` in `fixtures-pages.ts`, which imports this file). */
const DEFECT_ASSIGNEE = { id: '00000000-0000-4000-8000-0000000000b2', name: 'Dana Whitfield' }

const DEFECT_SPECS: DefectSpec[] = [
  { test: 'checkout total includes tax', suite: 'Checkout', category: 'PRODUCT_BUG', confidence: 92, status: 'OPEN', priority: 'P0', ageDays: 4, jira: 'SHOP-812', ownerTeam: 'checkout-team', ownerSource: 'defect', assignee: DEFECT_ASSIGNEE },
  { test: 'card declined shows reason', suite: 'Payments', category: 'PRODUCT_BUG', confidence: 88, status: 'IN_PROGRESS', priority: 'P0', ageDays: 1, ownerTeam: 'payments-team', ownerSource: 'rule' },
  { test: 'login rejects bad password', suite: 'Auth', category: 'PRODUCT_BUG', confidence: 61, status: 'OPEN', priority: 'P1', ageDays: 2, jira: 'SHOP-799', ownerTeam: 'identity-team', ownerSource: 'component_map' },
  { test: 'search paginates', suite: 'Search', category: 'PRODUCT_BUG', confidence: 55, status: 'OPEN', priority: 'P1', ageDays: 6 },
  { test: 'refund webhook retried', suite: 'Payments', category: 'INFRASTRUCTURE', confidence: 70, status: 'OPEN', priority: 'P2', ageDays: 3, ownerTeam: 'payments-team', ownerSource: 'defect', approval: 'approved', filing: { status: 'not_filed', reason: 'offline_mode' } },
  { test: 'token refresh', suite: 'Auth', category: 'FLAKY', confidence: 64, status: 'OPEN', priority: 'P3', ageDays: 8, ownerTeam: 'auth-squad', ownerSource: 'test_label' },
  { test: 'apply coupon', suite: 'Checkout', category: 'PRODUCT_BUG', confidence: 84, status: 'RESOLVED', priority: 'P0', ageDays: 9, resolvedAfterDays: 2, jira: 'SHOP-760', ownerTeam: 'checkout-team', ownerSource: 'defect' },
  { test: 'address autocomplete', suite: 'Checkout', category: 'PRODUCT_BUG', confidence: 72, status: 'INVALID', priority: 'P1', ageDays: 12, resolvedAfterDays: 4, jira: 'SHOP-741' },
  { test: 'email receipt sent', suite: 'Notifications', category: 'INFRASTRUCTURE', confidence: 66, status: 'RESOLVED', priority: 'P2', ageDays: 6, resolvedAfterDays: 1 },
]

/** The id of the `i`-th defect row. */
export const defectId = (i: number) => `77777777-7777-4777-8777-${String(100000000000 + i)}`

/** The rows' ids by their test, for the specs (`?defect=`, the PATCH path). */
export const DEFECT_ID = {
  checkoutTotal: defectId(0),
  cardDeclined: defectId(1),
  loginRejects: defectId(2),
  searchPaginates: defectId(3),
  refundWebhook: defectId(4),
  tokenRefresh: defectId(5),
} as const

/** One `DefectItem` (`analytics_service.list_defects`, contract §1.2). */
export type DefectRowFixture = ReturnType<typeof defectRows>[number]

const SEVERITY_OF_PRIORITY: Record<string, string> = { P0: 'CRITICAL', P1: 'HIGH', P2: 'MEDIUM', P3: 'LOW' }

/** The nine rows, fresh per call (a spec that changes one never changes the next spec's). */
export function defectRows() {
  return DEFECT_SPECS.map((d, i) => ({
    id: defectId(i),
    project_id: PROJECT_ID,
    title: null as string | null,
    // The P-level is the stored severity's (issue 1098), so the row carries both, as the server sends them.
    severity: SEVERITY_OF_PRIORITY[d.priority] as string | null,
    component: null as string | null,
    priority: d.priority as string | null,
    jira_ticket_id: d.jira ?? null,
    jira_ticket_url: d.jira ? `https://jira.example.test/browse/${d.jira}` : null,
    jira_status: d.jira ? (d.status === 'OPEN' ? 'To Do' : 'Done') : null,
    external_status_at: null,
    external_status_conflict: false,
    failure_category: d.category,
    resolution_status: d.status,
    ai_confidence_score: d.confidence,
    created_at: isoAgo(d.ageDays, 3),
    resolved_at: d.resolvedAfterDays != null ? isoAgo(d.ageDays - d.resolvedAfterDays, 3) : null,
    test_name: d.test,
    suite_name: d.suite,
    release_name: null as string | null,
    owner_team: d.ownerTeam ?? null,
    owner_source: d.ownerSource ?? null,
    assignee_user_id: d.assignee?.id ?? null,
    assignee_name: d.assignee?.name ?? null,
    approval_status: d.approval ?? null,
    jira_filing_status: d.filing?.status ?? null,
    jira_filing_reason: d.filing?.reason ?? null,
  }))
}

/** The statuses still live (`defect_status.ACTIVE_STATUSES`): they block the gate and count as open. */
export const isActiveDefect = (row: { resolution_status: string }) =>
  row.resolution_status === 'OPEN' || row.resolution_status === 'IN_PROGRESS'

/** `GET /analytics/defects`: one page holds every row (the page asks `size=100`). */
export function defectList(items: DefectRowFixture[], meta?: Record<string, unknown>) {
  return { ...page(items, 100), total: items.length, ...(meta ? { meta } : {}) }
}

function defects() {
  return defectList(defectRows())
}

/**
 * `meta` of a defect answer (`build_meta`): the project, the releases in
 * scope (the "Affecting {release}" chip reads the first one's name) and the
 * window, when the answer has one.
 */
export function defectMeta(days: number | null, releases: { id: string; name: string; status: string }[] = []) {
  return {
    schema_version: 1,
    scope: {
      projects: [{ id: PROJECT_ID, name: 'Checkout' }],
      releases,
      suites: [],
      window: days ? { from: daysAgo(days - 1), to: daysAgo(0), days, timezone: 'UTC' } : null,
    },
    totals: { matched_runs: 0, total_runs: 0, matched_executions: 0, total_executions: 0 },
    pass_rate_basis: null,
    ignored_filters: [],
    truncated: false,
    truncated_total: null,
    measured: true,
    reason: null,
    includes_in_progress: 0,
    partial_day: days ? daysAgo(0) : null,
    generated_at: NOW.toISOString(),
    as_of: NOW.toISOString(),
  }
}

/**
 * The trend's defects opened and closed per UTC day, `n` days before today, on
 * a 14-day cycle that nets to zero (so a 90-day backlog never goes negative):
 * this week +6 / −4 (Net this week **+2**), the week before +4 / −6. `HI` is
 * the P0 / P1 share of each.
 */
const TREND_OPENED = [1, 2, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1, 0, 1]
const TREND_CLOSED = [0, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 1, 1]
const TREND_HI_OPENED = [1, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0]
const TREND_HI_CLOSED = [0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1]
const cycle = (values: readonly number[], n: number) => values[n % values.length]
/** How long each defect closed on day `n` took to resolve, days. */
const resolveDays = (n: number) => 1.5 + (n % 4) * 0.5

/** What the trend's totals count today: the active defects and their P0s / P1s. */
export interface DefectTrendTotalsSpec {
  open: number
  p0: number
  p1: number
  closedWithoutTime?: number
}

/** The base fixture's totals: its six active rows (two P0, two P1). */
export const DEFECT_TREND_TOTALS: DefectTrendTotalsSpec = { open: 6, p0: 2, p1: 2 }

/** The totals of a set of rows (the trend counts every defect in scope, here the rows themselves). */
export function trendTotalsOf(rows: readonly DefectRowFixture[]): DefectTrendTotalsSpec {
  const active = rows.filter(isActiveDefect)
  return {
    open: active.length,
    p0: active.filter((r) => r.priority === 'P0').length,
    p1: active.filter((r) => r.priority === 'P1').length,
  }
}

/** The 7-day-mean time to resolve over days `from` .. `to - 1` before today (`null`: nothing closed). */
function meanResolve(from: number, to: number): number | null {
  let count = 0
  let sum = 0
  for (let n = from; n < to; n++) {
    count += cycle(TREND_CLOSED, n)
    sum += cycle(TREND_CLOSED, n) * resolveDays(n)
  }
  return count === 0 ? null : Math.round((sum / count) * 100) / 100
}

/**
 * `GET /analytics/defects/trend?days=` (contract §2.4): exactly `days` UTC
 * days, oldest first, ending today; the backlog walked back from the totals so
 * the newest point's `open_backlog` IS `totals.open` (the endpoint's invariant).
 */
export function defectTrendBody(days: number, totals: DefectTrendTotalsSpec = DEFECT_TREND_TOTALS) {
  const backlog: { open: number; hi: number }[] = []
  let open = totals.open
  let hi = totals.p0 + totals.p1
  for (let n = 0; n < days; n++) {
    backlog.push({ open, hi })
    open += cycle(TREND_CLOSED, n) - cycle(TREND_OPENED, n)
    hi += cycle(TREND_HI_CLOSED, n) - cycle(TREND_HI_OPENED, n)
  }
  const points = Array.from({ length: days }, (_, i) => {
    const n = days - 1 - i
    return {
      date: daysAgo(n),
      opened: cycle(TREND_OPENED, n),
      closed: cycle(TREND_CLOSED, n),
      open_backlog: backlog[n].open,
      p0p1_open: backlog[n].hi,
      mttr_days: meanResolve(n, Math.min(n + 7, days)),
    }
  })
  const sum = (values: readonly number[], to: number) => Array.from({ length: to }, (_, n) => cycle(values, n)).reduce((a, b) => a + b, 0)
  const week = Math.min(7, days)
  const openedWeek = sum(TREND_OPENED, week)
  const closedWeek = sum(TREND_CLOSED, week)
  return {
    points,
    totals: {
      open: totals.open,
      p0_open: totals.p0,
      p1_open: totals.p1,
      mttr_days: meanResolve(0, days),
      resolved_in_window: sum(TREND_CLOSED, days),
      opened_in_window: sum(TREND_OPENED, days),
      closed_in_window: sum(TREND_CLOSED, days),
      opened_last_7d: openedWeek,
      closed_last_7d: closedWeek,
      net_last_7d: openedWeek - closedWeek,
      closed_without_time: totals.closedWithoutTime ?? 0,
    },
    window_days: days,
    meta: defectMeta(days),
  }
}

/**
 * `GET /analytics/defects/escape-rate?days=` (contract §2.7). Measured: 5 of
 * the 12 defects reported in the window that affect a live release were
 * filed after it shipped (41.7%). Below the floor: 3 attributed, so "Not
 * measured" with the server's reason (never 0%).
 */
export function defectEscapeBody(days: number, measured = true) {
  if (!measured) {
    return {
      rate: null,
      escaped: 1,
      attributed: 3,
      in_window: 9,
      measured: false,
      reason: `3 defect(s) reported in the last ${days} days affect a live release; 5 are needed.`,
      sample_floor: 5,
      window_days: days,
      outcomes: { incidents: 0, rollbacks: 0, releases: 1 },
      meta: { ...defectMeta(days), measured: false, reason: `3 defect(s) reported in the last ${days} days affect a live release; 5 are needed.` },
    }
  }
  return {
    rate: 41.7,
    escaped: 5,
    attributed: 12,
    in_window: 18,
    measured: true,
    reason: null,
    sample_floor: 5,
    window_days: days,
    outcomes: { incidents: 1, rollbacks: 1, releases: 2 },
    meta: defectMeta(days),
  }
}

/** The handlers of the two aggregates over the base rows: the window is the request's `days` (default 30). */
const DEFECT_AGGREGATES: ApiHandlers = [
  ['/api/v1/analytics/defects/trend', (request) => defectTrendBody(intParam(request, 'days', 30))],
  ['/api/v1/analytics/defects/escape-rate', (request) => defectEscapeBody(intParam(request, 'days', 30))],
]

const INTEGRATIONS = {
  jira_enabled: false,
  jira_domain: null,
  jira_email: null,
  jira_token_set: false,
  jira_default_project_key: '',
  splunk_enabled: false,
  splunk_base_url: null,
  splunk_token_set: false,
  ocp_enabled: false,
  ocp_api_url: null,
  ocp_token_set: false,
  ocp_default_namespace: '',
  slack_enabled: false,
  slack_webhook_url: null,
  slack_webhook_set: false,
  slack_default_channel: '',
  teams_enabled: false,
  teams_webhook_url: null,
  teams_webhook_set: false,
  github_repo: null,
  github_token_set: false,
}

/**
 * `/defects` with every request it makes on load answered (fail closed): the
 * list, the trend and the escape rate (W06 DEF-04 / DEF-03), the runs its suite
 * select reads its options from (DEF-05), and the integrations card.
 */
export const DEFECTS: ApiHandlers = [
  ...LAYOUT,
  ['/api/v1/analytics/defects', defects],
  ...DEFECT_AGGREGATES,
  ...RUNS,
  ['/api/v1/settings/integrations', () => INTEGRATIONS],
]

/** The integrations card's answer (Jira off), for the W06 defect fixtures (`fixtures-defects.ts`). */
export const DEFECT_INTEGRATIONS = INTEGRATIONS

// ── Deep investigation (/deep-investigate/<run>) ───────────────────────────

/** Month-to-date LLM spend against a hard-cap budget: the Spend MTD bars. */
const LLM_USAGE = {
  project_id: PROJECT_ID,
  period_start: '2026-09-01T00:00:00Z',
  period_end: '2026-10-01T00:00:00Z',
  total_cost_usd: 18.42,
  total_input_tokens: 1_204_000,
  total_output_tokens: 186_500,
  total_llm_calls: 412,
  cap_hits: 0,
  included_usd: 25,
  hard_cap_usd: 50,
  utilization_pct: 36.84,
  status: 'OK',
}

const LLM_QUOTA = {
  id: '88888888-8888-4888-8888-888888888888',
  project_id: PROJECT_ID,
  enabled: true,
  period_type: 'monthly',
  included_usd: 25,
  overage_rate_usd: 1,
  hard_cap_usd: 50,
  soft_warn_threshold_pct: 80,
  at_cap_action: 'SOFT_WARN',
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
  updated_by_user_id: null,
}

/** Shape from `agentGovernanceService.test.ts`: the investigator's config view. */
const INVESTIGATOR_CONFIG = {
  agent_id: 'investigator',
  source: 'default',
  config_version: 0,
  valid: true,
  errors: [],
  updated_at: null,
  updated_by: null,
  config: {
    agent_id: 'investigator',
    enabled: true,
    mode: 'shadow',
    extensions: {
      fixer: null,
      investigator: {
        budgets: { max_runs_per_day: 10, max_llm_calls_per_run: 30, max_tokens_per_run: 60_000, max_seconds_per_run: 300 },
        shadow_runs_completed: 7,
        promotion_note: null,
      },
    },
  },
}

const INTEGRATION_STATUS = ['jira', 'splunk', 'github'].map((provider, i) => ({
  provider,
  status: i === 1 ? 'down' : 'healthy',
  last_checked_at: isoAgo(0, 1),
  message: i === 1 ? 'connection refused' : null,
  response_ms: 120 + i * 40,
  consecutive_failures: i === 1 ? 3 : 0,
  last_success_at: isoAgo(i === 1 ? 2 : 0, 1),
}))

/**
 * Three clusters whose confidences land in three severity bands (0.91 P0,
 * 0.72 P1, 0.50 P2): the "Eligible failures" distribution bar has three
 * segments and the average (0.71) sits just over the 0.7 target.
 */
const CLUSTER_SPECS = [
  { label: 'Payment gateway timeout', size: 7, confidence: 0.91, service: 'payments' },
  { label: 'Tax rounding mismatch', size: 4, confidence: 0.72, service: 'checkout' },
  { label: 'Session cookie not cleared', size: 1, confidence: 0.5, service: 'auth' },
]

const clusters = () =>
  CLUSTER_SPECS.map((c, i) => ({
    cluster_id: `cluster-${i + 1}`,
    label: c.label,
    representative_error: `${c.label}: expected success, got error`,
    member_test_ids: Array.from({ length: c.size }, (_, j) => `tc-${i}-${j}`),
    size: c.size,
    cohesion_score: c.confidence,
  }))

const findings = () =>
  CLUSTER_SPECS.map((c, i) => ({
    cluster_id: `cluster-${i + 1}`,
    root_cause: `${c.label} in the ${c.service} service.`,
    failure_category: 'PRODUCT_BUG',
    confidence_score: c.confidence,
    causal_chain: null,
    evidence: null,
    affected_services: [c.service],
    contract_violations: null,
    recommended_actions: null,
    origin: 'pipeline',
    confidence_basis: 'heuristic_estimate',
  }))

const PIPELINE_STATUS = {
  pipeline_run_id: '99999999-9999-4999-8999-999999999999',
  workflow_type: 'deep',
  status: 'completed',
  started_at: isoAgo(0, 1.5),
  completed_at: isoAgo(0, 1.25),
  error: null,
  stage_summary: { completed: 5, failed: 0, skipped: 0, pending: 0 },
}

const DECISION_TRAIL = {
  run_id: RUN_ID,
  pipeline_run_id: PIPELINE_STATUS.pipeline_run_id,
  workflow_type: 'deep',
  pipeline_status: 'completed',
  started_at: PIPELINE_STATUS.started_at,
  completed_at: PIPELINE_STATUS.completed_at,
  total_cost_usd: 0.42,
  total_tokens: 18_400,
  stages: [],
  workflow_events: [],
  per_test: [],
  mode_distribution: {},
  fallback_count: 0,
}

/**
 * W14 AGT-07: the run's error-signature pre-scan (`GET /deep-investigate/<run>/pre-scan`): its 15 failing
 * results (12 failed + 3 broken) in THREE signature groups of 7, 5 and 3, each refined by one of the world's
 * three clusters (`refinement: "clusters"`). Shape of `DeepPreScanResponse` (`types/agentOps.ts`).
 */
const PRESCAN_GROUP_SPECS = [
  { signature: 'sig-gateway-timeout', members: 7, suites: ['Auth', 'Payments'] },
  { signature: 'sig-tax-rounding', members: 5, suites: ['Checkout'] },
  { signature: 'sig-session-cookie', members: 3, suites: ['Auth'] },
]

export function deepPreScanBody(runId: string = RUN_ID) {
  let next = 0
  const groups = PRESCAN_GROUP_SPECS.map((g, i) => ({
    signature_id: g.signature,
    representative_error: `${CLUSTER_SPECS[i].label}: expected success, got error`,
    members: g.members,
    member_result_ids: Array.from({ length: g.members }, () => `55555555-5555-4555-8555-${String(next++).padStart(12, '0')}`),
    members_truncated: false,
    suites: g.suites,
    cluster_id: `cluster-${i + 1}`,
    cluster_label: CLUSTER_SPECS[i].label,
  }))
  return {
    run_id: runId,
    measured: true,
    failing_results: next,
    groups_total: groups.length,
    groups,
    grouped_by: 'error_signature',
    refinement: 'clusters',
    refinement_note: "Grouped by error signature; the last deep analysis's clusters are shown beside each group.",
  }
}

/**
 * W14 AGT-07: the project's deep-investigated runs (`GET /deep-investigate/history`): FOUR of the recent
 * runs (the ones with failures: builds 240, 239, 237 and 235), newest first, one page. Shape of
 * `DeepHistoryResponse`. A page past the first answers no rows with the same `total`.
 */
export function deepHistoryBody(request?: ApiRequest) {
  const size = request ? intParam(request, 'size', 10) : 10
  const pageNo = request ? intParam(request, 'page', 1) : 1
  const investigated = [0, 1, 3, 5].map((index, k) => {
    const run = runs()[index]
    const started = Date.parse(run.end_time) + 60_000
    return {
      run_id: run.id,
      run_seq: run.run_seq,
      build_number: String(run.build_number),
      suite_name: run.primary_suite_name,
      run_created_at: run.created_at,
      failures: run.failed_tests + run.broken_tests,
      pipeline_run_id: index === 0 ? PIPELINE_STATUS.pipeline_run_id : `99999999-9999-4999-8999-${String(100000000000 + k)}`,
      status: k === 2 ? 'failed' : 'completed',
      public_status: k === 2 ? 'failed' : 'completed',
      started_at: new Date(started).toISOString(),
      completed_at: new Date(started + (210 + k * 30) * 1000).toISOString(),
      duration_seconds: 210 + k * 30,
      clusters: k === 2 ? null : CLUSTER_SPECS.length - (k % 2),
      findings: k === 2 ? 0 : 3 + k,
      avg_confidence: k === 2 ? null : [0.71, 0.84, null, 0.66][k],
      cost_usd: k === 3 ? null : 0,
    }
  })
  return {
    project_id: PROJECT_ID,
    total: investigated.length,
    page: pageNo,
    size,
    items: pageNo === 1 ? investigated.slice(0, size) : [],
  }
}

/**
 * W14 AGT-07: the measured estimate (`GET /deep-investigate/<run>/estimate`): 12 past deep runs of the
 * project, about 4 minutes at the median, on a LOCAL Ollama model (so `$0.00`, `local model — no charge`), the
 * server's own deep gate ALLOWING the run. `overrides` lets a world refuse the gate or unmeasure the estimate.
 * The query's `selected_failures` / `max_failures_analyzed` / `model_tier` are echoed in `configuration`.
 */
export function deepEstimateBody(request?: ApiRequest, overrides: Record<string, unknown> = {}) {
  const params = request?.url.searchParams
  const runId = request ? request.path.split('/')[4] : RUN_ID
  const failing = 15
  const cap = Number(params?.get('max_failures_analyzed') ?? 50)
  const selected = params?.get('selected_failures') ? Number(params.get('selected_failures')) : null
  const tier = params?.get('model_tier') ?? 'slm'
  return {
    run_id: runId,
    gate: { allowed: true, reason_code: null, message: null, analysis_mode: 'llm', deep_investigation_enabled: true },
    configuration: {
      selected_failures: selected,
      failures_analysed: Math.min(selected ?? failing, cap),
      max_failures_analyzed: cap,
      project_max_failures_analyzed: 50,
      model_tier: tier,
      project_model_tier: 'slm',
      allowed_tiers: ['deterministic', 'slm'],
      evidence_sources: params?.getAll('evidence_sources').length ? params.getAll('evidence_sources') : ['logs', 'history', 'code_changes'],
      project_evidence_sources: ['logs', 'history', 'code_changes'],
      tool_narrowing_allowed: true,
    },
    measured: true,
    reason: null,
    sample_pipelines: 12,
    minutes_p50: 4,
    tokens_p50: 18_400,
    cost: {
      priced: true, local_model: true, usd: 0, provider: 'ollama', model: 'llama3.1',
      note: 'local model — no charge', price_table_updated: '2026-08-09',
    },
    stages: [
      { stage_name: 'root_cause_analysis', samples: 12, duration_seconds_p50: 118, input_tokens_p50: 9_200, output_tokens_p50: 3_100, per_failure: true },
      { stage_name: 'triage', samples: 12, duration_seconds_p50: 46, input_tokens_p50: 3_000, output_tokens_p50: 900, per_failure: false },
      { stage_name: 'summary', samples: 12, duration_seconds_p50: 31, input_tokens_p50: 1_600, output_tokens_p50: 600, per_failure: false },
      { stage_name: 'failure_clustering', samples: 12, duration_seconds_p50: 22, input_tokens_p50: null, output_tokens_p50: null, per_failure: false },
    ],
    ...overrides,
  }
}

export const DEEP_INVESTIGATION: ApiHandlers = [
  ...LAYOUT,
  ...RUNS,
  [/^\/api\/v1\/runs\/[0-9a-f-]{36}$/, ({ path }) => runs().find((r) => r.id === path.split('/')[4]) ?? respond(404, { detail: 'Run not found' })],
  [/^\/api\/v1\/deep-investigate\/[^/]+\/clusters$/, clusters],
  [/^\/api\/v1\/deep-investigate\/[^/]+\/findings$/, findings],
  // W14 AGT-07: the three offline reads the page makes on load (pre-scan, history, estimate).
  [/^\/api\/v1\/deep-investigate\/[^/]+\/pre-scan$/, ({ path }) => deepPreScanBody(path.split('/')[4])],
  ['/api/v1/deep-investigate/history', (request) => deepHistoryBody(request)],
  [/^\/api\/v1\/deep-investigate\/[^/]+\/estimate$/, (request) => deepEstimateBody(request)],
  [/^\/api\/v1\/agents\/runs\/[^/]+\/pipeline-status$/, () => PIPELINE_STATUS],
  [/^\/api\/v1\/runs\/[^/]+\/decision-trail$/, () => DECISION_TRAIL],
  ['/api/v1/integration-health/status', () => INTEGRATION_STATUS],
  [/^\/api\/v1\/projects\/[^/]+\/llm-usage$/, () => LLM_USAGE],
  [/^\/api\/v1\/projects\/[^/]+\/llm-quota$/, () => LLM_QUOTA],
  [/^\/api\/v1\/projects\/[^/]+\/agent-configs\/investigator$/, () => INVESTIGATOR_CONFIG],
  [/^\/api\/v1\/projects\/[^/]+\/investigations$/, () => ({ items: [], total: 0 })],
]

// ── Run intelligence (/runs/<run>/intelligence) ────────────────────────────

/**
 * `MOCK_INTELLIGENCE` of `RunIntelligencePage.test.tsx`, re-dated to `NOW`
 * and moved to a CONDITIONAL_GO at risk 58: the composite-risk fill (G6)
 * stops between its 30 and 70 ticks.
 */
const RISK_DIMENSIONS = [
  { name: 'user_impact', label: 'User Impact', score: 64, weight: 0.3, contribution: 19.2 },
  { name: 'reproducibility', label: 'Reproducibility', score: 72, weight: 0.25, contribution: 18 },
  { name: 'blast_radius', label: 'Blast Radius', score: 40, weight: 0.25, contribution: 10 },
  { name: 'recency', label: 'Recency', score: 54, weight: 0.2, contribution: 10.8 },
]

function runIntelligence() {
  const run = runs()[0]
  return {
    intelligence_available: true,
    run: {
      id: RUN_ID,
      build_number: String(run.build_number),
      status: 'FAILED',
      total_tests: run.total_tests,
      passed_tests: run.passed_tests,
      failed_tests: run.failed_tests,
      skipped_tests: run.skipped_tests,
      pass_rate: run.pass_rate,
      branch: 'main',
      duration_ms: run.duration_ms,
      start_time: run.start_time,
      end_time: run.end_time,
      ocp_namespace: 'qa',
    },
    structured_summary: {
      executive_summary: '12 failures detected across 2 suites. Primary cause: payment gateway timeouts.',
      layer1_executive: '12 failures detected across 2 suites. Primary cause: payment gateway timeouts.',
      layer2_incident: {
        what_failed: 'Payments suite tests',
        likely_cause: 'Gateway timeout',
        scope: 'payment-service',
        criticality: 'HIGH',
      },
      layer3_evidence: {},
      layer4_action_plan: {
        immediate_mitigation: 'Raise the gateway client timeout',
        fix_recommendations: ['Add a retry budget to the gateway client'],
        owner_hints: { sre: 'Check gateway latency', developer: 'Review client timeout' },
      },
      generated_at: isoAgo(0, 1),
      schema_version: 2,
    },
    failure_clusters: [
      {
        id: 'cluster-row-1',
        cluster_id: 'cl-1',
        label: 'Gateway timeouts',
        size: 8,
        representative_error: 'TimeoutError: gateway did not answer within 5000 ms',
        member_test_ids: ['t1', 't2', 't3', 't4', 't5', 't6', 't7', 't8'],
        cohesion_score: 0.85,
        criticality_level: 'HIGH',
        // The verdict card's dimension grid reads the top cluster's scores.
        dimension_scores: RISK_DIMENSIONS,
      },
    ],
    category_breakdown: { INFRASTRUCTURE: 8, PRODUCT_BUG: 4 },
    affected_suites: [
      { suite: 'Payments', failed_count: 8 },
      { suite: 'Auth', failed_count: 4 },
    ],
    release_decision: {
      recommendation: 'CONDITIONAL_GO',
      risk_score: 58,
      reasoning: 'Infrastructure failures dominate; product risk is contained to one suite.',
      blocking_issues: [],
      conditions_for_go: ['Re-run the Payments suite after the gateway fix'],
    },
    top_analyses: [],
    avg_confidence: 84,
    pipeline_stages: [
      {
        stage_name: 'summary',
        status: 'completed',
        started_at: isoAgo(0, 1.2),
        completed_at: isoAgo(0, 1.1),
        skipped_reason: null,
        execution_path: 'executed',
        fallback_used: false,
      },
    ],
    role_actions: {},
    all_green: false,
    dimension_scores: RISK_DIMENSIONS,
    what_changed_since_last_good_run: null,
    defect_candidates: [],
    summary_modes: null,
    provenance: null,
  }
}

export const RUN_INTELLIGENCE: ApiHandlers = [
  ...LAYOUT,
  [/^\/api\/v1\/runs\/[^/]+\/intelligence$/, runIntelligence],
  [/^\/api\/v1\/runs\/[^/]+\/decision-reports$/, () => []],
  [
    /^\/api\/v1\/runs\/[^/]+\/step-flips$/,
    () => ({
      run_id: RUN_ID,
      project_id: PROJECT_ID,
      tests_analyzed: 0,
      tests_with_flips: 0,
      total_flips: 0,
      truncated: false,
      tests: [],
    }),
  ],
  // The page marks the "view intelligence" onboarding step done on load
  // (fire and forget, errors swallowed); answered so it is not an unmocked call.
  [
    /^\/api\/v1\/onboarding\/[^/]+\/complete$/,
    () => ({ project_id: PROJECT_ID, steps: [], completed_count: 0, total_count: 0, progress_pct: 0, is_complete: false }),
    'POST',
  ],
]

// ── Release gate (/release-gate/<run>) ─────────────────────────────────────

/**
 * `flooredDecision()` of `ReleaseGatePage.test.tsx`: a NO_GO whose
 * composite (60) was raised by the pass-rate floor, not by the dimensions.
 */
const FLOORED_DECISION = {
  run_id: RUN_ID,
  recommendation: 'NO_GO',
  risk_score: 60,
  composite_risk: 60,
  dimension_scores: [
    { name: 'reproducibility', label: 'Reproducibility', score: 55.6, weight: 0.15, contribution: 8.34 },
    { name: 'blast_radius', label: 'Blast Radius', score: 22.2, weight: 0.15, contribution: 3.33 },
    { name: 'diagnosis_confidence', label: 'Diagnosis Confidence', score: 100, weight: 0.05, contribution: 5.0 },
  ],
  blocking_issues: [],
  conditions_for_go: [],
  reasoning: 'Quick-look decision derived from this run aggregates',
  score_model_version: 1,
  input_snapshot: { verdict_driver: 'pass_rate_floor', no_go_floor_pct: 63.0 },
  cluster_insights: [],
  baseline_diff: null,
  open_defects_by_component: [],
  human_override: null,
  overridden_by: null,
  original_recommendation: null,
  original_risk_score: null,
  override_audit: [],
  pass_rate: 44.4,
  build_number: '240',
  policy_id: null,
  policy_version: null,
  policy_level: 'hardcoded',
  rule_evaluations: [],
}

export const RELEASE_GATE: ApiHandlers = [
  ...LAYOUT,
  ...RUNS,
  [/^\/api\/v1\/release-readiness\/[^/]+$/, () => FLOORED_DECISION],
  // `MOCK_SCORING_MODEL` of `RunIntelligencePage.test.tsx`.
  [
    '/api/v1/scoring-model',
    () => ({
      version: 1,
      go_threshold: 20,
      no_go_threshold: 50,
      dimensions: [
        { name: 'reproducibility', weight: 0.15, description: 'How consistently the issue can be reproduced.' },
        { name: 'blast_radius', weight: 0.15, description: 'How much of the product the failures touch.' },
        { name: 'diagnosis_confidence', weight: 0.05, description: 'How sure the analysis is of the cause.' },
      ],
    }),
  ],
]

/**
 * A text that would run script if any code path turned a name into markup.
 * It must reach the screen as these literal characters, and
 * `window.__xss` must stay undefined.
 */
export const HOSTILE_NAME = '<img src=x onerror="window.__xss=1">'

/**
 * The floored NO_GO with three linked failure clusters (Wave 2.6 C0): the
 * "Linked Failure Clusters" card is drawn only when the decision carries
 * `cluster_insights`, and `FLOORED_DECISION` has none, so today's baseline
 * never shows it. Sizes 7 / 4 / 1 (the share a cluster chart would draw),
 * one label hostile, one criticality missing ("unclassified").
 * A separate decision, not a change to `FLOORED_DECISION`, so the committed
 * `gate-risk-gauge` baseline keeps exactly its inputs (the workflow timeline
 * above the card reads the cluster count).
 */
const GATE_CLUSTER_SPECS: { label: string; size: number; criticality: 'CRITICAL' | 'HIGH' | null }[] = [
  { label: 'Payment gateway timeout', size: 7, criticality: 'CRITICAL' },
  { label: HOSTILE_NAME, size: 4, criticality: 'HIGH' },
  { label: 'Session cookie not cleared', size: 1, criticality: null },
]

export const GATE_CLUSTERS = GATE_CLUSTER_SPECS.map((c, i) => ({
  id: `gate-cluster-row-${i + 1}`,
  cluster_id: `gate-cluster-${i + 1}`,
  label: c.label,
  size: c.size,
  representative_error: `${c.label}: expected success, got error`,
  member_test_ids: Array.from({ length: c.size }, (_, j) => `tc-gate-${i}-${j}`),
  cohesion_score: 0.9 - i * 0.2,
  criticality_level: c.criticality,
  dimension_scores: [],
}))
// The clustered decision is `releaseGateOn({ clusters: GATE_CLUSTERS })` (Phase D
// S2 deleted its flag-off handler set, `RELEASE_GATE_CLUSTERED`).

// ── Summary report (/reports/summary) ──────────────────────────────────────

/**
 * Six suites for the Summary report (Wave 2.6 C0, `SUMMARY_REPORT`), in
 * `latest` mode (the page's default: each suite's newest run). One suite has
 * no passing test at all; two carry step data, so the "Step %" column is
 * drawn with a dash for the other four. `lastRun` is `[days ago, hours]`,
 * all distinct, so the default "Last run, newest first" order is fixed.
 */
const SUMMARY_SUITE_SPECS: {
  name: string
  passed: number
  failed: number
  skipped: number
  broken: number
  lastRun: [number, number]
  steps?: [number, number]
}[] = [
  { name: 'Auth', passed: 40, failed: 3, skipped: 1, broken: 0, lastRun: [0, 2], steps: [212, 220] },
  { name: 'Checkout', passed: 55, failed: 2, skipped: 0, broken: 1, lastRun: [1, 3], steps: [301, 330] },
  { name: 'Payments', passed: 20, failed: 11, skipped: 2, broken: 3, lastRun: [0, 5] },
  { name: 'Search', passed: 22, failed: 4, skipped: 1, broken: 0, lastRun: [2, 1] },
  { name: 'Notifications', passed: 12, failed: 0, skipped: 0, broken: 0, lastRun: [4, 2] },
  { name: 'Legacy import', passed: 0, failed: 6, skipped: 2, broken: 1, lastRun: [12, 5] },
]

/**
 * Twelve top failing tests, most failures first. Two share the name
 * "login times out" in two suites (they are two tests, not one), one name
 * is `HOSTILE_NAME`, one row has neither suite nor class, and the counts tie
 * at 5 and at 2.
 */
const SUMMARY_TOP_FAILING: [string, string | null, string | null, number][] = [
  ['card declined shows reason', 'Payments', 'CardSpec', 11],
  ['login times out', 'Auth', 'LoginSpec', 9],
  ['login times out', 'Checkout', 'GuestLoginSpec', 8],
  [HOSTILE_NAME, 'Search', 'SearchSpec', 6],
  ['refund webhook retried', 'Payments', 'RefundSpec', 5],
  ['legacy csv import keeps encoding', 'Legacy import', 'ImportSpec', 5],
  ['checkout total includes tax', 'Checkout', 'TotalSpec', 4],
  ['search paginates', 'Search', 'SearchSpec', 3],
  ['token refresh', 'Auth', 'AuthSpec', 2],
  ['apply coupon', 'Checkout', 'CouponSpec', 2],
  ['orphaned result without a suite', null, null, 1],
  ['legacy xml import keeps order', 'Legacy import', 'ImportSpec', 1],
]

const pct1 = (part: number, whole: number) => (whole > 0 ? Math.round((part / whole) * 1000) / 10 : 0)

/**
 * `GET /reports/summary?days=&mode=`. In `window` mode every count is the
 * latest-run count times the suite's runs in the window (a pure function of
 * the suite's index), so the two modes differ the way the service's do:
 * window totals are volume, latest totals one snapshot.
 */
export function summaryReport(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const mode = request.url.searchParams.get('mode') === 'window' ? 'window' : 'latest'
  const scale = (i: number) => (mode === 'window' ? 2 + (i % 3) : 1)
  const suites = SUMMARY_SUITE_SPECS.map((s, i) => {
    const k = scale(i)
    const passed = s.passed * k
    const failed = s.failed * k
    const skipped = s.skipped * k
    const broken = s.broken * k
    const total = passed + failed + skipped + broken
    return {
      suite_name: s.name,
      total,
      passed,
      failed,
      skipped,
      broken,
      pass_rate_pct: pct1(passed, total),
      weighted_pass_rate_pct: pct1(passed, passed + failed + broken),
      last_run_at: isoAgo(s.lastRun[0], s.lastRun[1]),
      step_success_rate: s.steps ? pct1(s.steps[0], s.steps[1]) : null,
      passed_steps: s.steps ? s.steps[0] : null,
      total_steps: s.steps ? s.steps[1] : null,
    }
  })
  const sum = (key: 'total' | 'passed' | 'failed' | 'skipped' | 'broken') => suites.reduce((n, s) => n + s[key], 0)
  const total = sum('total')
  const passed = sum('passed')
  const failed = sum('failed')
  const skipped = sum('skipped')
  const broken = sum('broken')
  const evaluated = passed + failed + broken
  const runCount = mode === 'window' ? 42 : 14
  return {
    project_id: PROJECT_ID,
    project_name: 'Checkout',
    mode,
    window_days: days,
    generated_at: NOW.toISOString(),
    period_start: isoAgo(days),
    period_end: NOW.toISOString(),
    totals: {
      total_test_cases: total,
      passed,
      failed,
      skipped,
      broken,
      evaluated,
      pass_rate_pct: pct1(passed, total),
      // D-0012: the server's basis per mode (latest sums the latest run's counters: executions).
      pass_rate_basis: mode === 'latest' ? 'executions' : 'unique_tests',
      pass_rate_basis_label: mode === 'latest' ? 'per test execution' : 'per unique test',
      fail_rate_pct: pct1(failed, total),
      skip_rate_pct: pct1(skipped, total),
      broken_rate_pct: pct1(broken, total),
      weighted_pass_rate_pct: pct1(passed, evaluated),
    },
    run_count: runCount,
    runs_per_day: mode === 'window' ? Math.round((runCount / days) * 100) / 100 : null,
    avg_duration_ms: 512_400,
    latest_run_at: isoAgo(0, 2),
    flaky_test_count: 3,
    flaky_rate_pct: pct1(3, total),
    flaky_criteria: { window_runs: 10, min_runs: 5, min_flips: 2, min_failure_ratio: 0.1, max_failure_ratio: 0.9 },
    suites,
    top_failing_tests: SUMMARY_TOP_FAILING.map(([test_name, suite_name, class_name, failures]) => ({
      suite_name,
      class_name,
      test_name,
      failures: mode === 'window' ? failures * 2 : failures,
    })),
  }
}

/** `/reports/summary`: the report, and (VIZ-607) the reader's background
 *  exports, none here, so the Background exports panel stays hidden. */
export const SUMMARY_REPORT: ApiHandlers = [
  ...LAYOUT,
  ['/api/v1/reports/summary', summaryReport],
  ['/api/v1/reports/summary/exports', () => []],
]

// ── Coverage (/coverage) ───────────────────────────────────────────────────

export const COVERAGE: ApiHandlers = [...LAYOUT, ...RUNS, ...ANALYTICS]

// ── Failure analysis (/failures) ───────────────────────────────────────────

const FAILURE_CATEGORIES = {
  items: [
    { category: 'ASSERTION', count: 21, kind: 'product' },
    { category: 'TIMEOUT', count: 9, kind: 'infrastructure' },
    { category: 'LOCATOR', count: 6, kind: 'test_code' },
  ],
  by_kind: [
    { kind: 'product', count: 21 },
    { kind: 'infrastructure', count: 9 },
    { kind: 'test_code', count: 6 },
    { kind: 'unknown', count: 0 },
  ],
  period_days: 30,
}

/** W07 FAIL-01: the test case ids of the rows' latest failures ("Open in run" targets). */
export const TOP_FAILING_CASE_IDS = [0, 1, 2, 3].map((i) => `c0000000-0000-4000-8000-00000000000${i}`)

/** The first row's latest error and stack head (FAIL-01): server-truncated text, rendered as text. */
export const TOP_FAILING_DETAIL = {
  error: 'AssertionError: expected "Card declined: insufficient funds" but was "Payment failed"',
  stackFirstLine: 'at CardDeclinedSpec.shows reason (tests/payments/card-declined.spec.ts:41:7)',
  stack: [
    'AssertionError: expected "Card declined: insufficient funds" but was "Payment failed"',
    '    at CardDeclinedSpec.shows reason (tests/payments/card-declined.spec.ts:41:7)',
    '    at processTicksAndRejections (node:internal/process/task_queues:95:5)',
    '    at async Runner.runTest (node_modules/@playwright/test/lib/runner.js:212:3)',
  ].join('\n'),
  owner: 'Priya Nair',
  ownerTeam: 'Payments',
} as const

/**
 * W07 FAIL-01 (contract §1.5): each Top failing row's latest failure, its
 * owner and its run. One owner per source: an assignee (with the rule team
 * beside it), an ownership-rule team, nobody, a component-map team; one
 * hostile error (it must arrive as text), one row with no message and no
 * trace.
 */
const TOP_FAILING_LATEST = [
  {
    latest_run_id: RUN_ID,
    latest_failed_at: isoAgo(0, 2),
    latest_error: TOP_FAILING_DETAIL.error,
    latest_stack_head: TOP_FAILING_DETAIL.stack,
    owner: TOP_FAILING_DETAIL.owner,
    owner_source: 'assignee',
    owner_team: TOP_FAILING_DETAIL.ownerTeam,
  },
  {
    latest_run_id: '44444444-4444-4444-8444-100000000001',
    latest_failed_at: isoAgo(2, 2),
    latest_error: `TypeError: ${HOSTILE_NAME} is not a function`,
    latest_stack_head: `TypeError: ${HOSTILE_NAME} is not a function\n    at total (src/checkout/total.ts:18:11)`,
    owner: 'Checkout',
    owner_source: 'rule',
    owner_team: 'Checkout',
  },
  {
    latest_run_id: '44444444-4444-4444-8444-100000000003',
    latest_failed_at: isoAgo(3, 2),
    latest_error: null,
    latest_stack_head: null,
    owner: null,
    owner_source: null,
    owner_team: null,
  },
  {
    latest_run_id: '44444444-4444-4444-8444-100000000005',
    latest_failed_at: isoAgo(4, 2),
    latest_error: 'Error: locator.click: Timeout 5000ms exceeded.',
    latest_stack_head: null,
    owner: 'Search',
    owner_source: 'component_map',
    owner_team: 'Search',
  },
]

const TOP_FAILING = {
  items: [
    ['card declined shows reason', 'Payments', 9, 'ASSERTION', 'product'],
    ['checkout total includes tax', 'Checkout', 7, 'ASSERTION', 'product'],
    ['refund webhook retried', 'Payments', 5, 'TIMEOUT', 'infrastructure'],
    ['search paginates', 'Search', 3, 'LOCATOR', 'test_code'],
  ].map(([test, suite, count, category, kind], i) => ({
    test_name: test,
    fail_count: count,
    test_fingerprint: `fp-top-${i}`,
    suite_name: suite,
    class_name: `${suite}Spec`,
    failure_category: category,
    failure_kind: kind,
    last_failed: isoAgo(i === 0 ? 0 : i + 1, 2),
    // HON-05: the run of this test's last failure (run 0, build 240, FAILED).
    last_failed_run_id: RUN_ID,
    last_failed_build: '240',
    failure_step: null,
    // W07 FAIL-01: one project in scope, so the detail is answered.
    detail_available: true,
    latest_test_case_id: TOP_FAILING_CASE_IDS[i],
    ...TOP_FAILING_LATEST[i],
  })),
}

/** The same rows in All Projects: `detail_available: false`, every §1.5 key null. */
const TOP_FAILING_NO_DETAIL = {
  items: TOP_FAILING.items.map((item) => ({
    ...item,
    detail_available: false,
    latest_run_id: null,
    latest_test_case_id: null,
    latest_failed_at: null,
    latest_error: null,
    latest_stack_head: null,
    owner: null,
    owner_source: null,
    owner_team: null,
  })),
}

/**
 * W07 FAIL-02: `GET /analytics/time-to-fix` (contract §2.7): measured, the
 * median 43.2 h (`1.8 d`), 23 fixed; `days` follows the request.
 */
export function timeToFixBody(days: number, measured = true) {
  const meta = { measured, reason: measured ? null : `Fewer than 5 tests were fixed in the last ${days} days (3 fixed).` }
  return measured
    ? {
        measured: true, reason: null, median_hours: 43.2, mean_hours: 51.6, fixed: 23, open: 4,
        excluded_flaky_tests: 2, excluded_oscillating_tests: 1, min_fixes: 5, window_days: days, meta,
      }
    : {
        measured: false, reason: meta.reason, median_hours: null, mean_hours: null, fixed: 3, open: 2,
        excluded_flaky_tests: 0, excluded_oscillating_tests: 0, min_fixes: 5, window_days: days, meta,
      }
}

export const TIME_TO_FIX_PATH = '/api/v1/analytics/time-to-fix'

const JIRA_METADATA = {
  available: false,
  reason: 'not_configured',
  projects: [],
  issue_types: [],
  default_project_key: null,
  webhook_available: false,
}

export const FAILURES: ApiHandlers = [
  ...LAYOUT,
  ...RUNS,
  ...ANALYTICS,
  ['/api/v1/analytics/failure-categories', () => FAILURE_CATEGORIES],
  // FAIL-01: the detail is answered only with ONE project in scope (All Projects: every key null).
  ['/api/v1/analytics/top-failing', ({ url }) => (url.searchParams.get('project_id') ? TOP_FAILING : TOP_FAILING_NO_DETAIL)],
  [TIME_TO_FIX_PATH, (request) => timeToFixBody(intParam(request, 'days', 30))],
  [/^\/api\/v1\/projects\/[^/]+\/defects\/jira\/metadata$/, () => JIRA_METADATA],
  [
    /^\/api\/v1\/runs\/[^/]+\/suspects$/,
    ({ url, path }) => ({
      run_id: path.split('/')[4],
      cluster_id: null,
      fingerprint: url.searchParams.get('fingerprint'),
      available: false,
      reason: 'no_commit_range',
      caveat: 'No commit range was recorded for this run.',
      suspects: [],
    }),
  ],
  // W23b FAIL-12: opening a row's Suspects also reads that test's narrowed range (one more read).
  [/^\/api\/v1\/runs\/[^/]+\/bisect$/, offlineNarrowing],
]

/**
 * W23b FAIL-12: the default `GET /api/v1/runs/{run_id}/bisect?fingerprint=` answer -- the reference K3s install's, in the REAL
 * `BisectResponse` shape: narrowed on the run's branch (`main`), last passed in build 238 (`runs()[2]`), first
 * failed in build 240 (`runs()[0]`), build 239 in between did not run the test, and no commit list (offline
 * mode). `run_id` / `fingerprint` echo the request; the test's name is the top-failing row's with that
 * fingerprint. No existing region opens Suspects, so this moves no PNG; `fixtures-bisect-drift.ts` scripts
 * every other answer.
 */
export function offlineNarrowing({ url, path }: ApiRequest) {
  const fingerprint = url.searchParams.get('fingerprint') ?? ''
  const [bad, between, good] = runs()
  const ref = (run: FixtureRun, outcome: string, commit: string | null) => ({
    run_id: run.id,
    build_number: String(run.build_number),
    commit_hash: commit,
    branch: run.branch,
    created_at: run.created_at,
    ci_run_url: null,
    outcome,
  })
  return {
    run_id: path.split('/')[4],
    fingerprint,
    test_name: TOP_FAILING.items.find((row) => row.test_fingerprint === fingerprint)?.test_name ?? fingerprint,
    state: 'narrowed',
    series_branch: bad.branch,
    anchor: 'same_branch',
    fallback_branch: null,
    good: ref(good, 'pass', 'goodsentinel01'),
    bad: ref(bad, 'fail', 'badsentinel002'),
    streak_length: 1,
    untested_runs: [ref(between, 'untested', null)],
    untested_count: 1,
    runs_read: runs().length,
    bounded: false,
    narrowed_from: 'green_baseline',
    compare: {
      state: 'unavailable', reason: 'offline_mode', host: null, cached: false, commit_count: 0, truncated: false,
      commits: [], has_location_signal: false, caveat: null, run_level_commit_count: null,
    },
    generated_at: NOW.toISOString(),
  }
}

// ── Wave 2.6: the catalogue with its flags ON ──────────────────────────────
//
// Everything below is used ONLY by the flag-on specs (`tests/ci-e2e/rollout-*`
// and the `*-on` visual specs). The flag-off handler lists above are not
// touched, so every committed flag-off PNG keeps exactly its inputs.
//
// The `chart-data` payloads follow the contract shapes (`contracts/viz/
// fixtures/chart_series/valid/series_chart_data_top_n_other.json` for the
// series, `envelope/valid/*.json` for `meta`): values in PERCENTAGE POINTS,
// zero-filled days, an unmeasured bucket as `y: null` with `measured: false`
// and a reason. A payload the client validator refuses draws an error frame;
// every flag-on spec asserts that no frame is in an error state, so a bad
// fixture fails there by name instead of as a screenshot of an error.

/** Release ids (UUID-shaped, like the server's). */
export const RELEASE_ID = {
  current: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000001',
  august: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000002',
  july: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000003',
  hostile: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000004',
  planned: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000005',
  undated: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000006',
  empty: 'aaaaaaaa-aaaa-4aaa-8aaa-000000000007',
} as const

interface ReleaseSpec {
  id: string
  name: string
  status: string
  /** Days before `NOW` it was released (`released_at`). */
  released?: number
  /** Days before `NOW` it is planned (`planned_date`). */
  planned?: number
  runs: number
  /** Days of runs from its start (the length of its comparison line). */
  length: number
  /** Its pass rate on the `day`-th day since its start. */
  rate: (day: number) => number
}

/**
 * Seven releases of `PROJECT_ID`, chosen for the markers and the comparison:
 * `2026.09` (the gate run's own) released 10 days ago, inside every window
 * and at 100% on every day (the verdict-integrity case: a NO_GO beside a
 * perfect release); `2026.10` only PLANNED, 3 days ago (a planned-date
 * marker); `2026.08` 40 days ago (outside Overview's 30 days: counted as
 * outside the window, not dropped); a hostile name 55 days ago; `2026.07` 70
 * days ago; one with no date at all (never drawn); one with no runs
 * (`test_run_count: 0`, left out of the comparison).
 */
const RELEASE_SPECS: ReleaseSpec[] = [
  { id: RELEASE_ID.current, name: '2026.09', status: 'released', released: 10, runs: 9, length: 10, rate: () => 100 },
  { id: RELEASE_ID.planned, name: '2026.10', status: 'planned', planned: 3, runs: 2, length: 3, rate: (d) => 88 - d * 2 },
  { id: RELEASE_ID.august, name: '2026.08', status: 'released', released: 40, runs: 14, length: 26, rate: (d) => 82 + ((d * 7) % 11) },
  { id: RELEASE_ID.hostile, name: HOSTILE_NAME, status: 'released', released: 55, runs: 6, length: 12, rate: (d) => 71 + ((d * 5) % 9) },
  { id: RELEASE_ID.july, name: '2026.07', status: 'released', released: 70, runs: 12, length: 20, rate: (d) => 76 + ((d * 3) % 13) },
  { id: RELEASE_ID.undated, name: 'next', status: 'draft', runs: 0, length: 0, rate: () => 0 },
  { id: RELEASE_ID.empty, name: '2026.06', status: 'released', released: 85, runs: 0, length: 0, rate: () => 0 },
]

export const RELEASES = RELEASE_SPECS.map((r, i) => ({
  id: r.id,
  project_id: PROJECT_ID,
  project_name: 'Checkout',
  name: r.name,
  version: r.name,
  description: null,
  status: r.status,
  planned_date: r.planned !== undefined ? daysAgo(r.planned) : null,
  released_at: r.released !== undefined ? isoAgo(r.released, 2) : null,
  created_at: isoAgo(100 - i),
  updated_at: isoAgo(1),
  phases: [],
  test_run_count: r.runs,
}))

/** The top bar's release list with the releases above (put first: first match wins). */
const RELEASES_LIST: ApiHandlers = [['/api/v1/releases', () => page(RELEASES)]]

/** `meta` of a `chart-data` answer over the `days` ending today. */
export function chartMeta(days: number, over: Record<string, unknown> = {}) {
  return {
    schema_version: 1,
    scope: {
      projects: [{ id: PROJECT_ID, name: 'Checkout' }],
      releases: [],
      suites: [],
      window: { from: daysAgo(days - 1), to: daysAgo(0), days, timezone: 'UTC' },
    },
    totals: { matched_runs: 13, total_runs: 13, matched_executions: 2_840, total_executions: 2_840 },
    pass_rate_basis: 'executions',
    ignored_filters: [],
    truncated: false,
    truncated_total: null,
    measured: true,
    reason: null,
    includes_in_progress: 0,
    partial_day: daysAgo(0),
    generated_at: NOW.toISOString(),
    as_of: NOW.toISOString(),
    // Not in the C2 type yet; the frames read it defensively (plan OD-17).
    definitions: { grain: 'execution_row' },
    ...over,
  }
}

const NO_RUNS_REASON = 'no executions in this bucket'

/** A bucket with no data: a gap, with the server's reason. */
const gapPoint = (x: string, reason = NO_RUNS_REASON) => ({ x, y: null, n: 0, measured: false, reason })

/**
 * The seven busiest suites in the server's order (by executions), one of
 * them hostile, then the server's "Other" fold of four more. Legacy import is
 * the worst, so the heatmap must draw it first although it arrives sixth.
 */
const SERIES_SUITES: { key: string; label: string; base: number; swing: number; n: number }[] = [
  { key: 'Checkout', label: 'Checkout', base: 96, swing: 1, n: 120 },
  { key: 'Auth', label: 'Auth', base: 93, swing: 2, n: 110 },
  { key: 'Payments', label: 'Payments', base: 71, swing: 4, n: 90 },
  { key: 'Search', label: 'Search', base: 84, swing: 3, n: 70 },
  { key: 'Notifications', label: 'Notifications', base: 99, swing: 0.5, n: 40 },
  { key: 'Legacy import', label: 'Legacy import', base: 52, swing: 5, n: 30 },
  { key: HOSTILE_NAME, label: HOSTILE_NAME, base: 88, swing: 2, n: 20 },
  { key: '__other__', label: 'Other', base: 90, swing: 1.5, n: 60 },
]

const WOBBLE = [0, -1.5, 1, -3, 2, 0.5, -2, 1.5, -0.5, 2.5, -1, 0, 1, -2.5]

/** A rate in 0..100 with one decimal, a pure function of the suite and the day. */
const wobble = (base: number, swing: number, n: number) =>
  Math.round(Math.min(100, Math.max(0, base + WOBBLE[n % WOBBLE.length] * swing)) * 10) / 10

/**
 * `chart-data?metric=pass_rate&group_by=day&group_by=suite&top_n=7`: the
 * Trends multi-series AND heatmap (one request). The 7-day gap of the Trends
 * fixture is a gap in every suite; Notifications also did not run 2 days ago.
 */
function suiteSeries(days: number, suiteNames: string[] = []) {
  // C1: Compare names its suites (`suite_name`, case-insensitive on the
  // server) and folds nothing: just those suites, no "Other", no cut.
  const named = new Set(suiteNames.map((name) => name.trim().toLowerCase()))
  const suites = named.size > 0 ? SERIES_SUITES.filter((suite) => named.has(suite.key.toLowerCase())) : SERIES_SUITES
  return {
    meta: chartMeta(
      days,
      named.size > 0
        ? {}
        : {
            truncated: true,
            truncated_total: 11,
            truncated_axes: { series: { dimension: 'suite', kept: 7, total: 11 } },
          },
    ),
    series: {
      kind: 'series',
      dimensions: ['day', 'suite'],
      x_type: 'time',
      series: suites.map((suite) => ({
        key: suite.key,
        label: suite.label,
        points: Array.from({ length: days }, (_, i) => {
          const n = days - 1 - i
          const x = daysAgo(n)
          if (GAP_DAYS.has(n) || (suite.key === 'Notifications' && n === 2)) return gapPoint(x)
          return { x, y: wobble(suite.base, suite.swing, n), n: suite.n + (n % 5), measured: true, reason: null }
        }),
      })),
    },
  }
}

/**
 * `chart-data?metric=duration_p50|duration_p95&group_by=day`, in ms. The gap
 * days have neither; 4 days ago the p95 was not measured (a gap in the p95
 * line only, never 0 ms); 13 days ago the p95 is BELOW the p50 (an inverted
 * day, which the band notice names).
 */
function durationSeries(days: number, metric: 'duration_p50' | 'duration_p95') {
  const p95 = metric === 'duration_p95'
  return {
    meta: chartMeta(days),
    series: {
      kind: 'series',
      dimensions: ['day'],
      x_type: 'time',
      series: [
        {
          key: metric,
          label: p95 ? 'p95' : 'p50',
          points: Array.from({ length: days }, (_, i) => {
            const n = days - 1 - i
            const x = daysAgo(n)
            if (GAP_DAYS.has(n)) return gapPoint(x)
            if (p95 && n === 4) return gapPoint(x, 'too few executions for a 95th percentile')
            const p50 = 1_800 + ((n * 170) % 900)
            const value = p95 ? (n === 13 ? p50 - 300 : p50 * 3 + ((n * 410) % 2_500)) : p50
            return { x, y: value, n: 180 + ((n * 13) % 40), measured: true, reason: null }
          }),
        },
      ],
    },
  }
}

/**
 * `chart-data?metric=pass_rate&group_by=day&group_by=release&release_id=...`:
 * one series per requested release that exists, over the window, each
 * measured for `length` days from its start. The lengths differ, so aligned
 * on their starts some lines run past others.
 */
function releaseSeries(days: number, releaseIds: string[], rate?: number) {
  const picked = releaseIds
    .map((id) => RELEASE_SPECS.find((r) => r.id === id))
    .filter((r): r is ReleaseSpec => r !== undefined)
  return {
    meta: chartMeta(days, {
      definitions: { grain: 'run_aggregate' },
      comparability: { comparable: true, reason: null, reason_code: null },
    }),
    series: {
      kind: 'series',
      dimensions: ['day', 'release'],
      x_type: 'time',
      series: picked.map((release) => {
        const start = release.released ?? release.planned ?? 0
        return {
          key: release.id,
          label: release.name,
          points: Array.from({ length: days }, (_, i) => {
            const n = days - 1 - i
            const since = start - n
            if (since < 0 || since >= release.length) return gapPoint(daysAgo(n))
            const y = rate ?? release.rate(since)
            return { x: daysAgo(n), y, n: 40 + ((since * 7) % 30), measured: true, reason: null }
          }),
        }
      }),
    },
  }
}

/**
 * A `{meta, series}` chart response as the SERVER sends it: every analytics
 * route answers `with_meta(payload, meta)` (`backend/app/services/
 * analytics_meta.py`), i.e. the C3 series' keys at the TOP level and `meta`
 * beside them, so a chart-data body's `series` is the ARRAY of lines.
 * Wave 3 FK0 found that every Wave 2.6 fixture was hand-wrapped as
 * `{meta, series: {kind, ...}}`, which hid that the client read only the
 * wrapped form; the client now reshapes the wire body
 * (`chartResponseFromEnvelope`), and these fixtures send the wire body so the
 * e2e runs that reshape. The data is unchanged, so every flag-on PNG is too.
 */
export function onTheWire(response: { meta: unknown; series: Record<string, unknown> }): Record<string, unknown> {
  return { ...response.series, meta: response.meta }
}

/** Every `chart-data` request the catalogue makes, answered by its parameters. */
function chartData(request: ApiRequest, releaseRate?: number) {
  const q = request.url.searchParams
  const days = intParam(request, 'days', 30)
  const metric = q.get('metric')
  const groupBy = q.getAll('group_by').join(',')
  if (metric === 'pass_rate' && groupBy === 'day,suite') return onTheWire(suiteSeries(days, q.getAll('suite_name')))
  if ((metric === 'duration_p50' || metric === 'duration_p95') && groupBy === 'day') {
    return onTheWire(durationSeries(days, metric))
  }
  if (metric === 'pass_rate' && groupBy === 'day,release') {
    return onTheWire(releaseSeries(days, q.getAll('release_id'), releaseRate))
  }
  const ladder = ladderChartData(request)
  if (ladder) return ladder
  // An unexpected chart request is a fixture gap: answer it loudly.
  return respond(400, { detail: `no chart-data fixture for metric=${metric} group_by=${groupBy}` })
}

export const CHART_DATA_PATH = '/api/v1/analytics/chart-data'
const CHART_DATA: ApiHandlers = [[CHART_DATA_PATH, (request) => chartData(request)]]

/**
 * `GET /analytics/top-failing`: twelve tests, most failures first, a tie at
 * the 10th / 11th place (3 and 3), a hostile name, one name in two suites.
 */
const TOP_FAILING_12: [string, string, number][] = [
  ['card declined shows reason', 'Payments', 14],
  ['login times out', 'Auth', 11],
  ['login times out', 'Checkout', 9],
  [HOSTILE_NAME, 'Search', 8],
  ['refund webhook retried', 'Payments', 7],
  ['checkout total includes tax', 'Checkout', 6],
  ['search paginates', 'Search', 5],
  ['token refresh', 'Auth', 4],
  ['apply coupon', 'Checkout', 4],
  ['address autocomplete', 'Checkout', 3],
  ['email receipt sent', 'Notifications', 3],
  ['legacy csv import keeps encoding', 'Legacy import', 1],
]

export const TOP_FAILING_ROWS = TOP_FAILING_12.map(([test, suite, count], i) => ({
  test_name: test,
  fail_count: count,
  test_fingerprint: `fp-top12-${i}`,
  suite_name: suite,
  class_name: 'SuiteSpec',
  failure_category: i % 3 === 0 ? 'TIMEOUT' : 'ASSERTION',
  failure_kind: i % 3 === 0 ? 'infrastructure' : 'product',
  last_failed: isoAgo(i % 4, 2),
  last_failed_run_id: RUN_ID,
  last_failed_build: '240',
  failure_step: null,
}))

export const TOP_FAILING_PATH = '/api/v1/analytics/top-failing'
const TOP_FAILING_HANDLER: ApiHandlers = [[TOP_FAILING_PATH, () => ({ items: TOP_FAILING_ROWS })]]

/** /overview with the catalogue: + top failing (Failure categories draws the page's own read). */
export const OVERVIEW_ON: ApiHandlers = [...RELEASES_LIST, ...TOP_FAILING_HANDLER, ...OVERVIEW]

// `TRENDS_ON` and `SUITE_DETAIL_ON` are declared after `WAVE3` (end of file): they answer the Wave 3 reads too.

/** /reports/summary with the catalogue: + the trend (`/metrics/trends`). */
export const SUMMARY_REPORT_ON: ApiHandlers = [...RELEASES_LIST, ...SUMMARY_REPORT, ['/api/v1/metrics/trends', trends]]


/** Seven clusters: past the donut's five, so the share is a ranked bar. */
const GATE_CLUSTER_SPECS_7: { label: string; size: number }[] = [
  { label: 'Payment gateway timeout', size: 9 },
  { label: 'Tax rounding mismatch', size: 6 },
  { label: HOSTILE_NAME, size: 5 },
  { label: 'Session cookie not cleared', size: 4 },
  { label: 'Search index stale', size: 3 },
  { label: 'Coupon expiry off by one', size: 2 },
  { label: 'Webhook signature mismatch', size: 1 },
]

export const GATE_CLUSTERS_7 = GATE_CLUSTER_SPECS_7.map((c, i) => ({
  id: `gate7-cluster-row-${i + 1}`,
  cluster_id: `gate7-cluster-${i + 1}`,
  label: c.label,
  size: c.size,
  representative_error: `${c.label}: expected success, got error`,
  member_test_ids: Array.from({ length: c.size }, (_, j) => `tc-gate7-${i}-${j}`),
  cohesion_score: 0.9 - i * 0.1,
  criticality_level: i < 2 ? 'CRITICAL' : 'HIGH',
  dimension_scores: [],
}))

/** A GO (the other half of verdict integrity: a GO beside a 0% release). */
const GO_DECISION = {
  ...FLOORED_DECISION,
  recommendation: 'GO',
  risk_score: 12,
  composite_risk: 12,
  input_snapshot: {},
  reasoning: 'All dimensions under the GO threshold',
  pass_rate: 97.5,
}

export interface GateOnOptions {
  /** The decision's clusters (default none, as in `FLOORED_DECISION`). */
  clusters?: readonly unknown[]
  /** The run's release (default 2026.09); `null`: the run has no release. */
  releaseId?: string | null
  /** The release list (default `RELEASES`). */
  releases?: readonly unknown[]
  /** The GO decision instead of the floored NO_GO. */
  go?: boolean
  /** Every measured release day at this rate (100 or 0 for the integrity cases). */
  releaseRate?: number
}

/**
 * /release-gate/<run> with the catalogue: + `GET /runs/{id}` (the run's
 * release) and one `chart-data` by release. The decision is the committed
 * `FLOORED_DECISION` (NO_GO) unless `go`.
 */
export function releaseGateOn(options: GateOnOptions = {}): ApiHandlers {
  const decision = { ...(options.go ? GO_DECISION : FLOORED_DECISION), cluster_insights: options.clusters ?? [] }
  const releaseId = options.releaseId === undefined ? RELEASE_ID.current : options.releaseId
  const releaseList = options.releases ?? RELEASES
  const release = RELEASES.find((r) => r.id === releaseId)
  return [
    ['/api/v1/releases', () => page([...releaseList])],
    [CHART_DATA_PATH, (request) => chartData(request, options.releaseRate)],
    [
      /^\/api\/v1\/runs\/[0-9a-f-]{36}$/,
      ({ path }) => {
        const run = runs().find((r) => r.id === path.split('/')[4])
        if (!run) return respond(404, { detail: 'Run not found' })
        return { ...run, release_id: releaseId, release_name: release?.name ?? null }
      },
    ],
    [/^\/api\/v1\/release-readiness\/[^/]+$/, () => decision],
    ...RELEASE_GATE,
  ]
}

// ── Wave 3: the advanced sections (both flags ON) ──────────────────────────
//
// Used ONLY by the Wave 3 flag-on specs (`tests/ci-e2e/rollout-heatmaps`,
// `-coverage-map`, `-failure-groups`, `-scatter`, `-drill`, `-cross-filter`,
// the Wave 3 lines of `rollout-trends` / `rollout-suite-detail`, and the Wave 3
// regions of the `*-on` visual specs). The flag-off handler lists are not
// touched, so every committed flag-off PNG keeps exactly its inputs.
//
// Every body is the server's WIRE shape, transcribed (not imported, see the
// header) from the response builders named on each: the C3 keys at the TOP
// level with `meta` beside them (`with_meta`), the envelope keys a route
// lifts into `meta` (`truncated`, `truncated_axes`, `outside_window`) absent
// from the body, ids and keys spelled as the SQL spells them (suite keys
// LOWER-cased, `s:` / `c:` / `t:` node ids, UPPERCASE sentinel ids), and
// `meta.scope.suites` the suites the SQL applied (`build_meta`).
// `tests/ci-e2e/rollout-fixtures.spec.ts` validates every one with the
// client's own `validateAnyChartSeries` / `validateEnvelopeMeta`, so a bad
// fixture fails there by name, never as an error frame in a screenshot.

/** A 250-character name: every label channel must cut or wrap it, never spill. */
export const HOSTILE_LONG_NAME = `Checkout regression ${'with a very long generated test name '.repeat(8)}`.slice(0, 250)
/** The hostile names every Wave 3 label channel carries: markup, two Object members, and a 250-character name. */
export const HOSTILE_NAMES = [HOSTILE_NAME, 'constructor', '__proto__', HOSTILE_LONG_NAME] as const

export const HEATMAP_PATH = '/api/v1/analytics/heatmap'
export const COVERAGE_MAP_PATH = '/api/v1/analytics/coverage-map'
export const FAILURE_GROUPS_PATH = '/api/v1/analytics/failure-groups'
export const SYSTEMIC_CLUSTERS_PATH = '/api/v1/analytics/systemic-clusters'
export const TEST_SCATTER_PATH = '/api/v1/analytics/test-scatter'
export const CHART_ROWS_PATH = '/api/v1/analytics/chart-data/rows'

/**
 * An analytics refusal as `core/analytics_errors.error_body` writes it (a 422
 * carries `param` and `allowed`). The client never sends one of these
 * requests; a fixture answers it so a section that did would fail loudly.
 */
export const refusal = (code: string, param: string | null = null) => ({
  code,
  message: `refused: ${code}`,
  param,
  allowed: null,
  request_id: `req-fixture-${code}`,
  detail: `refused: ${code}`,
})

/** chart-data's suite KEY: `LOWER(effective suite)` (`chart_data_service.DIMENSIONS['suite']`). */
export const suiteKey = (label: string) => label.toLowerCase()

/**
 * `build_meta`'s `scope.suites`: the suites the SQL applied, through
 * `suite_keys` (trimmed, lower-cased, blanks dropped, duplicates collapsed).
 * The drill ladder's stale-response guard reads it (FK5 decision 7).
 */
function scopedTo<T>(request: ApiRequest, body: T): T {
  const suites = [
    ...new Set(
      request.url.searchParams
        .getAll('suite_name')
        .map((name) => name.trim().toLowerCase())
        .filter(Boolean),
    ),
  ]
  const record = body as unknown as { meta?: { scope?: Record<string, unknown> } }
  if (!record.meta?.scope || suites.length === 0) return body
  return { ...record, meta: { ...record.meta, scope: { ...record.meta.scope, suites } } } as unknown as T
}

/** Two decimals, as Python's `round(x, 2)` (every value here is exact enough not to hit a half). */
const round2 = (value: number) => Math.round(value * 100) / 100

interface StatusCounts {
  passed: number
  failed: number
  broken: number
  skipped: number
  unknown: number
}

const NO_COUNTS: StatusCounts = { passed: 0, failed: 0, broken: 0, skipped: 0, unknown: 0 }

/** `n` executions, `skipped` of them skipped, the rest `rate` % passed; a third of the failures broken. */
function statusCounts(n: number, rate: number, skipped = 0): StatusCounts {
  const evaluated = n - skipped
  const passed = Math.round((evaluated * rate) / 100)
  const bad = evaluated - passed
  const broken = Math.floor(bad / 3)
  return { passed, failed: bad - broken, broken, skipped, unknown: 0 }
}

const evaluatedOf = (c: StatusCounts) => c.passed + c.failed + c.broken
const executionsOf = (c: StatusCounts) => c.passed + c.failed + c.broken + c.skipped + c.unknown

/** `core/pass_rate.canonical_pass_rate`, two decimals; `null` (never 0) with nothing evaluated. */
function passRateOf(c: StatusCounts): number | null {
  const evaluated = evaluatedOf(c)
  return evaluated === 0 ? null : round2((c.passed / evaluated) * 100)
}

/** Code-unit order, never the locale's (the server sorts `COLLATE "C"`). */
const byCode = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0)

/** An instant as Python's `datetime.isoformat()` writes a UTC one (`+00:00`, no millisecond part when 0). */
const pyInstant = (iso: string) => iso.replace('.000Z', '+00:00')

// ── /analytics/heatmap (BE1, `heatmap_service.build_heatmap` + the router) ─

interface HeatRow {
  key: string
  label: string
  /** One per column; `null`: no execution of that row in that column. */
  cells: (StatusCounts | null)[]
}

/** The server's row rank (`definitions.rows`): most failed + broken, then most executions, then key by code point. */
function rankHeatRows(rows: HeatRow[]): HeatRow[] {
  const sum = (row: HeatRow, of: (c: StatusCounts) => number) => row.cells.reduce((total, c) => total + (c ? of(c) : 0), 0)
  return [...rows].sort(
    (a, b) =>
      sum(b, (c) => c.failed + c.broken) - sum(a, (c) => c.failed + c.broken) ||
      sum(b, executionsOf) - sum(a, executionsOf) ||
      byCode(a.key, b.key),
  )
}

/** `_cell` for a rate kind: no execution -> `null, n 0` with zero counts; nothing evaluated -> `null` with its real n. */
function rateCell(x: number, y: number, counts: StatusCounts | null) {
  if (counts === null) return { x, y, value: null, n: 0, counts: { ...NO_COUNTS } }
  return { x, y, value: passRateOf(counts), n: executionsOf(counts), counts: { ...counts } }
}

interface AxisCut {
  dimension: string
  kept: number
  total: number
}

function heatmapMeta(days: number, kind: string, cut: { series?: AxisCut; x?: AxisCut }, rate: boolean) {
  const axes = { ...(cut.x ? { x: cut.x } : {}), ...(cut.series ? { series: cut.series } : {}) }
  const truncated = Object.keys(axes).length > 0
  return chartMeta(days, {
    pass_rate_basis: rate ? 'executions' : null,
    truncated,
    // The column axis first, as chart-data's scalar does.
    truncated_total: cut.x ? cut.x.total : cut.series ? cut.series.total : null,
    ...(truncated ? { truncated_axes: axes } : {}),
    definitions: {
      kind,
      grain: 'execution_row',
      window_clock: 'test_runs.created_at, UTC',
      timezone: 'UTC',
      rows: 'worst first: the most failed + broken executions in the window',
      ...(rate ? { value: 'Pass rate in percentage points (unit: percent, 0-100)' } : {}),
    },
  })
}

function rateMatrix(columns: readonly (readonly [string, string])[], rows: HeatRow[], meta: Record<string, unknown>) {
  const ranked = rankHeatRows(rows)
  return {
    kind: 'matrix',
    value_type: 'rate',
    x_labels: columns.map(([, label]) => label),
    y_labels: ranked.map((row) => row.label),
    x_keys: columns.map(([key]) => key),
    y_keys: ranked.map((row) => row.key),
    cells: ranked.flatMap((row, y) => row.cells.map((counts, x) => rateCell(x, y, counts))),
    unit: 'percent',
    meta,
  }
}

/** The suites the server ranked for the suite x day heatmap: it keeps the default rows and counts the rest. */
export const HEATMAP_SUITE_TOTAL = 11

/**
 * `kind=suite_day`: the seven suites of the Trends series (the hostile name
 * among them), one column per UTC day of the window, oldest first. The 7-day
 * gap of the Trends fixture is a gap in every row; Notifications did not run
 * 2 days ago; Search ran only SKIPPED tests 3 days ago (a cell with
 * executions and no rate: `null`, never 0%). 11 suites ranked, 7 kept
 * (`truncated_axes.series`), never an "Other" row.
 */
export function suiteDayMatrix(days: number) {
  const columns = Array.from({ length: days }, (_, i) => [daysAgo(days - 1 - i), daysAgo(days - 1 - i)] as const)
  const rows: HeatRow[] = SERIES_SUITES.filter((suite) => suite.key !== '__other__').map((suite) => ({
    key: suiteKey(suite.label),
    label: suite.label,
    cells: columns.map((_, i) => {
      const n = days - 1 - i
      if (GAP_DAYS.has(n) || (suite.key === 'Notifications' && n === 2)) return null
      const executions = suite.n + (n % 5)
      if (suite.key === 'Search' && n === 3) return { ...NO_COUNTS, skipped: executions }
      return statusCounts(executions, wobble(suite.base, suite.swing, n), n % 3)
    }),
  }))
  const cut = { series: { dimension: 'suite', kept: rows.length, total: HEATMAP_SUITE_TOTAL } }
  return rateMatrix(columns, rows, heatmapMeta(days, 'suite_day', cut, true))
}

/**
 * The suites of the Coverage page and the hostile ones (markup and two Object
 * members, as suite names an ingested CI file can carry), each with a base
 * pass rate.
 */
const MATRIX_SUITES: { label: string; base: number }[] = [
  { label: 'Auth', base: 94 },
  { label: 'Checkout', base: 97 },
  { label: 'Payments', base: 56 },
  { label: 'Search', base: 76 },
  { label: 'Notifications', base: 99 },
  { label: HOSTILE_NAME, base: 88 },
  { label: 'constructor', base: 91 },
  { label: '__proto__', base: 83 },
]

/**
 * Environment columns, busiest first: the key is `LOWER(TRIM(environment))`,
 * the label its ingested spelling; runs with none are the `(none)` bucket.
 */
export const HEATMAP_ENVIRONMENTS = [
  ['ci', 'CI'],
  ['staging', 'Staging'],
  ['production', 'Production'],
  ['(none)', '(none)'],
] as const

/**
 * `kind=suite_environment`: eight suites x four environments. Notifications
 * never ran in production (no execution: `null`, n 0); the hostile suite ran
 * only skipped tests with no environment (n 6, nothing evaluated: `null`).
 */
export function suiteEnvironmentMatrix(days: number) {
  const rows: HeatRow[] = MATRIX_SUITES.map((suite, s) => ({
    key: suiteKey(suite.label),
    label: suite.label,
    cells: HEATMAP_ENVIRONMENTS.map(([env], e) => {
      if (suite.label === 'Notifications' && env === 'production') return null
      if (suite.label === HOSTILE_NAME && env === '(none)') return { ...NO_COUNTS, skipped: 6 }
      const offset = [0, -4, 2, -10][e]
      return statusCounts(30 + e * 7 + s * 3, Math.min(100, suite.base + offset), e % 2)
    }),
  }))
  return rateMatrix(HEATMAP_ENVIRONMENTS, rows, heatmapMeta(days, 'suite_environment', {}, true))
}

/**
 * Release columns, oldest version first, then the runs no release claims
 * (`order_release_columns`: key `unattributed`, label `(unattributed)`): the
 * releases of `RELEASES` that ran, the hostile name among them.
 */
export const HEATMAP_RELEASES: readonly (readonly [string, string])[] = [
  [RELEASE_ID.july, '2026.07'],
  [RELEASE_ID.hostile, HOSTILE_NAME],
  [RELEASE_ID.august, '2026.08'],
  [RELEASE_ID.current, '2026.09'],
  [RELEASE_ID.planned, '2026.10'],
  ['unattributed', '(unattributed)'],
]

/** `kind=suite_release`: eight suites x six release columns; Notifications has nothing in 2026.10. */
export function suiteReleaseMatrix(days: number) {
  const rows: HeatRow[] = MATRIX_SUITES.map((suite, s) => ({
    key: suiteKey(suite.label),
    label: suite.label,
    cells: HEATMAP_RELEASES.map(([id], r) => {
      if (suite.label === 'Notifications' && id === RELEASE_ID.planned) return null
      const drift = [-6, -3, 0, 2, -8, -12][r]
      return statusCounts(20 + r * 5 + s * 2, Math.max(0, Math.min(100, suite.base + drift)), r % 3 === 2 ? 1 : 0)
    }),
  }))
  return rateMatrix(HEATMAP_RELEASES, rows, heatmapMeta(days, 'suite_release', {}, true))
}

/** Suite detail's last runs as test x run columns, oldest to newest (key = run id, label = build number, which may repeat). */
export const HEATMAP_RUNS = Array.from({ length: 12 }, (_, i) => {
  const build = i === 7 ? 228 : 218 + i * 2
  return [`77777777-7777-4777-8777-${String(i).padStart(12, '0')}`, String(build)] as const
})

/** The tests of the Auth suite that failed in the window (the hostile names among them), with a status per run. */
export const HEATMAP_TESTS: { fingerprint: string; name: string; pattern: string }[] = [
  // p passed, f failed, b broken, s skipped, - not in that run
  { fingerprint: 'fp-auth-3', name: 'logout clears session', pattern: 'ppfpfffbpfff' },
  { fingerprint: 'fp-auth-2', name: 'token refresh', pattern: 'pfpfp-pfpfpf' },
  { fingerprint: 'fp-auth-1', name: 'login rejects bad password', pattern: 'pppppfpppppb' },
  { fingerprint: 'fp-auth-h', name: HOSTILE_NAME, pattern: 'ppppfpppfppp' },
  { fingerprint: 'fp-auth-c', name: 'constructor', pattern: 'sppppppbpppp' },
  { fingerprint: 'fp-auth-p', name: '__proto__', pattern: '--ppppfppppp' },
  { fingerprint: 'fp-auth-l', name: HOSTILE_LONG_NAME, pattern: 'pppppppppfpp' },
]

const RUN_STATUS: Record<string, string | null> = { p: 'passed', f: 'failed', b: 'broken', s: 'skipped', '-': null }

/**
 * `kind=test_run` (a STATUS matrix, `_cell`'s non-rate branch: one execution
 * per cell, `value` its status, `null` with n 0 when the test was not in that
 * run; no `unit`, no `counts`; `pass_rate_basis: null`). Rows: the tests with
 * the most failed + broken executions in the window, fingerprint ascending on
 * a tie (a never-failing test is not a row).
 */
export function testRunMatrix(days: number) {
  const fails = (pattern: string) => [...pattern].filter((c) => c === 'f' || c === 'b').length
  const ranked = [...HEATMAP_TESTS].sort((a, b) => fails(b.pattern) - fails(a.pattern) || byCode(a.fingerprint, b.fingerprint))
  return {
    kind: 'matrix',
    value_type: 'status',
    x_labels: HEATMAP_RUNS.map(([, label]) => label),
    y_labels: ranked.map((t) => t.name),
    x_keys: HEATMAP_RUNS.map(([key]) => key),
    y_keys: ranked.map((t) => t.fingerprint),
    cells: ranked.flatMap((t, y) =>
      [...t.pattern].map((c, x) => {
        const status = RUN_STATUS[c]
        return status === null ? { x, y, value: null, n: 0 } : { x, y, value: status, n: 1 }
      }),
    ),
    meta: heatmapMeta(days, 'test_run', {}, false),
  }
}

/** `GET /analytics/heatmap?kind=...` (refusing what the service refuses; the client never asks it). */
function heatmap(request: ApiRequest) {
  const q = request.url.searchParams
  const kind = q.get('kind')
  const days = intParam(request, 'days', 30)
  const project = q.get('project_id')
  if ((kind === 'test_run' || kind === 'suite_release') && !project) return respond(422, refusal('project_required', 'project_id'))
  if (kind === 'suite_day' && days > 90) return respond(422, refusal('window_cap', 'days'))
  if (days < 1 || days > 365) return respond(422, refusal('window_range', 'days'))
  if (kind === 'suite_day') return scopedTo(request, suiteDayMatrix(days))
  if (kind === 'suite_environment') return scopedTo(request, suiteEnvironmentMatrix(days))
  if (kind === 'suite_release') return scopedTo(request, suiteReleaseMatrix(days))
  if (kind === 'test_run') return scopedTo(request, testRunMatrix(days))
  return respond(422, refusal('kind_enum', 'kind'))
}

// ── /analytics/coverage-map (BE2, `coverage_map_service.assemble`) ─────────

/** Separates a class node id's suite key from its class key (`KEY_SEPARATOR`, U+241F). */
export const COVERAGE_KEY_SEPARATOR = '␟'
/** The class key of tests with no class (`NO_CLASS_KEY`), labelled `(ungrouped)`. */
export const NO_CLASS_KEY = '__none__'

export interface MapTest {
  fingerprint: string
  name: string
  /** Executions in the window; `null`: none (idle). */
  counts: StatusCounts | null
  /** Days since its last execution anywhere in the project; `null`: never seen. */
  lastDays: number | null
  /** Ingestion created it but its runs are gone (`unknown`, not `never`). */
  lost?: boolean
  flaky?: boolean
}

export interface MapClass {
  key: string
  tests: MapTest[]
}

export interface MapSuite {
  label: string
  classes: MapClass[]
}

/** Tests named `names`, each run 12-20 times at about `rate` %, last run `lastDays` (or one more) ago. */
export function mapTests(prefix: string, names: string[], rate: number, lastDays: number, flaky: number[] = []): MapTest[] {
  return names.map((name, i) => ({
    fingerprint: `fp-${prefix}-${i}`,
    name,
    counts: statusCounts(12 + ((i * 5) % 9), Math.max(0, Math.min(100, rate - ((i * 7) % 15))), i % 3 === 2 ? 1 : 0),
    lastDays: lastDays + (i % 2),
    flaky: flaky.includes(i),
  }))
}

const numbered = (stem: string, count: number) => Array.from({ length: count }, (_, i) => `${stem} ${i + 1}`)

/** Tests with no execution in the window and `lastDays` since their last one (seen, idle). */
const idle = (tests: MapTest[]) => tests.map((t) => ({ ...t, counts: null }))

/**
 * The project's coverage map: ten suites under the root. Checkout is the
 * largest (one class is a FILE PATH, as pytest reports it); Auth holds the
 * Suite detail page's four tests, an `(ungrouped)` class and a hostile class;
 * Payments a test that never ran; Notifications ONE test; Legacy import never
 * ran at all (`never`); Archived lost its runs (`unknown`); Search last ran 40
 * days ago (seen, not run in a 30-day window); the hostile suite; and the
 * `(none)` bucket of rows with no suite, and a suite named `__proto__`.
 */
export const COVERAGE_MAP_SUITES: MapSuite[] = [
  {
    label: 'Checkout',
    classes: [
      { key: 'CheckoutSpec', tests: mapTests('checkout-0', numbered('checkout step', 8), 97, 0, [3]) },
      { key: 'CouponSpec', tests: mapTests('checkout-1', numbered('apply coupon', 5), 92, 1, [0]) },
      { key: 'tests/checkout/test_cart.py', tests: mapTests('checkout-2', numbered('cart total', 4), 99, 0) },
    ],
  },
  {
    label: 'Auth',
    classes: [
      {
        key: 'AuthSpec',
        tests: mapTests('auth', ['login succeeds', 'login rejects bad password', 'token refresh', 'logout clears session'], 90, 0, [2]),
      },
      { key: NO_CLASS_KEY, tests: mapTests('auth-n', ['smoke: home page', 'smoke: sign-in form'], 100, 0) },
      { key: HOSTILE_NAME, tests: mapTests('auth-h', ['constructor', '__proto__', HOSTILE_LONG_NAME], 70, 2) },
    ],
  },
  {
    label: 'Payments',
    classes: [
      { key: 'PaymentsSpec', tests: mapTests('payments-0', numbered('card payment', 6), 60, 0, [1, 4]) },
      {
        key: 'RefundSpec',
        tests: [
          ...mapTests('payments-1', numbered('refund', 2), 50, 3),
          { fingerprint: 'fp-payments-1-n', name: 'refund to a closed card', counts: null, lastDays: null },
        ],
      },
    ],
  },
  { label: 'Search', classes: [{ key: 'SearchSpec', tests: idle(mapTests('search', numbered('search query', 5), 80, 40)) }] },
  { label: 'Notifications', classes: [{ key: 'NotifySpec', tests: mapTests('notify', ['sends the receipt email'], 100, 5) }] },
  {
    label: 'Legacy import',
    classes: [
      {
        key: 'ImportSpec',
        tests: numbered('legacy import', 3).map((name, i) => ({ fingerprint: `fp-legacy-${i}`, name, counts: null, lastDays: null })),
      },
    ],
  },
  {
    label: 'Archived',
    classes: [
      {
        key: 'ArchivedSpec',
        tests: numbered('archived check', 2).map((name, i) => ({
          fingerprint: `fp-archived-${i}`,
          name,
          counts: null,
          lastDays: null,
          lost: true,
        })),
      },
    ],
  },
  { label: HOSTILE_NAME, classes: [{ key: 'HostileSpec', tests: mapTests('hostile', ['constructor', '__proto__'], 75, 1) }] },
  // A suite NAMED `__proto__` (its node id `s:__proto__`, its class `constructor`): a key that must stay data.
  { label: '__proto__', classes: [{ key: 'constructor', tests: mapTests('proto', ['constructor', '__proto__'], 88, 2) }] },
  { label: '(none)', classes: [{ key: NO_CLASS_KEY, tests: mapTests('nosuite', numbered('orphan test', 2), 85, 4) }] },
]

/**
 * W08 (TRND-12) variants of the map: another suite list (a level wider than
 * the 500-node contract, so it folds into "Other (n)") and the fingerprints
 * the last suite sync marked for review (`needs_review_count`, emitted on
 * every node only when given: the default map has no such key, so its
 * regions do not move).
 */
export interface CoverageMapOptions {
  suites?: readonly MapSuite[]
  needsReview?: ReadonlySet<string>
}

/** `MAX_CHILDREN` / `KEPT_WHEN_FOLDED` (`coverage_map_service.py`): past 499 children, 498 are kept and the rest are "Other (n)". */
export const MAP_MAX_CHILDREN = 499
export const MAP_KEPT_WHEN_FOLDED = 498
/** `OTHER_PAGE_MAX`: the router's `other_page` is 2-50. */
export const MAP_OTHER_PAGE_MAX = 50

/** `node_stats` over a set of tests: every key present; null, never 0, with nothing to measure; `seen` iff a date. */
function nodeStats(tests: MapTest[], needsReview?: ReadonlySet<string>) {
  const sum = tests.reduce<StatusCounts>(
    (acc, t) =>
      t.counts
        ? {
            passed: acc.passed + t.counts.passed,
            failed: acc.failed + t.counts.failed,
            broken: acc.broken + t.counts.broken,
            skipped: acc.skipped + t.counts.skipped,
            unknown: acc.unknown + t.counts.unknown,
          }
        : acc,
    { ...NO_COUNTS },
  )
  const seen = tests.filter((t) => t.lastDays !== null).map((t) => t.lastDays as number)
  const last = seen.length > 0 ? Math.min(...seen) : null
  const flaky = tests.filter((t) => t.flaky).length
  return {
    test_count: tests.length,
    executions: executionsOf(sum),
    pass_rate: passRateOf(sum),
    flaky_count: flaky,
    flaky_share: tests.length > 0 ? Math.round((flaky / tests.length) * 10_000) / 10_000 : null,
    // The run's created_at, 2 h before NOW's hour: whole UTC days to NOW's day = `last`.
    last_executed_at: last === null ? null : pyInstant(isoAgo(last, 2)),
    staleness_days: last,
    recency: last !== null ? 'seen' : tests.some((t) => t.lost) ? 'unknown' : 'never',
    ...(needsReview ? { needs_review_count: tests.filter((t) => needsReview.has(t.fingerprint)).length } : {}),
  }
}

const classLabel = (key: string) => (key === NO_CLASS_KEY ? '(ungrouped)' : key)
const suiteTests = (suite: MapSuite) => suite.classes.flatMap((c) => c.tests)

/** One node (`value` = test_count, `measure` = the pass rate, every `stats` key). */
function treeNode(id: string, parentId: string | null, label: string, tests: MapTest[], needsReview?: ReadonlySet<string>) {
  const stats = nodeStats(tests, needsReview)
  return { id, parent_id: parentId, label, value: stats.test_count, measure: stats.pass_rate, stats }
}

/**
 * One page of a level's children (`build_statement`'s `cm_offset`): page 1 is
 * today's level; page `p` starts after `(p - 1) * 498` children; a page with
 * more than 499 children left keeps 498 and folds the rest into ONE "Other
 * (n)" node (`other:<root id>`, no pass rate). An offset past the children is
 * the root alone.
 */
function pagedChildren<T extends { tests: MapTest[] }>(children: T[], otherPage: number): { shown: T[]; other: T[] } {
  const rest = children.slice((otherPage - 1) * MAP_KEPT_WHEN_FOLDED)
  return rest.length > MAP_MAX_CHILDREN
    ? { shown: rest.slice(0, MAP_KEPT_WHEN_FOLDED), other: rest.slice(MAP_KEPT_WHEN_FOLDED) }
    : { shown: rest, other: [] }
}

function otherNode(rootId: string, other: { tests: MapTest[] }[], needsReview?: ReadonlySet<string>) {
  const node = treeNode(`other:${rootId}`, rootId, `Other (${other.length})`, other.flatMap((c) => c.tests), needsReview)
  return { ...node, measure: null, stats: { ...node.stats, pass_rate: null } }
}

/** Children ranked as the SQL does: most tests first, then the key by code point. */
function rankChildren<T extends { key: string; tests: MapTest[] }>(children: T[]): T[] {
  return [...children].sort((a, b) => b.tests.length - a.tests.length || byCode(a.key, b.key))
}

/**
 * One level of the map (`assemble`): the parent as the single root, then its
 * children. No children -> `nodes: []` (the contract's "no data"), never a
 * root of zero tests. Depth 3 lists a class's tests by fingerprint.
 */
export function coverageMapLevel(
  days: number,
  depth: number,
  suite: string | null,
  classKey: string | null,
  otherPage = 1,
  { suites: mapSuites = COVERAGE_MAP_SUITES, needsReview }: CoverageMapOptions = {},
) {
  const meta = chartMeta(days, {
    definitions: {
      coverage: 'test_execution',
      coverage_note:
        'Test-execution coverage: how many tests sit under a node and how they ran in the window. It is not code coverage.',
      grain: 'execution_row',
      depth,
      level: ({ 1: 'suite', 2: 'class', 3: 'test' } as Record<number, string>)[depth],
      timezone: 'UTC',
      // TRND-12: which page of the level's children this is (only when one past the first is asked).
      ...(otherPage > 1 ? { page: otherPage, children_offset: (otherPage - 1) * MAP_KEPT_WHEN_FOLDED } : {}),
    },
  })
  const empty = { kind: 'tree', nodes: [], meta }
  /** The level's root and one page of its ranked children (the root's totals are every child's, on every page). */
  const level = (rootId: string, rootLabel: string, children: { id: string; label: string; tests: MapTest[] }[]) => {
    const { shown, other } = pagedChildren(children, otherPage)
    const folded = other.length > 0
    return {
      kind: 'tree',
      nodes: [
        treeNode(rootId, null, rootLabel, children.flatMap((c) => c.tests), needsReview),
        ...shown.map((c) => treeNode(c.id, rootId, c.label, c.tests, needsReview)),
        ...(folded ? [otherNode(rootId, other, needsReview)] : []),
      ],
      meta: folded ? { ...meta, truncated: true, truncated_total: children.length } : meta,
    }
  }
  if (depth === 1) {
    const children = rankChildren(mapSuites.map((s) => ({ key: suiteKey(s.label), label: s.label, tests: suiteTests(s) })))
    return level('all', 'All suites', children.map((c) => ({ id: `s:${c.key}`, label: c.label, tests: c.tests })))
  }
  const found = mapSuites.find((s) => suiteKey(s.label) === suite)
  if (!found || suite === null) return empty
  const rootId = `s:${suite}`
  if (depth === 2) {
    return level(
      rootId,
      found.label,
      rankChildren(found.classes).map((c) => ({ id: `c:${suite}${COVERAGE_KEY_SEPARATOR}${c.key}`, label: classLabel(c.key), tests: c.tests })),
    )
  }
  const cls = found.classes.find((c) => c.key === classKey)
  if (!cls || classKey === null) return empty
  const classId = `c:${suite}${COVERAGE_KEY_SEPARATOR}${classKey}`
  const tests = [...cls.tests].sort((a, b) => byCode(a.fingerprint, b.fingerprint))
  return level(classId, classLabel(classKey), tests.map((t) => ({ id: `t:${t.fingerprint}`, label: t.name, tests: [t] })))
}

/**
 * `GET /analytics/coverage-map?depth=1|2|3[&suite][&class_key][&other_page]`
 * over `options` (refusals as `parse_level`'s and the router's: `other_page`
 * is 2-50 when sent).
 */
export function coverageMapOf(options: CoverageMapOptions = {}) {
  return (request: ApiRequest) => {
    const q = request.url.searchParams
    if (!q.get('project_id')) return respond(422, refusal('missing_parameter', 'project_id'))
    const depth = intParam(request, 'depth', 1)
    const suite = q.get('suite')
    const classKey = q.get('class_key')
    const rawPage = q.get('other_page')
    const otherPage = rawPage === null ? 1 : Number(rawPage)
    if (![1, 2, 3].includes(depth)) return respond(422, refusal('depth_enum', 'depth'))
    if (depth === 1 && (suite !== null || classKey !== null)) return respond(422, refusal('parent_unexpected', 'suite'))
    if (depth >= 2 && suite === null) return respond(422, refusal('parent_required', 'suite'))
    if (depth === 2 && classKey !== null) return respond(422, refusal('parent_unexpected', 'class_key'))
    if (depth === 3 && classKey === null) return respond(422, refusal('parent_required', 'class_key'))
    if (rawPage !== null && !(Number.isInteger(otherPage) && otherPage >= 2 && otherPage <= MAP_OTHER_PAGE_MAX)) {
      return respond(422, { detail: [{ loc: ['query', 'other_page'], msg: 'Input should be between 2 and 50', type: 'greater_than_equal' }] })
    }
    return scopedTo(request, coverageMapLevel(intParam(request, 'days', 30), depth, suite, classKey, otherPage, options))
  }
}

const coverageMap = coverageMapOf()

// ── /analytics/failure-groups (BE3, `failure_groups_service.assemble`) ─────

export const NO_MESSAGE_ID = '__NO_MESSAGE__'
export const SINGLETONS_ID = '__SINGLETONS__'

interface GroupSpec {
  signature: string
  label: string
  /** `[category, failures]`, most first (`_categories`). */
  categories: [string, number][]
  tests: number
  runs: number
  distinct: number
  /** The days (before NOW) of its first and last failure in the window. */
  first: number
  last: number
  /** `[fingerprint, name, failures]`, most first. */
  top: [string, string, number][]
}

/** 160 characters, the last one an ellipsis (`_label`). */
const groupLabel = (text: string) => (text.length <= 160 ? text : `${text.slice(0, 159)}…`)

/**
 * Eight groups, largest first: an assertion, a timeout, a refused
 * connection, a group whose most frequent line is MARKUP, two whose
 * signatures are Object members (`constructor`, `__proto__`), one whose line
 * is 250 characters (cut to 160), and a small one. Plus failures with no
 * message, singletons, nothing omitted.
 */
export const FAILURE_GROUP_SPECS: GroupSpec[] = [
  {
    signature: 'assertionerror: expected # to equal #',
    label: 'AssertionError: expected 200 to equal 500',
    categories: [
      ['product_bug', 15],
      ['flaky', 6],
    ],
    tests: 6,
    runs: 9,
    distinct: 4,
    first: 27,
    last: 0,
    top: [
      ['fp-top-0', 'card declined shows reason', 7],
      ['fp-top-1', 'checkout total includes tax', 6],
      ['fp-pay-2', 'refund amount matches', 4],
    ],
  },
  {
    signature: 'timeouterror: waiting for selector "#checkout" failed: timeout #ms exceeded',
    label: 'TimeoutError: waiting for selector "#checkout" failed: timeout 30000ms exceeded',
    categories: [['infrastructure', 12]],
    tests: 4,
    runs: 6,
    distinct: 1,
    first: 20,
    last: 1,
    top: [
      ['fp-top-2', 'refund webhook retried', 5],
      ['fp-co-4', 'checkout loads', 4],
    ],
  },
  {
    signature: 'connectionrefusederror: [errno #] connection refused',
    label: 'ConnectionRefusedError: [Errno 111] Connection refused',
    categories: [
      ['infrastructure', 7],
      ['unknown', 2],
    ],
    tests: 3,
    runs: 3,
    distinct: 1,
    first: 13,
    last: 12,
    top: [
      ['fp-pay-5', 'gateway health', 4],
      ['fp-pay-6', 'gateway retry', 3],
    ],
  },
  {
    signature: HOSTILE_NAME.toLowerCase(),
    label: HOSTILE_NAME,
    categories: [['unknown', 6]],
    tests: 2,
    runs: 4,
    distinct: 1,
    first: 9,
    last: 2,
    top: [
      ['fp-auth-h', HOSTILE_NAME, 4],
      ['fp-auth-l', HOSTILE_LONG_NAME, 2],
    ],
  },
  {
    signature: 'constructor',
    label: 'constructor',
    categories: [['test_data', 4]],
    tests: 1,
    runs: 4,
    distinct: 1,
    first: 6,
    last: 3,
    top: [['fp-auth-c', 'constructor', 4]],
  },
  {
    signature: '__proto__',
    label: '__proto__',
    categories: [['automation_defect', 3]],
    tests: 1,
    runs: 3,
    distinct: 1,
    first: 4,
    last: 1,
    top: [['fp-auth-p', '__proto__', 3]],
  },
  {
    signature: HOSTILE_LONG_NAME.toLowerCase().slice(0, 80),
    label: groupLabel(HOSTILE_LONG_NAME),
    categories: [['flaky', 2]],
    tests: 2,
    runs: 2,
    distinct: 2,
    first: 15,
    last: 14,
    top: [
      ['fp-auth-l', HOSTILE_LONG_NAME, 1],
      ['fp-co-9', 'checkout regression', 1],
    ],
  },
  {
    signature: "keyerror: 'sku'",
    label: "KeyError: 'sku'",
    categories: [['product_bug', 2]],
    tests: 1,
    runs: 2,
    distinct: 1,
    first: 3,
    last: 3,
    top: [['fp-co-2', 'order line items', 2]],
  },
]

const NO_MESSAGE = { failures: 4, tests: 2, runs: 3 }
const SINGLETONS = { groups: 5, failures: 5 }

export const groupFailures = (g: GroupSpec) => g.categories.reduce((sum, [, n]) => sum + n, 0)

/** Every failing execution in scope: the groups', the ones with no message and the singletons'. */
export const FAILURE_GROUPS_TOTAL =
  FAILURE_GROUP_SPECS.reduce((sum, g) => sum + groupFailures(g), 0) + NO_MESSAGE.failures + SINGLETONS.failures

/** `trend_axis`: every UTC day of the window (the Monday of each ISO week past 90 days), oldest first. */
function trendAxis(days: number): string[] {
  if (days <= 90) return Array.from({ length: days }, (_, i) => daysAgo(days - 1 - i))
  const monday = (n: number) => {
    const d = new Date(`${daysAgo(n)}T00:00:00Z`)
    return new Date(d.getTime() - ((d.getUTCDay() + 6) % 7) * DAY_MS).toISOString().slice(0, 10)
  }
  return [...new Set(Array.from({ length: days }, (_, i) => monday(days - 1 - i)))]
}

/** A group's failures spread over the days from its last to its first failure (sums to its failure_count). */
function groupTrend(g: GroupSpec, axis: string[], weekly: boolean) {
  const counts = new Map<string, number>()
  const span = g.first - g.last + 1
  for (let j = 0; j < groupFailures(g); j++) {
    const n = g.last + (j % span)
    const d = new Date(`${daysAgo(n)}T00:00:00Z`)
    const bucket = weekly ? new Date(d.getTime() - ((d.getUTCDay() + 6) % 7) * DAY_MS).toISOString().slice(0, 10) : daysAgo(n)
    counts.set(bucket, (counts.get(bucket) ?? 0) + 1)
  }
  return axis.map((x) => ({ x, y: counts.get(x) ?? 0 }))
}

/** Jaccard edges between the groups above (by index): weight >= 0.2, strongest first. */
const GROUP_EDGES: [number, number, number][] = [
  [0, 1, 0.5],
  [4, 5, 0.4],
  [1, 2, 0.3333],
  [0, 3, 0.25],
]

/**
 * `GET /analytics/failure-groups[?include=edges]`: `nodes` (size = failures,
 * `group` = the dominant category), `edges` only with `include=edges` (source
 * < target by code point), `groups` in rank order, the roll-ups as objects
 * (never nodes). `empty`: a scope with no failing execution
 * (`total_failures: 0`, every share `null`).
 */
export function failureGroupsBody(days: number, options: { edges?: boolean; empty?: boolean } = {}) {
  const specs = options.empty ? [] : FAILURE_GROUP_SPECS
  const total = options.empty ? 0 : FAILURE_GROUPS_TOTAL
  const share = (n: number) => (total <= 0 ? null : n / total)
  const weekly = days > 90
  const axis = trendAxis(days)
  const edges =
    options.edges && !options.empty
      ? GROUP_EDGES.map(([a, b, weight]) => {
          const [source, target] = [specs[a].signature, specs[b].signature].sort(byCode)
          return { source, target, weight }
        })
      : []
  return {
    kind: 'graph',
    nodes: specs.map((g) => ({ id: g.signature, label: g.label, size: groupFailures(g), group: g.categories[0][0] })),
    edges,
    groups: specs.map((g) => ({
      id: g.signature,
      signature: g.signature,
      label: g.label,
      distinct_raw_lines: g.distinct,
      failure_count: groupFailures(g),
      affected_tests: g.tests,
      affected_runs: g.runs,
      first_seen: pyInstant(isoAgo(g.first, 3)),
      last_seen: pyInstant(isoAgo(g.last, 1)),
      share_of_failures: share(groupFailures(g)),
      categories: g.categories.map(([category, count]) => ({ category, count })),
      dominant_category: g.categories[0][0],
      trend: groupTrend(g, axis, weekly),
      top_tests: g.top.map(([fingerprint, name, count]) => ({ fingerprint, project_id: PROJECT_ID, name, count })),
    })),
    trend_grain: weekly ? 'week' : 'day',
    total_failures: total,
    no_message: {
      id: NO_MESSAGE_ID,
      failure_count: options.empty ? 0 : NO_MESSAGE.failures,
      affected_tests: options.empty ? 0 : NO_MESSAGE.tests,
      affected_runs: options.empty ? 0 : NO_MESSAGE.runs,
      share_of_failures: share(NO_MESSAGE.failures),
    },
    singletons: {
      id: SINGLETONS_ID,
      group_count: options.empty ? 0 : SINGLETONS.groups,
      failure_count: options.empty ? 0 : SINGLETONS.failures,
      share_of_failures: share(SINGLETONS.failures),
    },
    omitted: { group_count: 0, failure_count: 0, share_of_failures: share(0) },
    meta: chartMeta(days, {
      // The groups route passes no rate basis to `build_meta`.
      pass_rate_basis: null,
      definitions: {
        grain: 'execution_row',
        population: 'FAILED and BROKEN executions in scope; passed, skipped and unknown are not counted',
        label: 'the most frequent raw first line of the group, <= 160 characters, untrusted text',
      },
    }),
  }
}

function failureGroups(request: ApiRequest) {
  const include = request.url.searchParams.getAll('include')
  if (include.some((token) => token !== 'edges')) return respond(422, refusal('include_enum', 'include'))
  return scopedTo(request, failureGroupsBody(intParam(request, 'days', 30), { edges: include.includes('edges') }))
}

// ── /analytics/systemic-clusters (`routers/analytics.systemic_clusters`) ───

const SYSTEMIC_CLUSTER_SPECS: [string, string, string, string, number, number, [string, string, number][]][] = [
  [
    'sfc_001',
    '46b7fe3fb233da6b97021fc6646e24b3',
    'Payment gateway timeouts',
    'external_dependency',
    0.82,
    7,
    [
      ['fp-pay-5', 'gateway health', 7],
      ['fp-pay-6', 'gateway retry', 6],
      ['fp-top-2', 'refund webhook retried', 6],
      ['fp-top-0', 'card declined shows reason', 5],
    ],
  ],
  [
    'sfc_002',
    '9a0c3f1e2d4b5a69788766554433aa01',
    HOSTILE_NAME,
    'unknown',
    0.64,
    4,
    [
      ['fp-auth-h', HOSTILE_NAME, 4],
      ['fp-auth-c', 'constructor', 4],
      ['fp-auth-p', '__proto__', 3],
    ],
  ],
  [
    'sfc_003',
    '0f1e2d3c4b5a69788796a5b4c3d2e1f0',
    'Search index warm-up',
    'environment',
    0.55,
    3,
    [
      ['fp-search-0', 'search query 1', 3],
      ['fp-search-1', 'search query 2', 3],
    ],
  ],
]

/** Three clusters, largest first, keyed by `membership_key` (0193); one is hostile in its label and members. */
export const SYSTEMIC_CLUSTERS = SYSTEMIC_CLUSTER_SPECS.map(([clusterKey, membershipKey, label, cause, cohesion, runs, members]) => ({
  cluster_key: clusterKey,
  membership_key: membershipKey,
  label,
  cause_family: cause,
  size: members.length,
  cohesion,
  co_failure_runs: runs,
  window_days: 60,
  computed_at: pyInstant(isoAgo(0, 5)),
  members: members.map(([fingerprint, name, failureRuns]) => ({
    test_fingerprint: fingerprint,
    test_name: name,
    failure_runs: failureRuns,
  })),
}))

export const CLUSTERS_EMPTY_IS_NORMAL =
  'Most projects have no systemic clusters. An empty list means no group of tests met the co-failure cohesion bar, not that clustering failed.'

/** `{items, total, empty_is_normal, meta}`; `scope` only when a release or suite filter applied. */
export function systemicClustersBody(days: number, options: { empty?: boolean } = {}) {
  const items = options.empty ? [] : SYSTEMIC_CLUSTERS
  return { items, total: items.length, empty_is_normal: CLUSTERS_EMPTY_IS_NORMAL, meta: chartMeta(days, { pass_rate_basis: null }) }
}

function systemicClusters(request: ApiRequest) {
  if (!request.url.searchParams.get('project_id')) return respond(422, refusal('missing_parameter', 'project_id'))
  return scopedTo(request, systemicClustersBody(intParam(request, 'days', 30)))
}

// ── /analytics/test-scatter (BE4, `test_scatter_service.build_test_scatter`) ─

export interface ScatterTest {
  id: string
  label: string
  x: number
  y: number
  size: number
  n: number
}

/** Python's `statistics.median` (the mean of the two middle values for an even count). */
function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2
}

/**
 * `count` tests, a pure function of the index: p95 from 1 ms (the log floor,
 * the first test) to ~10 s on a log spread, executions 5..124, failure rate
 * over the EVALUATED executions (two tests in three never fail, so the median
 * rate is 0%), the hostile names at fixed indexes.
 */
function scatterTests(prefix: string, count: number, salt: number): ScatterTest[] {
  const named: Record<number, string> = { 3: HOSTILE_NAME, 5: 'constructor', 7: '__proto__', 9: HOSTILE_LONG_NAME }
  return Array.from({ length: count }, (_, i) => {
    const size = 5 + ((i * 13 + salt) % 120)
    const n = Math.max(1, size - (i % 4))
    const bad = (i * 7 + salt) % 3 === 0 ? (i * 17 + salt) % n : 0
    return {
      id: `fp-${prefix}-p${i}`,
      label: named[i] ?? `${prefix} test ${i + 1}`,
      x: i === 0 ? 1 : round2(10 ** (1 + ((i * 37 + salt) % 300) / 100)),
      y: round2((bad / n) * 100),
      size,
      n,
    }
  })
}

/** The Suite detail scatter (the Auth suite) and the project-wide one (Failures). */
export const SCATTER_SUITE_TESTS = scatterTests('auth', 40, 3)
export const SCATTER_PROJECT_TESTS = scatterTests('project', 90, 11)
/** Tests the server could not place, by reason (always sent, zeros included). */
export const SCATTER_EXCLUDED = { below_min_executions: 3, no_duration: 1, no_evaluated: 2 }

/** `{kind: points, x, y, size, points, medians?, excluded, meta}`; `medians` absent with no point (never 0, 0). */
export function testScatterBody(days: number, tests: ScatterTest[], options: { allExcluded?: boolean } = {}) {
  const points = options.allExcluded ? [] : tests
  return {
    kind: 'points',
    x: { key: 'p95_duration_ms', label: 'p95 duration (ms)', unit: 'ms', scale: 'log' },
    y: { key: 'failure_rate', label: 'Failure rate (%)', unit: 'percent', scale: 'linear' },
    size: { key: 'executions', label: 'Executions' },
    points,
    ...(points.length > 0 ? { medians: { x: round2(median(points.map((p) => p.x))), y: round2(median(points.map((p) => p.y))) } } : {}),
    excluded: options.allExcluded ? { below_min_executions: 7, no_duration: 2, no_evaluated: 1 } : { ...SCATTER_EXCLUDED },
    meta: chartMeta(days, {
      definitions: {
        grain: 'execution_row',
        point: 'One test (its fingerprint) with at least min_executions executions in scope.',
        x: "p95 of duration_ms (percentile_cont) over the test's executions that carry a duration, on a log axis.",
      },
    }),
  }
}

function testScatter(request: ApiRequest) {
  const q = request.url.searchParams
  if (!q.get('project_id')) return respond(422, refusal('missing_parameter', 'project_id'))
  const order = q.get('order') ?? 'failures'
  if (order !== 'failures' && order !== 'volume') return respond(422, refusal('order_enum', 'order'))
  const tests = q.getAll('suite_name').length > 0 ? SCATTER_SUITE_TESTS : SCATTER_PROJECT_TESTS
  return scopedTo(request, testScatterBody(intParam(request, 'days', 30), tests))
}

// ── chart-data for the Failures drill ladder (VIZ-602, FK5) ────────────────

/** The ladder's suites and their executions by status over the window (keys lower-cased, labels as ingested). */
export const LADDER_SUITES: { label: string; counts: StatusCounts }[] = [
  { label: 'Payments', counts: { passed: 240, failed: 150, broken: 40, skipped: 14, unknown: 0 } },
  { label: 'Search', counts: { passed: 300, failed: 70, broken: 26, skipped: 4, unknown: 0 } },
  { label: 'Auth', counts: { passed: 610, failed: 30, broken: 8, skipped: 12, unknown: 0 } },
  { label: 'Checkout', counts: { passed: 820, failed: 16, broken: 5, skipped: 9, unknown: 0 } },
  { label: HOSTILE_NAME, counts: { passed: 40, failed: 6, broken: 0, skipped: 0, unknown: 1 } },
  { label: 'Notifications', counts: { passed: 150, failed: 0, broken: 0, skipped: 2, unknown: 0 } },
]
export const LADDER_STATUSES = ['passed', 'failed', 'broken', 'skipped', 'unknown'] as const
type LadderStatus = (typeof LADDER_STATUSES)[number]
const isLadderStatus = (value: string): value is LadderStatus => (LADDER_STATUSES as readonly string[]).includes(value)

const categoryPoint = (x: string, y: number) => ({ x, y, n: y, measured: true, reason: null })

/** A category chart-data body (`x_type: category`); `x_labels` maps a key to what the axis shows. */
function categoryBody(
  days: number,
  dimensions: string[],
  series: { key: string; label: string; points: unknown[] }[],
  xLabels?: Record<string, string>,
) {
  return { kind: 'series', dimensions, x_type: 'category', series, ...(xLabels ? { x_labels: xLabels } : {}), meta: chartMeta(days) }
}

/** The tests behind one (suite, status) leaf: six per pair, the hostile names among them. */
export function ladderTests(suite: string, status: string): { fingerprint: string; name: string; count: number }[] {
  const found = LADDER_SUITES.find((x) => suiteKey(x.label) === suite)
  const total = found && isLadderStatus(status) ? found.counts[status] : 0
  if (!found || total === 0) return []
  const names = [`${found.label} ${status} check`, HOSTILE_NAME, 'constructor', '__proto__', HOSTILE_LONG_NAME, `${found.label} other check`]
  const shares = [0.4, 0.2, 0.15, 0.1, 0.1, 0.05]
  const slug = suite.replace(/[^a-z0-9]/g, '') || 'x'
  return names.map((name, i) => ({ fingerprint: `fp-${slug}-${status}-${i}`, name, count: Math.max(1, Math.floor(total * shares[i])) }))
}

/**
 * The ladder's chart-data reads (FK5.md request 3): L0 executions by suite x
 * status; one suite's statuses; one status's suites; a (suite, status) leaf's
 * tests (`top_n`). `null` when the request is none of these.
 */
function ladderChartData(request: ApiRequest) {
  const q = request.url.searchParams
  const days = intParam(request, 'days', 30)
  const metric = q.get('metric') ?? ''
  const groupBy = q.getAll('group_by').join(',')
  const suites = q.getAll('suite_name').map((name) => name.trim().toLowerCase())
  const inScope = LADDER_SUITES.filter((s) => suites.length === 0 || suites.includes(suiteKey(s.label)))
  const labels = Object.fromEntries(inScope.map((s) => [suiteKey(s.label), s.label]))
  if (metric === 'executions' && groupBy === 'suite,status') {
    const series = LADDER_STATUSES.map((status) => ({
      key: status,
      label: status,
      points: inScope.map((s) => categoryPoint(suiteKey(s.label), s.counts[status])),
    }))
    return scopedTo(request, categoryBody(days, ['suite', 'status'], series, labels))
  }
  if (metric === 'executions' && groupBy === 'status') {
    const sum = (status: LadderStatus) => inScope.reduce((total, s) => total + s.counts[status], 0)
    const series = [{ key: 'value', label: 'executions', points: LADDER_STATUSES.map((st) => categoryPoint(st, sum(st))) }]
    return scopedTo(request, categoryBody(days, ['status'], series))
  }
  if (isLadderStatus(metric) && groupBy === 'suite') {
    const series = [{ key: 'value', label: metric, points: inScope.map((s) => categoryPoint(suiteKey(s.label), s.counts[metric])) }]
    return scopedTo(request, categoryBody(days, ['suite'], series, labels))
  }
  if (isLadderStatus(metric) && groupBy === 'test' && suites.length === 1) {
    const tests = ladderTests(suites[0], metric)
    const series = [{ key: 'value', label: metric, points: tests.map((t) => categoryPoint(t.fingerprint, t.count)) }]
    return scopedTo(request, categoryBody(days, ['test'], series, Object.fromEntries(tests.map((t) => [t.fingerprint, t.name]))))
  }
  return null
}

// ── /analytics/chart-data/rows (BE4, `chart_rows_service.assemble_page`) ───

/** `RECONCILIATION`: which mark field the rows add up to, by the chart's metric. */
const ROWS_RECONCILIATION: Record<string, [string, string]> = {
  executions: ['y', 'rows'],
  passed: ['y', 'rows'],
  failed: ['y', 'rows'],
  broken: ['y', 'rows'],
  skipped: ['y', 'rows'],
  unknown: ['y', 'rows'],
  failures: ['y', 'rows'],
  pass_rate: ['n', 'rows'],
  failure_rate: ['n', 'rows'],
}

/** The rows a metric counts among some executions (`ROW_PREDICATES`). */
function rowsOf(metric: string, c: StatusCounts): number {
  if (metric === 'executions') return executionsOf(c)
  if (metric === 'failures') return c.failed + c.broken
  if (metric === 'pass_rate' || metric === 'failure_rate') return evaluatedOf(c)
  return isLadderStatus(metric) ? c[metric] : 0
}

interface FixtureCell {
  x: number
  y: number
  n: number
  counts?: StatusCounts
}

/** The cell of a matrix whose row and column keys are these, or `null`. */
function matrixCell(matrix: { x_keys: readonly string[]; y_keys: readonly string[]; cells: FixtureCell[] }, row: string, column: string) {
  const y = matrix.y_keys.indexOf(row)
  const x = matrix.x_keys.indexOf(column)
  return matrix.cells.find((cell) => cell.x === x && cell.y === y) ?? null
}

/**
 * How many executions a selection holds, from the SAME fixtures the charts
 * drew, so a panel opened from a mark reconciles with it (a heatmap cell's
 * `n`, a scatter point's `n`, a group's failures, a ladder bar's `y`).
 */
export function rowsTotal(metric: string, sel: Record<string, string>, days: number): number {
  const keys = Object.keys(sel).sort().join(',')
  const fromCell = (cell: FixtureCell | null) => (cell === null ? 0 : cell.counts ? rowsOf(metric, cell.counts) : cell.n)
  if (keys === 'day,suite') return fromCell(matrixCell(suiteDayMatrix(Math.min(days, 90)), sel.suite, sel.day))
  if (keys === 'environment,suite') return fromCell(matrixCell(suiteEnvironmentMatrix(days), sel.suite, sel.environment))
  if (keys === 'release,suite') return fromCell(matrixCell(suiteReleaseMatrix(days), sel.suite, sel.release))
  if (keys === 'error_signature') {
    const group = FAILURE_GROUP_SPECS.find((g) => g.signature === sel.error_signature)
    return group ? groupFailures(group) : 0
  }
  if (keys === 'test') {
    const point = [...SCATTER_SUITE_TESTS, ...SCATTER_PROJECT_TESTS].find((p) => p.id === sel.test)
    if (point) return metric === 'executions' ? point.size : point.n
    const row = HEATMAP_TESTS.find((t) => t.fingerprint === sel.test)
    if (row) return [...row.pattern].filter((c) => c !== '-').length
    const covered = COVERAGE_MAP_SUITES.flatMap(suiteTests).find((t) => t.fingerprint === sel.test)
    return covered?.counts ? rowsOf(metric, covered.counts) : 0
  }
  const ladder = LADDER_SUITES.find((s) => suiteKey(s.label) === sel.suite)
  if (keys === 'suite') return ladder ? rowsOf(metric, ladder.counts) : 0
  if (keys === 'status') return isLadderStatus(sel.status) ? LADDER_SUITES.reduce((sum, s) => sum + s.counts[sel.status as LadderStatus], 0) : 0
  if (keys === 'status,suite') return ladder && isLadderStatus(sel.status) ? ladder.counts[sel.status] : 0
  if (keys === 'status,test') {
    for (const s of LADDER_SUITES) {
      const test = ladderTests(suiteKey(s.label), sel.status).find((t) => t.fingerprint === sel.test)
      if (test) return test.count
    }
  }
  return 0
}

/** The statuses a metric's rows can have, in a repeating order. */
function rowStatuses(metric: string, sel: Record<string, string>): string[] {
  if (sel.status) return [sel.status]
  if (metric === 'failures') return ['failed', 'broken']
  if (metric === 'pass_rate' || metric === 'failure_rate') return ['passed', 'failed', 'passed', 'broken']
  if (isLadderStatus(metric)) return [metric]
  return ['passed', 'failed', 'skipped', 'passed', 'broken']
}

const ROW_NAMES = ['checkout total includes tax', HOSTILE_NAME, 'constructor', '__proto__', HOSTILE_LONG_NAME, 'card declined shows reason']

/** A fingerprint's test name, from whichever fixture drew it (the heatmap, the scatter, the map, the ladder). */
function testNameOf(fingerprint: string): string {
  const named =
    HEATMAP_TESTS.find((t) => t.fingerprint === fingerprint)?.name ??
    [...SCATTER_SUITE_TESTS, ...SCATTER_PROJECT_TESTS].find((p) => p.id === fingerprint)?.label ??
    COVERAGE_MAP_SUITES.flatMap(suiteTests).find((t) => t.fingerprint === fingerprint)?.name ??
    LADDER_SUITES.flatMap((s) => LADDER_STATUSES.flatMap((st) => ladderTests(suiteKey(s.label), st))).find(
      (t) => t.fingerprint === fingerprint,
    )?.name
  return named ?? fingerprint
}

/** One page of rows, newest first (`row_item`); every name channel carries the hostile names. */
export function chartRowsPage(
  metric: string,
  sel: Record<string, string>,
  days: number,
  page: number,
  size: number,
  /** The request's `suite_name` scope, when it had one (every row is then in that suite). */
  scopeSuite?: string,
) {
  const total = rowsTotal(metric, sel, days)
  const statuses = rowStatuses(metric, sel)
  const start = (page - 1) * size
  const count = Math.max(0, Math.min(size, total - start))
  const [field, measure] = ROWS_RECONCILIATION[metric] ?? ['y', 'rows']
  const suite = sel.suite ?? (scopeSuite === undefined ? undefined : suiteKey(scopeSuite))
  const suiteLabel =
    suite === undefined ? null : ([...MATRIX_SUITES, ...LADDER_SUITES].find((s) => suiteKey(s.label) === suite)?.label ?? suite)
  const testName = sel.test === undefined ? null : testNameOf(sel.test)
  const items = Array.from({ length: count }, (_, k) => {
    const i = start + k
    const status = statuses[i % statuses.length]
    const failing = status === 'failed' || status === 'broken'
    const release = RELEASES[i % 3]
    return {
      id: `88888888-8888-4888-8888-${String(i).padStart(12, '0')}`,
      test_name: testName ?? ROW_NAMES[i % ROW_NAMES.length],
      test_fingerprint: sel.test ?? `fp-row-${i % ROW_NAMES.length}`,
      suite: suiteLabel ?? (i % 4 === 3 ? null : 'Payments'),
      status,
      duration_ms: i % 5 === 4 ? null : 800 + i * 37,
      run_id: `55555555-5555-4555-8555-${String(100000000000 + (i % 8))}`,
      release: i % 3 === 2 ? null : { id: release.id, name: release.name },
      created_at: pyInstant(isoAgo(Math.floor(i / 4), 2)),
      failure_category: failing ? (i % 2 === 0 ? 'product_bug' : 'infrastructure') : null,
      error_line: failing ? (i % 3 === 0 ? HOSTILE_NAME : `AssertionError: expected ${200 + i} to equal 500`) : null,
    }
  })
  return {
    items,
    total,
    page,
    size,
    pages: Math.ceil(total / size),
    reconciliation: { mark_field: field, measure, value: total },
    meta: chartMeta(days, {
      definitions: {
        rows: 'the executions behind the mark, newest first',
        chart_grain: 'execution_row',
        order: 'test_runs.created_at DESC, test_cases.id DESC',
      },
    }),
  }
}

/** The dimensions a rows request may select by (`ROWS_DIMENSIONS`). */
const ROWS_DIMENSIONS = [
  'day',
  'week',
  'project',
  'release',
  'suite',
  'status',
  'failure_category',
  'branch',
  'environment',
  'ingestion_source',
  'test',
  'error_signature',
]

/** `GET /analytics/chart-data/rows`: each selector must be one of the chart's own dimensions (`parse_rows_request`). */
function chartRows(request: ApiRequest) {
  const q = request.url.searchParams
  const metric = q.get('metric') ?? ''
  const groupBy = q.getAll('group_by')
  if (!(metric in ROWS_RECONCILIATION)) return respond(422, refusal('metric_enum', 'metric'))
  if (groupBy.length === 0) return respond(422, refusal('missing_parameter', 'group_by'))
  if (groupBy.length > 2) return respond(422, refusal('group_by_cap', 'group_by'))
  if (groupBy.some((d) => !ROWS_DIMENSIONS.includes(d))) return respond(422, refusal('dimension_enum', 'group_by'))
  const sel: Record<string, string> = {}
  for (const [name, value] of q.entries()) {
    if (!name.startsWith('bucket_')) continue
    const dimension = name.slice('bucket_'.length)
    if (!groupBy.includes(dimension)) return respond(422, refusal('selector_not_in_group_by', name))
    if (value === '' || value === '__other__') return respond(422, refusal('bucket_value', name))
    sel[dimension] = value
  }
  if (Object.keys(sel).length === 0) return respond(422, refusal('missing_parameter', 'bucket'))
  const page = intParam(request, 'page', 1)
  const size = intParam(request, 'size', 50)
  if (page < 1) return respond(422, refusal('page_range', 'page'))
  if (size < 1 || size > 200) return respond(422, refusal('size_range', 'size'))
  const scopeSuite = q.getAll('suite_name')
  return scopedTo(request, chartRowsPage(metric, sel, intParam(request, 'days', 30), page, size, scopeSuite.length === 1 ? scopeSuite[0] : undefined))
}

/** Every Wave 3 read, answered from the fixtures above. */
export const WAVE3: ApiHandlers = [
  [HEATMAP_PATH, heatmap],
  [COVERAGE_MAP_PATH, coverageMap],
  [FAILURE_GROUPS_PATH, failureGroups],
  [SYSTEMIC_CLUSTERS_PATH, systemicClusters],
  [TEST_SCATTER_PATH, testScatter],
  [CHART_ROWS_PATH, chartRows],
]

/** /coverage with the catalogue: + the coverage map and the environment / release heatmaps (and their rows). */
export const COVERAGE_ON: ApiHandlers = [...RELEASES_LIST, ...WAVE3, ...COVERAGE]

/**
 * /failures with the catalogue: + failure groups, clusters, the ladder's chart-data, the project scatter, rows.
 * W36 STRAT-03: the clusters' epic status answers the product default (opted out), so the tab draws no epic action.
 */
export const FAILURES_ON: ApiHandlers = [...RELEASES_LIST, ...CHART_DATA, ...WAVE3, ...FAILURES, ...CLUSTER_EPICS_OFF]

/** A request with only a query (and the project), to build a fixture body outside a route. */
function fixtureRequest(query: string): ApiRequest {
  const url = new URL(`http://127.0.0.1/fixture?${query}&project_id=${PROJECT_ID}`)
  return { url, path: url.pathname, method: 'GET', route: undefined as never }
}

export interface FixtureBody {
  name: string
  body: Record<string, unknown>
  /** `chart`: C3 + C2 (the catalogue's sources); `rows` / `clusters`: C2 `meta` beside the route's own list. */
  kind: 'chart' | 'rows' | 'clusters'
}

/** Every body the Wave 3 specs draw, built by the handlers' own builders, for the contract check. */
export function wave3Bodies(): FixtureBody[] {
  const chart = (name: string, body: unknown): FixtureBody => ({ name, body: body as Record<string, unknown>, kind: 'chart' })
  const ladder = (query: string) => ladderChartData(fixtureRequest(query))
  return [
    chart('heatmap suite_day 14 d', suiteDayMatrix(14)),
    chart('heatmap suite_day 30 d', suiteDayMatrix(30)),
    chart('heatmap suite_day 90 d', suiteDayMatrix(90)),
    chart('heatmap suite_environment', suiteEnvironmentMatrix(30)),
    chart('heatmap suite_release', suiteReleaseMatrix(30)),
    chart('heatmap test_run', testRunMatrix(30)),
    chart('coverage-map depth 1', coverageMapLevel(30, 1, null, null)),
    ...COVERAGE_MAP_SUITES.map((s) => chart(`coverage-map depth 2 ${s.label}`, coverageMapLevel(30, 2, suiteKey(s.label), null))),
    ...COVERAGE_MAP_SUITES.flatMap((s) =>
      s.classes.map((c) => chart(`coverage-map depth 3 ${s.label} / ${c.key}`, coverageMapLevel(30, 3, suiteKey(s.label), c.key))),
    ),
    chart('coverage-map unknown suite (no children)', coverageMapLevel(30, 2, 'no such suite', null)),
    chart('failure-groups', failureGroupsBody(30)),
    chart('failure-groups include=edges', failureGroupsBody(30, { edges: true })),
    chart('failure-groups 120 d (weekly trend)', failureGroupsBody(120, { edges: true })),
    chart('failure-groups empty', failureGroupsBody(30, { empty: true })),
    chart('test-scatter suite', testScatterBody(30, SCATTER_SUITE_TESTS)),
    chart('test-scatter project', testScatterBody(30, SCATTER_PROJECT_TESTS)),
    chart('test-scatter all excluded', testScatterBody(30, SCATTER_SUITE_TESTS, { allExcluded: true })),
    chart('ladder L0', ladder('metric=executions&group_by=suite&group_by=status&days=30')),
    chart('ladder suite', ladder('metric=executions&group_by=status&suite_name=payments&days=30')),
    chart('ladder status', ladder('metric=failed&group_by=suite&days=30')),
    chart('ladder leaf', ladder('metric=failed&group_by=test&top_n=20&suite_name=payments&days=30')),
    chart('chart-data suites (wire)', onTheWire(suiteSeries(14))),
    chart('chart-data p95 (wire)', onTheWire(durationSeries(14, 'duration_p95'))),
    chart('chart-data releases (wire)', onTheWire(releaseSeries(90, [RELEASE_ID.current, RELEASE_ID.hostile]))),
    { name: 'systemic-clusters', body: systemicClustersBody(30), kind: 'clusters' },
    { name: 'systemic-clusters empty', body: systemicClustersBody(30, { empty: true }), kind: 'clusters' },
    { name: 'rows heatmap cell', body: chartRowsPage('executions', { suite: 'payments', day: daysAgo(1) }, 14, 1, 50), kind: 'rows' },
    { name: 'rows group', body: chartRowsPage('failures', { error_signature: FAILURE_GROUP_SPECS[0].signature }, 30, 1, 50), kind: 'rows' },
    { name: 'rows point', body: chartRowsPage('failure_rate', { test: SCATTER_SUITE_TESTS[3].id }, 30, 1, 50), kind: 'rows' },
    { name: 'rows page 2', body: chartRowsPage('executions', { suite: 'auth' }, 30, 2, 50), kind: 'rows' },
    { name: 'rows empty', body: chartRowsPage('executions', { suite: 'no such suite', day: daysAgo(1) }, 14, 1, 50), kind: 'rows' },
  ]
}

// ── Execution metrics (EXEC-03/04b): Trends › Execution time, Suite execution time ──

export const EXECUTION_METRICS_PATH = '/api/v1/analytics/execution-metrics'
export const SUITE_HISTORY_PATH = '/api/v1/analytics/execution/suite-history'

/** The suites of the execution table, the hostile one with no wall clock in either window. */
const EXECUTION_SUITES: { name: string; wall: number | null; summed: number; prev: number | null }[] = [
  { name: 'Checkout', wall: 312_000, summed: 640_000, prev: 280_000 },
  { name: 'Payments', wall: 251_000, summed: 498_000, prev: 140_000 },
  { name: 'Auth', wall: 96_000, summed: 211_000, prev: 101_000 },
  { name: HOSTILE_NAME, wall: null, summed: 48_000, prev: null },
]

/** The 15 fixed buckets' lower edges (EXEC-03 contract §3, `duration_histogram`); the last is open-ended. */
const HISTOGRAM_EDGES = [0, 10, 25, 50, 100, 250, 500, 1_000, 2_500, 5_000, 10_000, 30_000, 60_000, 300_000]
const HISTOGRAM_COUNTS = [12, 30, 64, 120, 210, 260, 190, 140, 70, 34, 12, 4, 2, 1]

const percentiles = (n: number, p50: number | null, p95: number | null) => ({
  n: p50 === null ? 0 : n,
  p50_ms: p50,
  p95_ms: p95,
  measured: p50 !== null,
  reason: p50 === null ? 'no execution in the window reported a wall clock' : null,
})
const changePct = (current: number | null, previous: number | null) =>
  current === null || previous === null ? null : Math.round(((current - previous) / previous) * 1000) / 10

/**
 * `GET /analytics/execution-metrics`: every UTC day of the request's window
 * (oldest first; every 6th day without a run, every 5th with runs that
 * reported no wall clock), the four suites above with their change against
 * the previous window, one suite regression (Payments, wall clock, main), the
 * test regressions not measured (no baseline of 10 samples), the 20 slowest
 * tests with one 40 s outlier, and the fixed-bucket histogram. Another
 * project's id answers the denied shape.
 */
export function executionMetrics(request: ApiRequest) {
  const days = intParam(request, 'days', 30)
  const suites = request.url.searchParams.getAll('suite_name')
  const denied = request.url.searchParams.get('project_id') !== PROJECT_ID
  const points = []
  for (let n = days - 1; n >= 0; n--) {
    const runs = n % 6 === 5 ? 0 : 1 + (n % 3)
    const wallKnown = runs > 0 && n % 5 !== 4
    const summed = runs > 0 ? runs * (210_000 + ((n * 37_000) % 90_000)) : null
    points.push({
      day: daysAgo(n),
      runs,
      wall_clock_ms: wallKnown && summed !== null ? Math.round(summed / 1.9) : null,
      wall_runs: wallKnown ? runs : 0,
      summed_ms: summed,
      summed_runs: runs,
    })
  }
  const sum = (key: 'wall_clock_ms' | 'summed_ms') => points.reduce((total, p) => total + (p[key] ?? 0), 0)
  const runsTotal = points.reduce((total, p) => total + p.runs, 0)
  const wallRuns = points.reduce((total, p) => total + p.wall_runs, 0)
  const wallTotal = sum('wall_clock_ms')
  const summedOfWallRuns = points.reduce((total, p) => total + (p.wall_clock_ms !== null ? (p.summed_ms ?? 0) : 0), 0)
  const base = {
    project_id: denied ? null : PROJECT_ID,
    days,
    branch: request.url.searchParams.get('branch'),
    window_start: `${daysAgo(days - 1)}T00:00:00+00:00`,
    window_end: NOW.toISOString(),
    previous_window_start: `${daysAgo(2 * days - 1)}T00:00:00+00:00`,
    meta: { scope: { project_ids: denied ? [] : [PROJECT_ID] }, measured: !denied },
  }
  if (denied) {
    return {
      ...base,
      measured: false,
      reason: 'you cannot read this project',
      totals: { runs: 0, wall_clock_ms: null, wall_runs: 0, summed_ms: null, summed_runs: 0, parallelism: null },
      per_day: { grain: 'run', points: [] },
      suites: { limit: 50, total: 0, truncated: false, items: [] },
      regressions: {
        rule: {},
        suites: { measured: false, reason: 'you cannot read this project', evaluated: 0, considered: 0, total: 0, items: [] },
        tests: { measured: false, reason: 'you cannot read this project', considered: 0, total: 0, items: [] },
      },
      slowest_tests: { limit: 20, measured: false, reason: 'you cannot read this project', items: [] },
      duration_histogram: { measured: false, reason: 'you cannot read this project', n: 0, buckets: [], p50_ms: null, p95_ms: null },
    }
  }
  const shown = suites.length > 0 ? EXECUTION_SUITES.filter((s) => suites.some((name) => name.toLowerCase() === s.name.toLowerCase())) : EXECUTION_SUITES
  return {
    ...base,
    measured: true,
    reason: null,
    totals: {
      runs: runsTotal,
      wall_clock_ms: wallRuns > 0 ? wallTotal : null,
      wall_runs: wallRuns,
      summed_ms: sum('summed_ms'),
      summed_runs: runsTotal,
      parallelism: wallTotal > 0 ? round2(summedOfWallRuns / wallTotal) : null,
    },
    per_day: { grain: suites.length > 0 ? 'suite' : 'run', points },
    suites: {
      limit: 50,
      total: shown.length,
      truncated: false,
      items: shown.map((s) => ({
        suite_key: suiteKey(s.name),
        suite_name: s.name,
        current: {
          runs: 12,
          wall: percentiles(12, s.wall, s.wall === null ? null : Math.round(s.wall * 1.25)),
          summed: percentiles(12, s.summed, Math.round(s.summed * 1.2)),
        },
        previous: {
          runs: 11,
          wall: percentiles(11, s.prev, s.prev === null ? null : Math.round(s.prev * 1.2)),
          summed: percentiles(11, s.summed, Math.round(s.summed * 1.2)),
        },
        wall_p50_change_pct: changePct(s.wall, s.prev),
        wall_p95_change_pct: s.wall === null || s.prev === null ? null : changePct(s.wall * 1.25, s.prev * 1.2),
        summed_p50_change_pct: 0,
        summed_p95_change_pct: null,
      })),
    },
    regressions: {
      rule: { recent_runs: 5, baseline_runs: 20, min_baseline_runs: 10, ratio: 1.5, same_branch: true, test_min_samples: 10, test_ratio: 1.5 },
      suites: {
        measured: true,
        reason: null,
        evaluated: 3,
        considered: 4,
        total: 1,
        items: [
          {
            suite_key: 'payments',
            suite_name: 'Payments',
            branch: 'main',
            metric: 'wall',
            ratio: 1.79,
            recent_median_ms: 251_000,
            baseline_median_ms: 140_000,
            recent_runs: 5,
            baseline_runs: 20,
            observed_ms: 262_000,
            was_slow_before: false,
            latest_run_id: runs()[3].id,
            latest_run_at: runs()[3].created_at,
          },
        ],
      },
      tests: {
        measured: false,
        reason: 'no test in this project has a duration baseline of at least 10 samples yet',
        considered: 0,
        total: 0,
        items: [],
      },
    },
    slowest_tests: {
      limit: 20,
      measured: true,
      reason: null,
      items: [
        { test_fingerprint: 'fp-exec-outlier', test_name: 'nightly ledger export', suite_name: 'Payments', n: 4, p50_ms: 38_000, p95_ms: 40_000, max_ms: 40_400 },
        ...Array.from({ length: 19 }, (_, i) => ({
          test_fingerprint: `fp-exec-${i}`,
          test_name: i === 4 ? HOSTILE_NAME : `checkout step ${String(i + 1).padStart(2, '0')}`,
          suite_name: i % 2 === 0 ? 'Checkout' : 'Auth',
          n: 12 + i,
          p50_ms: 1_200 - i * 30,
          p95_ms: 2_600 - i * 80,
          max_ms: 2_900 - i * 80,
        })),
      ],
    },
    duration_histogram: {
      measured: true,
      reason: null,
      n: HISTOGRAM_COUNTS.reduce((total, count) => total + count, 0),
      buckets: HISTOGRAM_EDGES.map((lower, i) => ({
        lower_ms: lower,
        upper_ms: i + 1 < HISTOGRAM_EDGES.length ? HISTOGRAM_EDGES[i + 1] : null,
        count: HISTOGRAM_COUNTS[i],
      })),
      p50_ms: 240,
      p95_ms: 3_100,
    },
  }
}

/**
 * `GET /analytics/execution/suite-history` for the suite page's suite: one
 * execution per recent run of `suiteDetail()` (the Runs tab joins on those
 * ids), OLDEST FIRST, the third one from a report without timestamps (no wall
 * clock); the window's p50 / p95 over all of them.
 */
export function suiteExecutionHistory(request: ApiRequest) {
  const name = request.url.searchParams.get('suite_name') ?? ''
  const limit = intParam(request, 'limit', 100)
  const recent = suiteDetail().recent_runs
  const all = [...recent].reverse().map((run, i) => {
    const summed = 200_000 + ((i * 41_000) % 60_000)
    const wall = i === 2 ? null : Math.round(summed / (1.7 + (i % 3) * 0.2))
    return {
      run_id: run.test_run_id,
      build_number: run.build_number,
      run_created_at: run.run_date,
      branch: 'main',
      run_status: run.failed > 0 ? 'FAILED' : 'PASSED',
      source: wall === null ? 'derived_sum' : 'derived',
      wall_ms: wall,
      summed_ms: summed,
      parallelism: wall === null ? null : round2(summed / wall),
      started_at: wall === null ? null : run.run_date,
      finished_at: wall === null ? null : new Date(Date.parse(run.run_date) + wall).toISOString(),
      test_count: run.passed + run.failed + run.skipped,
      timed_count: wall === null ? 0 : run.passed + run.failed + run.skipped,
      passed: run.passed,
      failed: run.failed,
      broken: 0,
      skipped: run.skipped,
      unknown: 0,
    }
  })
  const points = all.slice(-limit)
  const known = (key: 'wall_ms' | 'summed_ms') => all.map((p) => p[key]).filter((v): v is number => v !== null).sort((a, b) => a - b)
  const stats = (values: number[]) => ({
    n: values.length,
    p50_ms: values.length ? values[Math.ceil(values.length * 0.5) - 1] : null,
    p95_ms: values.length ? values[Math.ceil(values.length * 0.95) - 1] : null,
    measured: values.length > 0,
    reason: values.length ? null : 'no execution of this suite in the window reported one',
  })
  return {
    project_id: PROJECT_ID,
    suite_name: name.toLowerCase() === SUITE.toLowerCase() ? SUITE : name,
    suite_key: name.trim().toLowerCase(),
    branch: null,
    days: intParam(request, 'days', 90),
    limit,
    total: all.length,
    truncated: all.length > points.length,
    measured: all.length > 0,
    reason: all.length > 0 ? null : 'no execution of this suite in the window',
    points,
    stats: { wall: stats(known('wall_ms')), summed: stats(known('summed_ms')), parallelism_p50: 1.9 },
    meta: { scope: { project_ids: [PROJECT_ID] }, measured: true },
  }
}

/** The two execution reads (Trends › Execution time; the suite page's Charts and Runs tabs). */
export const EXECUTION: ApiHandlers = [
  [EXECUTION_METRICS_PATH, executionMetrics],
  [SUITE_HISTORY_PATH, suiteExecutionHistory],
]

/**
 * /trends with the catalogue: + chart-data (suites, p50, p95); the probe is a
 * `/runs` read. Wave 3: the suite x day heatmap asks
 * `/analytics/heatmap?kind=suite_day` itself (and a cell's rows). EXEC-04b:
 * the Execution time tab's execution metrics.
 */
export const TRENDS_ON: ApiHandlers = [...RELEASES_LIST, ...CHART_DATA, ...WAVE3, ...EXECUTION, ...TRENDS]

/**
 * /coverage/suite with the catalogue: no new request (the overlays read the
 * page's points). Wave 3: the test x run heatmap, the scatter, their rows,
 * and the sections' unfiltered "ever had a run?" probe (`/runs?page=1&size=1&days=0`).
 * EXEC-04b: "Suite execution time" and the Runs tab's wall clock.
 */
export const SUITE_DETAIL_ON: ApiHandlers = [...RELEASES_LIST, ...WAVE3, ...EXECUTION, ...RUNS, ...SUITE_DETAIL]

/** The two Object members the hostile fixtures use as names (`constructor`, `__proto__`). */
export const OBJECT_MEMBER_NAMES: readonly string[] = ['constructor', '__proto__']

/**
 * `handlers` with every matrix row and tree node NAMED like an Object member
 * left out of the answer. For the specs that test something other than
 * hostile names (axe, the visual regions): a canvas label `__proto__`
 * pollutes `Object.prototype` through zrender's text cache (B0.md), and a
 * polluted page breaks axe itself; the hostile specs keep the names and
 * assert the pollution away.
 */
export function withoutObjectMemberLabels(handlers: ApiHandlers): ApiHandlers {
  const drop = (label: unknown) => typeof label === 'string' && OBJECT_MEMBER_NAMES.includes(label)
  const clean = (answer: unknown): unknown => {
    if (!answer || typeof answer !== 'object' || Array.isArray(answer)) return answer
    const body = answer as Record<string, unknown>
    if (body.kind === 'matrix' && Array.isArray(body.y_labels)) {
      const labels = body.y_labels as string[]
      const keep = labels.map((label, y) => (drop(label) ? -1 : y)).filter((y) => y >= 0)
      const index = new Map(keep.map((y, i) => [y, i]))
      const cells = (body.cells as { y: number }[]).filter((c) => index.has(c.y)).map((c) => ({ ...c, y: index.get(c.y) }))
      return {
        ...body,
        y_labels: keep.map((y) => labels[y]),
        y_keys: keep.map((y) => (body.y_keys as string[])[y]),
        cells,
      }
    }
    if (body.kind === 'tree' && Array.isArray(body.nodes)) {
      const nodes = body.nodes as { parent_id: string | null; label: string }[]
      return { ...body, nodes: nodes.filter((node) => node.parent_id === null || !drop(node.label)) }
    }
    return answer
  }
  return handlers.map(([matcher, handler, method]) => {
    const wrapped: ApiHandler = (request) => {
      const answer = handler(request)
      return answer instanceof Promise ? answer.then(clean) : clean(answer)
    }
    return method ? ([matcher, wrapped, method] as const) : ([matcher, wrapped] as const)
  })
}
