/**
 * The hermetic answers of the pages P4 and P5 rebuilt whose fixtures lived
 * inside their own fold specs: Flaky tests, the Inbox, a test case, Test
 * cases, Pipeline runs (`/agents`), the release gate's stored blockers and
 * Releases. Moved here VERBATIM (UX
 * redesign P6) so the fold budget (`tests/ci-e2e/fold-budget.spec.ts`) opens
 * each page on the same answers as its own spec: a spec cannot import another
 * spec. Not a spec file.
 *
 * Every factory returns fresh state per call, as each spec's did: a proposal,
 * a decision or a trigger made in one test never leaks into the next.
 */
import { respond, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { daysAgo, isoAgo, LAYOUT, NOW, PROJECT_ID, RUN_ID, USER } from './fixtures'
import { RUN, RUN_PAGE } from './fixtures-run'

const P = PROJECT_ID

// ── Flaky tests (`/flaky`, from `fold-flaky.spec.ts`) ──────────────────────

const RECOMMENDATIONS = ['QUARANTINE', 'INVESTIGATE', 'MONITOR', 'INVESTIGATE', 'QUARANTINE', 'MONITOR'] as const

/** `flaky_score_service.DEFAULT_WEIGHTS`, in `flaky_score_brief.COMPONENT_ORDER`. */
const SCORE_WEIGHTS = [
  ['result_volatility', 0.45],
  ['retry_rate', 0.25],
  ['environment_instability', 0.2],
  ['duration_variance', 0.1],
] as const

/** A `FlakyScoreBrief` (W09 FLK-03, contract §1.2) that the nightly sweep scored: its weighted mean IS `score`. */
function scoredBrief(score: number, confidence: 'low' | 'medium' | 'high', observations: number, values: readonly [number, number, number, number]) {
  return {
    status: 'scored',
    score,
    confidence,
    observations,
    min_observations: 5,
    window_days: 30,
    computed_at: isoAgo(0, 10),
    components: SCORE_WEIGHTS.map(([name, weight], k) => ({ name, value: values[k], weight })),
  }
}

/** Below the evidence floor (no `flaky_score` row: fewer than 5 executions in 30 days), or not swept yet. */
const unscoredBrief = (status: 'insufficient' | 'pending', observations: number) => ({
  status,
  score: null,
  confidence: 'none',
  observations,
  min_observations: 5,
  window_days: 30,
  computed_at: null,
  components: [],
})

/**
 * W09 FLK-03: each detected test's four-signal score, by row. Six scored, with distinct scores in all three
 * bands and the highest (fp-02) NOT first in the server's (impact) order, so "Sort › Flakiness score" moves
 * rows; three below the floor (3, 4 and 2 observations); two the sweep has not scored; one whose
 * enrichment failed (`null`, "—"). Each score is its components' weighted mean, to the cent.
 */
export const FLAKY_SCORES = [
  scoredBrief(0.46, 'medium', 14, [0.6, 0.4, 0.3, 0.3]),
  unscoredBrief('insufficient', 3),
  scoredBrief(0.81, 'high', 23, [0.8, 0.8, 0.9, 0.7]),
  unscoredBrief('pending', 9),
  scoredBrief(0.62, 'medium', 12, [0.7, 0.6, 0.55, 0.45]),
  unscoredBrief('insufficient', 4),
  scoredBrief(0.27, 'low', 7, [0.2, 0.4, 0.3, 0.2]),
  null,
  scoredBrief(0.73, 'high', 28, [0.8, 0.6, 0.7, 0.8]),
  unscoredBrief('insufficient', 2),
  scoredBrief(0.35, 'low', 6, [0.4, 0.2, 0.4, 0.4]),
  unscoredBrief('pending', 12),
]

/** Twelve flaky tests, the first three recommended for quarantine or investigation. */
const ENTRIES = Array.from({ length: 12 }, (_, i) => ({
  test_fingerprint: `fp-${String(i).padStart(2, '0')}`,
  test_name: `test_checkout_flow_${i}`,
  suite_name: i % 2 === 0 ? 'Checkout' : 'Payments',
  failure_rate: 0.6 - i * 0.04,
  total_runs: 30,
  failed_runs: 18 - i,
  flaky_since: isoAgo(20 - i),
  last_failure_at: isoAgo(i % 3),
  quarantine_recommendation: RECOMMENDATIONS[i % RECOMMENDATIONS.length],
  stabilization_actions: ['Wait for the network to settle before asserting'],
  impact_score: 90 - i * 5,
  status_history: ['PASSED', 'FAILED', 'PASSED', 'FAILED', 'PASSED', 'PASSED', 'FAILED', 'PASSED'],
  flaky_confidence_low: 0.4,
  flaky_confidence_high: 0.7,
  flaky_likely_cause: i === 0 ? 'Timing: a wait races the response' : null,
  flaky_score: FLAKY_SCORES[i],
}))

const COACH = { project_id: P, total_flaky: 9, quarantine_candidates: 4, entries: ENTRIES }

/** W09 FLK-02: `GET /projects/{p}/quarantine/policy` for a project with no row (the code defaults, `is_default`). */
export const DEFAULT_QUARANTINE_POLICY = {
  project_id: P,
  sla_days: 14,
  auto_create_defect: false,
  auto_promote: false,
  promote_after_passes: 20,
  detection_flip_rate_threshold: 0.2,
  detection_min_runs: 10,
  max_active_quarantined: 8,
  is_default: true,
}

function quarantineRow(i: number, status: string, fingerprint = `fp-q${i}`) {
  return {
    id: `00000000-0000-4000-8000-0000000003${String(i).padStart(2, '0')}`,
    project_id: P,
    test_fingerprint: fingerprint,
    test_name: `test_quarantine_${i}`,
    suite_name: 'Checkout',
    status,
    detection_method: 'flip_rate',
    flip_rate: 0.3,
    flip_window_size: 10,
    pass_count: 7,
    fail_count: 3,
    detected_at: isoAgo(6),
    last_failure_at: isoAgo(1),
    proposed_at: isoAgo(5),
    approved_at: null,
    approved_by_user_id: null,
    rejected_at: null,
    rejected_by_user_id: null,
    quarantine_start: null,
    quarantine_expires_at: null,
    quarantine_duration_days: 14,
    recheck_at: null,
    rationale: null,
    reviewer_notes: status === 'REJECTED' ? 'Real regression, not a flake' : null,
    owner_user_id: null,
    owner_name: 'QA Lead',
    defect_id: null,
    defect_jira_key: null,
    defect_jira_url: null,
    defect_external_status: null,
    defect_external_status_conflict: false,
    sla_days: null,
    stale_at: null,
    stale: false,
    consecutive_passes: 0,
    ready_to_promote: false,
    created_at: isoAgo(6),
    updated_at: isoAgo(1),
  }
}

/** The first detected test already has a live proposal; one more is quarantined; two are settled. */
const LIVE = [
  quarantineRow(1, 'PROPOSED', 'fp-00'),
  quarantineRow(2, 'PROPOSED'),
  quarantineRow(3, 'QUARANTINED'),
]
const SETTLED = [quarantineRow(4, 'RELEASED'), quarantineRow(5, 'REJECTED')]

const FLAKY_STATS = {
  detected: 0,
  proposed: 2,
  approved: 0,
  quarantined: 1,
  recheck_scheduled: 0,
  re_quarantined: 0,
  released: 1,
  rejected: 1,
  expired: 0,
  total_live: 3,
}

/**
 * Fresh state per test: a proposal made in one test never leaks into the
 * next. `proposals` records every POST /quarantine body; `policyWrites`
 * every PUT of the quarantine policy (W09 FLK-02), whose body the policy
 * GET then answers (`is_default: false`), as the server does.
 */
export function flakyHandlers(proposals: unknown[] = [], policyWrites: unknown[] = []): ApiHandlers {
  const live = [...LIVE]
  let policy: Record<string, unknown> = { ...DEFAULT_QUARANTINE_POLICY }
  return [
    ...LAYOUT,
    [`/api/v1/projects/${P}/flaky-coach`, () => COACH],
    // W09 FLK-02: the Quarantined and Policy tabs read the project's policy (never Detected / Proposed / History).
    [`/api/v1/projects/${P}/quarantine/policy`, () => policy],
    [
      `/api/v1/projects/${P}/quarantine/policy`,
      ({ route }) => {
        const body = route.request().postDataJSON() as Record<string, unknown>
        policyWrites.push(body)
        policy = { ...body, project_id: P, is_default: false }
        return policy
      },
      'PUT',
    ],
    ['/api/v1/quarantine/stats', () => ({ ...FLAKY_STATS, proposed: live.filter((r) => r.status === 'PROPOSED').length })],
    [
      '/api/v1/quarantine',
      ({ url }) => (url.searchParams.get('live_only') === 'true' ? live : [...live, ...SETTLED]),
    ],
    [
      '/api/v1/quarantine',
      ({ route }) => {
        const body = route.request().postDataJSON() as { test_fingerprint: string; test_name: string }
        proposals.push(body)
        const row = { ...quarantineRow(9, 'PROPOSED', body.test_fingerprint), test_name: body.test_name }
        live.push(row)
        return row
      },
      'POST',
    ],
  ]
}

// ── The Inbox (`/my-failures`, from `fold-inbox.spec.ts`) ──────────────────

/** 25 of 40 open failures (two pages), the inbox's page size. */
const ASSIGNED_FAILURES = Array.from({ length: 25 }, (_, i) => ({
  id: `00000000-0000-4000-8000-0000000004${String(i).padStart(2, '0')}`,
  test_name: `test_checkout_step_${i}`,
  suite_name: i % 2 === 0 ? 'Checkout' : 'Payments',
  class_name: null,
  status: i % 4 === 0 ? 'BROKEN' : 'FAILED',
  severity: ['critical', 'major', 'minor', null][i % 4],
  failure_category: null,
  error_message: `AssertionError: expected 200 but got 50${i % 10}`,
  duration_ms: 1200,
  created_at: isoAgo(0, i + 1),
  test_run_id: `00000000-0000-4000-8000-0000000005${String(i % 5).padStart(2, '0')}`,
  build_number: `${100 + i}`,
  run_seq: 40 - (i % 5),
  project_id: P,
  project_name: 'Checkout',
  navigation_url: `/runs/00000000-0000-4000-8000-0000000005${String(i % 5).padStart(2, '0')}/tests/f${i}`,
  failure_count: (i % 6) + 1,
  last_failure_step: i % 3 === 0 ? 'Click "Pay"' : null,
  assignment_reason: i === 1 ? 'via CODEOWNERS: src/checkout/**' : null,
}))

const ASSIGNED = { items: ASSIGNED_FAILURES, total: 40, page: 1, size: 25, pages: 2, unresolved_total: 40 }

const REVIEW_ID = '00000000-0000-4000-8000-000000000601'

function review(state: string) {
  return {
    id: REVIEW_ID,
    project_id: P,
    kind: 'report',
    subject_type: 'pipeline_run',
    subject_id: 'pipeline-1',
    pipeline_run_id: 'pipeline-1',
    test_run_id: '00000000-0000-4000-8000-000000000500',
    workflow_type: 'deep',
    state,
    reviewed: state !== 'pending_review',
    reviewed_at: state === 'pending_review' ? null : isoAgo(0),
    reason_code: null,
    notes: null,
    evidence_bundle_sha256: null,
    superseded_by: null,
    created_at: isoAgo(1),
    requires_human_review: true,
    ai_disclaimer: 'AI-generated content. Verify before acting.',
    ai_disclaimer_version: '2026-09-12.v1',
  }
}

function proposal(i: number, status: string) {
  return {
    id: `00000000-0000-4000-8000-0000000007${String(i).padStart(2, '0')}`,
    project_id: P,
    test_fingerprint: `fp-q${i}`,
    test_name: `test_quarantine_${i}`,
    suite_name: 'Checkout',
    status,
    detection_method: 'flip_rate',
    flip_rate: 0.3,
    flip_window_size: 10,
    pass_count: 7,
    fail_count: 3,
    detected_at: isoAgo(6),
    last_failure_at: isoAgo(1),
    proposed_at: isoAgo(5),
    approved_at: null,
    approved_by_user_id: null,
    rejected_at: null,
    rejected_by_user_id: null,
    quarantine_start: null,
    quarantine_expires_at: null,
    quarantine_duration_days: 14,
    recheck_at: null,
    rationale: null,
    reviewer_notes: null,
    owner_user_id: null,
    owner_name: 'QA Lead',
    defect_id: null,
    defect_jira_key: null,
    defect_jira_url: null,
    defect_external_status: null,
    defect_external_status_conflict: false,
    sla_days: null,
    stale_at: null,
    stale: false,
    consecutive_passes: 0,
    ready_to_promote: false,
    created_at: isoAgo(6),
    updated_at: isoAgo(1),
  }
}

function approvalCase(id: string, status: string) {
  return {
    id,
    project_id: P,
    title: `Checkout case ${id}`,
    test_type: 'functional',
    priority: 'high',
    severity: 'major',
    test_suite_id: null,
    status,
    version: 1,
    is_automated: false,
    automation_status: 'manual',
    ai_generated: false,
    created_at: isoAgo(3),
    updated_at: isoAgo(2),
  }
}

const INBOX_STATS = {
  detected: 0, proposed: 2, approved: 0, quarantined: 1, recheck_scheduled: 0,
  re_quarantined: 0, released: 0, rejected: 0, expired: 0, total_live: 3,
}

/** W06 DEF-06: the one promoted defect waiting for a QA lead (Inbox › Approvals › Defects). */
export const PENDING_DEFECT_ID = '00000000-0000-4000-8000-000000000801'
export const PENDING_DEFECT_TITLE = 'Card retry charges the customer twice'
/** The run the defect was promoted from (`Open run`). */
export const PENDING_DEFECT_RUN_ID = '00000000-0000-4000-8000-000000000500'

/** `PendingDefectItem` (W06 contract §1.4): a HIGH promotion that names a Jira project, so approving it files there. */
function pendingDefect() {
  return {
    defect_id: PENDING_DEFECT_ID,
    project_id: P,
    title: PENDING_DEFECT_TITLE,
    severity: 'HIGH',
    component: 'payments-api',
    owner_team: 'payments-team',
    created_at: isoAgo(2),
    policy_reasons: ['Jira ticket creation requires human approval', 'Severity HIGH requires human review'],
    jira_project_key: 'QA',
    run_id: PENDING_DEFECT_RUN_ID,
    cluster_id: 'cluster-card-retry',
    ai_confidence_score: 74,
  }
}

/** One write the inbox answered: `METHOD path` and its JSON body. */
export interface InboxWrite {
  line: string
  body: unknown
}

/** W15 AGT-01: one agent-action row (`AgentActionRead`); `id` and `status` at least. */
export type AgentActionFixtureRow = Record<string, unknown> & { id: string; status: string }

export interface InboxOptions {
  /** The agent-action queue's rows for `P`. Default NONE: every composing spec keeps its counts and inventory. */
  agentActions?: readonly AgentActionFixtureRow[]
}

const AGENT_ACTION_DECIDED = ['approved', 'executing', 'executed', 'failed', 'rejected', 'rolled_back']
const AGENT_ACTION_REASONS = ['wrong_category', 'unsupported_claim', 'missing_evidence', 'contradiction', 'stale_data', 'other']
const refuse = (status: number, code: string, message: string) => respond(status, { detail: { code, message } })
const at = (row: AgentActionFixtureRow, key: string) => String(row[key] ?? row.created_at ?? '')

/** `GET /projects/<P>/agent-actions`: the view's rows (pending oldest first, decided newest first), `total` = the COUNT. */
function agentActionsPage(rows: AgentActionFixtureRow[], url: URL) {
  const view = url.searchParams.get('view')
  const runId = url.searchParams.get('test_run_id')
  let items = rows.filter((row) => (runId ? row.test_run_id === runId : true))
  if (view === 'pending') {
    items = items.filter((row) => row.status === 'pending_review').sort((a, b) => at(a, 'created_at').localeCompare(at(b, 'created_at')))
  } else if (view === 'decided') {
    items = items.filter((row) => AGENT_ACTION_DECIDED.includes(row.status))
      .sort((a, b) => at(b, 'execution_completed_at').localeCompare(at(a, 'execution_completed_at')))
  }
  const page = items.slice(0, Number(url.searchParams.get('limit') ?? 50))
  return { items: page, count: page.length, total: items.length }
}

/** `PATCH /projects/<P>/agent-actions/<id>`: the server's order of checks, its `{ code, message }` refusals. */
function decideAgentActionRow(rows: AgentActionFixtureRow[], id: string, body: Record<string, unknown> | null) {
  const row = rows.find((candidate) => candidate.id === id)
  const status = body?.status
  const reason = body?.reason_code
  if (status === 'rejected' && !AGENT_ACTION_REASONS.includes(String(reason))) {
    return refuse(422, 'reason_code_required', `A rejection needs a reason_code: ${AGENT_ACTION_REASONS.join(', ')}.`)
  }
  if (status !== 'rejected' && reason != null) return refuse(422, 'reason_code_on_reject_only', 'reason_code applies to a rejection only.')
  if (!row) return refuse(404, 'action_not_found', 'Agent action not found.')
  const name = USER.full_name
  const decided = { approved_by: USER.id, approved_by_name: name, approved_at: NOW.toISOString(), approvable: false, approve_blocked_reason: null }
  if (status === 'approved' || status === 'rejected') {
    if (row.status !== 'pending_review') return refuse(409, 'action_not_pending', `This action is already ${row.status}.`)
    if (status === 'rejected') {
      Object.assign(row, decided, { status: 'rejected', rejection_reason_code: reason, outcome: 'rejected', outcome_text: `Rejected by ${name} (${String(reason)}).` })
      return row
    }
    if (row.approvable === false) {
      const code = row.pipeline_run_id && row.proposing_review_state !== 'accepted' ? 'review_not_accepted' : 'action_type_not_allowed'
      return refuse(409, code, String(row.approve_blocked_reason ?? 'This action cannot be approved.'))
    }
    const acknowledge = row.side_effect === 'none'
    Object.assign(row, decided, acknowledge
      ? { status: 'executed', outcome: 'acknowledged', outcome_text: `Acknowledged by ${name}.`, execution_completed_at: NOW.toISOString() }
      : { status: 'approved', outcome: 'approved_queued', outcome_text: `Approved by ${name} · running…` })
    return row
  }
  if (status === 'rolled_back') {
    if (row.status !== 'executed') return refuse(409, 'action_not_executed', 'Only an executed action can be undone.')
    if (row.reversible !== true) return refuse(409, 'action_not_reversible', 'This action cannot be undone.')
    Object.assign(row, { status: 'rolled_back', outcome: 'rolled_back', outcome_text: `Undone by ${name}.`, result_link: null })
    return row
  }
  return respond(422, { detail: 'status must be approved, rejected or rolled_back' })
}

/** The agent-action queue of `P` (W15 AGT-01): reads by view / run, decisions recorded in `writes`. */
function agentActionHandlers(writes: InboxWrite[], agentActions: readonly AgentActionFixtureRow[]): ApiHandlers {
  const rows = agentActions.map((row) => ({ ...row }))
  return [
    [`/api/v1/projects/${P}/agent-actions`, ({ url }) => agentActionsPage(rows, url)],
    [
      new RegExp(`^/api/v1/projects/${P}/agent-actions/[^/]+$`),
      ({ path, route }) => {
        const body = route.request().postDataJSON() as Record<string, unknown> | null
        writes.push({ line: `PATCH ${path}`, body })
        return decideAgentActionRow(rows, decodeURIComponent(path.split('/')[6] ?? ''), body)
      },
      'PATCH',
    ],
  ]
}

/** TM-5 X5: `GET /my-executions` of a project without test plan runs, so the Inbox does not offer the tab. */
export const NO_EXECUTIONS = { items: [], total: 0, page: 1, size: 25, pages: 0, enabled: false, to_do: 0 }

/**
 * Fresh state per test: a decision taken in one test never leaks into the
 * next. `writes` records the defect reviews it answered (W06 DEF-06) and the
 * agent-action decisions (W15 AGT-01). `agentActions` seeds the agent-action
 * queue; by default it is EMPTY (the Approvals badge read answers `total: 0`).
 */
export function inboxHandlers(writes: InboxWrite[] = [], { agentActions = [] }: InboxOptions = {}): ApiHandlers {
  let reviewState = 'pending_review'
  let defectPending = true
  return [
    // W15 AGT-01: the agent-action queue, a QA lead's (the fixture user is one); its badge read runs on every load.
    ...agentActionHandlers(writes, agentActions),
    // W06 DEF-06: the defect approval queue, a QA lead's (the fixture user is one). Approve answers what an
    // offline install does (committed, Jira not filed); reject closes it. Either way it leaves the queue.
    [
      '/api/v1/deep-investigate/defects/pending-review',
      ({ url }) => {
        const items = defectPending && url.searchParams.get('project_id') === P ? [pendingDefect()] : []
        return { items, total: items.length, page: 1, page_size: Number(url.searchParams.get('page_size') ?? 100) }
      },
    ],
    [
      /^\/api\/v1\/deep-investigate\/defects\/[^/]+\/review$/,
      ({ path, route }) => {
        const body = route.request().postDataJSON() as { action?: string; reason?: string } | null
        writes.push({ line: `POST ${path}`, body })
        const id = path.split('/')[5]
        if (id !== PENDING_DEFECT_ID || !defectPending) return respond(404, { detail: 'Defect not found' })
        if (body?.action === 'reject') {
          if (!body.reason?.trim()) return respond(422, { detail: 'Rejection reason is required.' })
          defectPending = false
          return { defect_id: id, approval_status: 'rejected', message: `Defect rejected: ${body.reason}`, jira_ticket: null, jira_url: null }
        }
        defectPending = false
        return {
          defect_id: id,
          approval_status: 'approved',
          message: 'Defect approved successfully.',
          jira_ticket: null,
          jira_url: null,
          jira_status: 'not_filed',
          jira_reason: 'offline_mode',
          jira_error: null,
        }
      },
      'POST',
    ],
    ...LAYOUT,
    ['/api/v1/me/assigned-failures', () => ASSIGNED],
    ['/api/v1/test-management/my-executions', () => NO_EXECUTIONS],
    [
      `/api/v1/projects/${P}/reviews`,
      ({ url }) => {
        const filter = url.searchParams.get('state')
        return !filter || filter === reviewState ? [review(reviewState)] : []
      },
    ],
    [
      `/api/v1/reviews/${REVIEW_ID}/accept`,
      () => {
        reviewState = 'accepted'
        return review(reviewState)
      },
      'POST',
    ],
    ['/api/v1/quarantine/stats', () => INBOX_STATS],
    ['/api/v1/quarantine', () => [proposal(1, 'PROPOSED'), proposal(2, 'DETECTED'), proposal(3, 'QUARANTINED')]],
    [
      '/api/v1/test-management/cases',
      ({ url }) => {
        const items = url.searchParams.get('status') === 'review_requested'
          ? [approvalCase('c1', 'review_requested')]
          : [approvalCase('c2', 'under_review')]
        return { items, total: items.length, page: 1, size: 50, pages: 1 }
      },
    ],
  ]
}

// ── A test case (`/runs/:runId/tests/:testId`, from `fold-test-case.spec.ts`) ──

export const TEST_CASE_ID = '77777777-7777-4777-8777-777777777777'
export const TEST_CASE_NAME = 'checkout total includes tax'
const TEST_CASE_FULL_NAME = 'com.example.checkout.TotalSpec.checkoutTotalIncludesTax'
export const TEST_CASE_ERROR = 'AssertionError: expected total 108.00 but was 100.00'
const TRACE = [
  TEST_CASE_ERROR,
  '    at org.junit.Assert.assertEquals(Assert.java:117)',
  '    at com.example.checkout.TotalSpec.checkoutTotalIncludesTax(TotalSpec.java:42)',
  '    at java.base/jdk.internal.reflect.DirectMethodHandleAccessor.invoke(DirectMethodHandleAccessor.java:103)',
].join('\n')
export const TEST_CASE_ROOT_CAUSE =
  'The tax line is skipped when the cart holds a discounted item: TaxCalculator returns 0 for a negative line.'
export const TEST_CASE_FINGERPRINT = 'fp-checkout-total-includes-tax'
/** The page's route. */
export const TEST_CASE_PATH = `/runs/${RUN_ID}/tests/${TEST_CASE_ID}`
/** The page's API root: `${TEST_CASE_API}/rich-detail`, `/history`, `/steps`, `/step-flips`. */
export const TEST_CASE_API = `/api/v1/runs/${RUN_ID}/tests/${TEST_CASE_ID}`

const STEPS = [
  { name: 'open the cart', status: 'PASSED' },
  { name: 'apply the discount code', status: 'PASSED' },
  { name: 'read the total', status: 'FAILED' },
].map((s, i) => ({
  id: `step-${i + 1}`,
  parent_step_id: null,
  ordinal: i + 1,
  depth: 0,
  name: s.name,
  keyword: null,
  status: s.status,
  duration_ms: 400 + i * 300,
  start_ms: i * 700,
  assertion_message: s.status === 'FAILED' ? TEST_CASE_ERROR : null,
  assertion_trace: null,
  expected_value: s.status === 'FAILED' ? '108.00' : null,
  actual_value: s.status === 'FAILED' ? '100.00' : null,
  parameters: [],
  created_at: isoAgo(0, 2),
  steps: [],
  attachments: [],
}))

/** `GET /runs/{run}/tests/{test}/rich-detail`: the enriched contract (`types/test-case-detail.ts`). */
const DETAIL = {
  contract: 'test-case-detail',
  schema_version: 1,
  contract_version: '1',
  id: TEST_CASE_ID,
  test_name: TEST_CASE_NAME,
  full_name: TEST_CASE_FULL_NAME,
  class_name: 'TotalSpec',
  suite_name: 'Checkout',
  status: 'FAILED',
  duration_ms: 4_210,
  severity: 'critical',
  feature: 'Totals',
  owner: 'payments-team',
  created_at: isoAgo(0, 2),
  tags: ['smoke', 'checkout'],
  error_message: TEST_CASE_ERROR,
  has_attachments: false,
  canonical_test_case_id: '88888888-8888-4888-8888-888888888888',
  project_id: PROJECT_ID,
  identity: {
    test_case_id: TEST_CASE_ID,
    test_run_id: RUN_ID,
    history_id: 'hist-checkout-total-tax',
    full_name: TEST_CASE_FULL_NAME,
    fingerprint: TEST_CASE_FINGERPRINT,
  },
  classification: {
    suite: { name: 'Checkout', legacy_name: 'Checkout' },
    class_name: 'TotalSpec',
    severity: 'critical',
    feature: 'Totals',
    owner: 'payments-team',
    framework: 'junit',
    tags: ['smoke', 'checkout'],
    components: [],
    labels: [],
  },
  execution: {
    status: 'FAILED',
    duration_ms: 4_210,
    retry_count: 0,
    is_flaky_run: false,
    step_count: 3,
    steps_present: true,
    has_attachments: false,
    failure_category: 'PRODUCT_BUG',
    error_message: TEST_CASE_ERROR,
    stack_trace: TRACE,
    parameters: [],
  },
  provenance: {
    source_test_run_id: RUN_ID,
    parser_format: 'junit',
    parser_version: '2.4.1',
    format: 'junit',
    source_file: null,
    field_sources: { identity: 'source_report', suite: 'source_report' },
    warnings: [],
  },
  steps_present: true,
  steps: STEPS,
  attachments: [],
  definition: null,
  links: [],
  extensions: null,
}

/** `GET .../history`: ten runs, newest first, three of them red. */
const HISTORY = {
  run_id: RUN_ID,
  test_id: TEST_CASE_ID,
  test_fingerprint: TEST_CASE_FINGERPRINT,
  test_name: TEST_CASE_NAME,
  history: Array.from({ length: 10 }, (_, i) => ({
    run_id: i === 0 ? RUN_ID : `44444444-4444-4444-8444-${String(100000000000 + i)}`,
    run_label: `Run #${60 - i}`,
    build_number: String(240 - i),
    run_seq: 60 - i,
    status: [0, 3, 7].includes(i) ? 'FAILED' : 'PASSED',
    duration_ms: 3_900 + i * 40,
    created_at: isoAgo(i, 2),
  })),
  flakiness: {
    is_flaky: true,
    failure_rate: 0.3,
    failure_rate_pct: 30,
    impact_score: 4.2,
    classification: 'INVESTIGATE',
    window_days: 30,
    total_runs: 10,
    passed: 7,
    failed: 3,
  },
  metadata: {
    owner: 'payments-team',
    assigned_to_user_id: null,
    suite: 'Checkout',
    severity: 'critical',
    feature: 'Totals',
    first_seen_run_id: null,
    first_seen_run_label: 'Run #12',
    first_seen_at: isoAgo(28),
    last_seen_run_id: RUN_ID,
    last_seen_run_label: 'Run #60',
    last_seen_at: isoAgo(0, 2),
    created_at: isoAgo(28),
    updated_at: isoAgo(0, 2),
  },
}

/** `GET .../steps`: the same tree (the enriched detail already carries it). */
const STEP_TREE = {
  run_id: RUN_ID,
  test_id: TEST_CASE_ID,
  test_name: TEST_CASE_NAME,
  status: 'FAILED',
  step_count: 3,
  retry_count: 0,
  is_flaky_run: false,
  stack_trace: TRACE,
  steps: STEPS,
  attachments: [],
}

/** `GET .../step-flips`: steady steps over six runs. */
const STEP_FLIPS = {
  run_id: RUN_ID,
  test_id: TEST_CASE_ID,
  test_fingerprint: TEST_CASE_FINGERPRINT,
  report: { has_step_flip: false, runs_analyzed: 6, total_flips: 0, flips: [], flipping_steps: [], summary: '' },
}

/** `GET /analyze/{test}`: the stored AI analysis (`types/ai.ts` AnalysisResult). */
const ANALYSIS = {
  test_case_id: TEST_CASE_ID,
  analysis_id: 'analysis-1',
  root_cause_summary: TEST_CASE_ROOT_CAUSE,
  failure_category: 'PRODUCT_BUG',
  backend_error_found: false,
  pod_issue_found: false,
  is_flaky: false,
  confidence_score: 82,
  recommended_actions: ['Guard TaxCalculator against negative discount lines.'],
  role_actions: { qa: '', developer: 'Fix TaxCalculator.lineTax for negative lines.', sre: '', release_manager: '' },
  evidence_references: [{ source: 'stacktrace', reference_id: 'st-1', excerpt: 'TotalSpec.java:42' }],
  tools_used: ['fetch_allure_stacktrace'],
  confidence_why: { evidence_count: 1, data_sources: ['stacktrace'], is_llm_inference: true, investigation_depth: 'standard' },
  llm_provider: 'ollama',
  llm_model: 'llama3',
  requires_human_review: false,
}

/** One failed test of the visual specs' run `RUN_ID`. */
export const TEST_CASE: ApiHandlers = [
  ...LAYOUT,
  [`${TEST_CASE_API}/rich-detail`, () => DETAIL],
  [`${TEST_CASE_API}/history`, () => HISTORY],
  [`${TEST_CASE_API}/steps`, () => STEP_TREE],
  [`${TEST_CASE_API}/step-flips`, () => STEP_FLIPS],
  [`/api/v1/analyze/${TEST_CASE_ID}`, () => ANALYSIS],
  // Its run names the project whose role decides who reads the analysis.
  [`/api/v1/runs/${RUN_ID}`, () => RUN],
]

// ── Test cases (`/test-management`, from `fold-test-cases.spec.ts`) ────────

const CASE_STATUSES = ['active', 'draft', 'review_requested', 'approved', 'active', 'under_review', 'active', 'draft'] as const
const CASES = CASE_STATUSES.map((status, i) => ({
  id: `0000000${i}-aaaa-4000-8000-00000000000${i}`,
  project_id: PROJECT_ID,
  title: `Checkout case ${i + 1}: the cart survives a refresh`,
  test_type: 'functional',
  priority: ['critical', 'high', 'medium', 'low'][i % 4],
  severity: 'major',
  suite_name: i % 2 ? 'Auth' : 'Checkout',
  test_suite_id: null,
  status,
  version: 1,
  is_automated: i % 3 === 0,
  automation_status: i % 3 === 0 ? 'automated' : 'manual',
  ai_generated: false,
  source: 'managed',
  allowed_actions: ['deprecate'],
  created_at: isoAgo(40 + i),
  updated_at: isoAgo(2 + i),
}))

const pageOf = <T>(items: T[], size = 25) => ({ items, total: items.length, page: 1, size, pages: items.length ? 1 : 0 })

/** The suites list (by name) and the first-class suites (with ids) the Suites tab links to. */
export const TEST_CASES_SUITE_IDS: Record<string, string> = {
  Checkout: '5a000000-0000-4000-8000-000000000001',
  Auth: '5a000000-0000-4000-8000-000000000002',
}
const CASE_SUITES = Object.keys(TEST_CASES_SUITE_IDS).map((name, i) => ({
  suite_name: name,
  test_count: 4,
  passed_count: 3,
  failed_count: 1,
  last_run_at: isoAgo(1),
  last_run_id: null,
  pass_rate: 75,
  run_count: 3 + i,
  total_executions: 12,
  total_passed: 9,
  total_failed: 3,
  total_skipped: 0,
  total_broken: 0,
}))

type HealthCase = {
  id: string; title: string; status: string; is_automated?: boolean | null
  created_at: string; updated_at: string; lifecycle_state_changed_at?: string | null; suite_name?: string | null
}

/**
 * W13 TCL-03: `GET /test-management/health` COMPUTED from a case list the way
 * the server computes it (`test_library_health_service`: today's formulas and
 * weights, whole-library inputs) — so a world's banner facts, Insights' cards
 * and `Review queue · N` read what the page's deleted 200-row roll showed.
 * Nothing here is flaky-scored (that list reads "not measured") and every case
 * is owned (no "No owner" gap); the traceability flag is off (`requirements`
 * null). Whole days are floored, as the server's.
 */
export function libraryHealthOf(cases: readonly HealthCase[], now: Date, target = 60) {
  const RETIRED = ['deprecated', 'archived']
  const days = (iso: string) => Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 86_400_000))
  const live = cases.filter((c) => !RETIRED.includes(c.status))
  const total = live.length
  const automated = live.filter((c) => c.is_automated === true).length
  const stale = live.filter((c) => c.status === 'draft' && days(c.updated_at) >= 30).length
  const queue = live
    .filter((c) => c.status === 'review_requested' || c.status === 'under_review')
    .map((c) => ({ c, age: days(c.lifecycle_state_changed_at ?? c.updated_at) }))
    .sort((a, b) => b.age - a.age || a.c.id.localeCompare(b.c.id))
  const oldest = queue.length ? queue[0].age : null
  const pct = total ? Math.round((automated / total) * 100) : 0
  const values = total ? {
    automation: (automated / total) * 100,
    stale_drafts: Math.max(0, 100 - (stale / total) * 400),
    review_freshness: oldest ? Math.max(0, 100 - (oldest / 14) * 100) : 100,
    retired_in_open_plans: 100,
  } : null
  const weights = { automation: 0.35, stale_drafts: 0.2, review_freshness: 0.2, retired_in_open_plans: 0.25 }
  const labels = { automation: 'Automated', stale_drafts: 'Stale drafts', review_freshness: 'Review freshness', retired_in_open_plans: 'Retired cases in open plans' }
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
  const details = {
    automation: `${automated} of ${total} cases automated (target ${target} %)`,
    stale_drafts: `${stale} of ${total} cases are drafts untouched for 30 days or more`,
    review_freshness: queue.length
      ? `The oldest of ${plural(queue.length, 'review')} has waited ${oldest ?? 0} of 14 days`
      : 'No case awaits review (0 of 14 days used)',
    retired_in_open_plans: `0 of ${total} cases are retired but still in an open test plan`,
  }
  const numerators = { automation: automated, stale_drafts: stale, review_freshness: oldest ?? 0, retired_in_open_plans: 0 }
  const keys = ['automation', 'stale_drafts', 'review_freshness', 'retired_in_open_plans'] as const
  const score = values ? Math.round(keys.reduce((sum, k) => sum + values[k] * weights[k], 0)) : null
  const gaps: Record<string, unknown>[] = []
  if (total && queue.length && (oldest ?? 0) >= 7) {
    gaps.push({ kind: 'aging_reviews', severity: 'warn', title: 'Aging reviews over SLA', detail: `oldest ${oldest} days`, count: queue.length, pill: `${queue.length} pending` })
  }
  if (total && pct < target) {
    gaps.push({ kind: 'automation_below_target', severity: 'warn', title: 'Automation below target', detail: `${pct} % automated · target ${target} %`, count: target - pct, pill: `${target - pct} % gap` })
  }
  if (total && stale) {
    gaps.push({ kind: 'stale_drafts', severity: 'warn', title: 'Stale drafts ≥ 30d', detail: 'untouched in the last month', count: stale, pill: `${stale} stale` })
  }
  const suites = [...new Set(live.map((c) => (c.suite_name ?? '').trim()).filter(Boolean))].sort()
  const ages = live.map((c) => days(c.created_at))
  return {
    project_id: PROJECT_ID,
    computed_at: now.toISOString(),
    measured: total > 0,
    total_cases: total,
    active_cases: live.filter((c) => c.status === 'active').length,
    retired_cases: cases.length - total,
    automated_cases: automated,
    automation_target_pct: target,
    stale_drafts: stale,
    retired_in_open_plans: 0,
    avg_age_days: total ? ages.reduce((s, a) => s + a, 0) / total : null,
    older_than_180_days: ages.filter((a) => a > 180).length,
    older_than_180_pct: total ? (ages.filter((a) => a > 180).length / total) * 100 : null,
    score,
    // Issue 992: the bands of every health score (`core/score_scale.py`).
    tag: score === null ? null : score >= 66 ? 'Healthy' : score >= 33 ? 'At risk' : 'Blocked',
    components: keys.map((key) => ({
      key, label: labels[key], weight: weights[key], measured: total > 0, value: values ? values[key] : null,
      numerator: total ? numerators[key] : null, denominator: total ? (key === 'review_freshness' ? 14 : total) : 0,
      detail: total ? details[key] : 'No authored test cases yet.',
    })),
    review_queue: {
      total: queue.length, measured: true, oldest_age_days: oldest,
      items: queue.slice(0, 5).map(({ c, age }) => ({ id: c.id, title: c.title, status: c.status, owner: null, age_days: age, detail: null })),
    },
    strategy_gaps: gaps,
    flaky_active: { total: 0, items: [], measured: false, reason: 'No flaky scores have been computed for this project yet.' },
    no_owner: { total: 0, items: [], measured: true },
    suite_names: suites,
    suite_names_total: suites.length,
    requirements: null,
  }
}

/** `TEST_CASES`' health: the eight `CASES` at the fixtures' `NOW` (8 cases, 38% automated, `Review queue · 2`). */
export const TEST_CASES_HEALTH = libraryHealthOf(CASES, NOW)

/** The page has no visual-spec fixtures, so its answers are these. */
export const TEST_CASES: ApiHandlers = [
  ...LAYOUT,
  ['/api/v1/test-management/health', () => TEST_CASES_HEALTH],
  ['/api/v1/test-management/cases', ({ url }) => {
    const status = url.searchParams.get('status')
    const size = Number(url.searchParams.get('size') ?? 25)
    return pageOf(status ? CASES.filter((c) => c.status === status) : CASES, size)
  }],
  ['/api/v1/test-management/audit', () => pageOf([], 5)],
  ['/api/v1/test-management/cases/evidence-gaps', () => ({ items: [], total: 0 })],
  ['/api/v1/canonical-test-cases/orphaned', () => pageOf([])],
  ['/api/v1/test-management/suites', () => CASE_SUITES],
  ['/api/v1/suites', () => ({
    items: Object.entries(TEST_CASES_SUITE_IDS).map(([name, id]) => ({
      id,
      project_id: PROJECT_ID,
      name,
      description: null,
      is_default: false,
      tags: null,
      test_case_count: 4,
      created_at: isoAgo(60),
      updated_at: null,
    })),
    total: 2,
  })],
  ['/api/v1/auth/users', () => []],
  [`/api/v1/projects/${PROJECT_ID}/members`, () => []],
  ['/api/v1/test-management/strategies', () => []],
  ['/api/v1/test-management/plans', () => pageOf([])],
]

// ── Pipeline runs (`/agents`, from `fold-agents.spec.ts`) ──────────────────

/**
 * The Run page's answers (the run's pipeline, its stages, timeline and AI
 * report), plus the live-runs list and the trigger this page also asks for.
 * `triggered` records every POST body to the trigger.
 */
export function agentsHandlers(triggered: unknown[] = []): ApiHandlers {
  return [
    ...RUN_PAGE,
    ['/api/v1/agents/active-runs', () => ({ active_runs: [] })],
    [
      '/api/v1/agents/pipelines/trigger',
      ({ route }) => {
        triggered.push(route.request().postDataJSON())
        return { message: 'queued', task_id: 'task-1', run_id: RUN_ID }
      },
      'POST',
    ],
  ]
}

// ── Release gate (`/release-gate/:runId`, from `fold-release-gate.spec.ts`) ──

const READINESS = /^\/api\/v1\/release-readiness\/[^/]+$/

/** Four stored blockers (the card shows the first three), over the shared handlers' floored NO_GO. */
const GATE_BLOCKERS = ['Checkout down in 3 suites', 'Payment gateway timeout', 'Session cookie not cleared', 'Login 500 on retry']

/** `releaseGateOn`'s answers, its stored decision carrying `GATE_BLOCKERS`. */
export function withGateBlockers(handlers: ApiHandlers): ApiHandlers {
  const stored = handlers.find(([matcher]) => matcher instanceof RegExp && matcher.source === READINESS.source)
  if (!stored) throw new Error('releaseGateOn no longer answers release-readiness')
  return [
    [READINESS, (request: ApiRequest) => ({ ...(stored[1](request) as object), blocking_issues: GATE_BLOCKERS })],
    ...handlers,
  ]
}

// ── Releases (`/releases`, from `releases-panel.spec.ts`; W05 gate, owner and rail answers) ──
//
// W05 (`docs/deferred-scope-2026-10-13/work/W05-contract.md` §4.7 "Fixture rules"): every list item
// carries the server's CURRENT recorded verdict (`gate`) and its `owner`: 2026.11 is NO_GO with 25
// blocking reasons, 2026.12 was never evaluated (and has no owner), 2026.10 is GO. The in-progress
// release's phases are its OWN ("Build verification", "Payments soak", "Customer acceptance"), never the
// old six-bucket template's. The rail reads the project's packs and its activity ledger; a release's
// detail reads its gate, its baseline and its phases' live gates; the edit dialog reads the members.
// `fold-budget`, `shell` and `releases-panel` share `RELEASES_PAGE` and fail closed on anything else.
//
// `releasesWorld()` is fresh state per call; `releasesReadHandlers(world)` answers every read from it, so
// the W05 specs (`fixtures-releases.ts`) mutate a world of their own and the reads follow.

const releasesPageOf = <T>(items: T[]) => ({ items, total: items.length, page: 1, size: 100, pages: items.length > 0 ? 1 : 0 })

export const releasePhase = (releaseId: string, id: string, name: string, phaseType: string, status: string, order: number) => ({
  id,
  release_id: releaseId,
  name,
  phase_type: phaseType,
  status,
  description: null,
  order_index: order,
  planned_start: null,
  planned_end: null,
  actual_start: null,
  actual_end: null,
  exit_criteria: null,
  notes: null,
  created_at: isoAgo(20),
  updated_at: isoAgo(1),
})

/** The in-progress release (NO_GO; a failed phase). */
export const RELEASE_ACTIVE_ID = 'aaaaaaaa-0000-4000-8000-000000000001'
/** The planned release (never evaluated, no owner, no phases). */
export const RELEASE_PLANNING_ID = 'aaaaaaaa-0000-4000-8000-000000000002'
/** The shipped release (GO, one compliance pack). */
export const RELEASE_SHIPPED_ID = 'aaaaaaaa-0000-4000-8000-000000000003'

/** The people of the project (REL-02); `QA Lead` is the signed-in fixture user (`USER`). */
export const RELEASE_PEOPLE = {
  qaLead: { id: '00000000-0000-4000-8000-000000000001', name: 'QA Lead', username: 'qa_lead' },
  priya: { id: '00000000-0000-4000-8000-0000000000b1', name: 'Priya Nair', username: 'priya' },
  dana: { id: '00000000-0000-4000-8000-0000000000b2', name: 'Dana Whitfield', username: 'dana' },
} as const

export interface ReleaseOwnerFixture { id: string; name: string }

/** `ReleaseGateSummary` (contract §1.1), as the list and the detail embed it. */
export interface ReleaseGateFixture {
  verdict: string
  decided_at: string | null
  pass_rate: number | null
  denominator: number
  evidence_count: number
  run_count: number
  status_counts: Record<string, number>
  measured: boolean
  insufficient_reason: string | null
  blocking_reasons: string[]
  blocking_total: number
}

type ReleasePhaseFixture = ReturnType<typeof releasePhase>

export const releaseRow = (id: string, name: string, status: string, extra: Record<string, unknown> = {}) => ({
  id,
  project_id: PROJECT_ID,
  project_name: 'Checkout',
  name,
  version: name,
  description: null as string | null,
  status,
  planned_date: null as string | null,
  released_at: null as string | null,
  created_at: isoAgo(30),
  updated_at: isoAgo(1),
  phases: [] as ReleasePhaseFixture[],
  test_run_count: 0,
  is_active: false,
  activated_at: null as string | null,
  source_system: null as string | null,
  external_url: null as string | null,
  last_synced_at: null as string | null,
  owner_user_id: null as string | null,
  owner: null as ReleaseOwnerFixture | null,
  gate: null as ReleaseGateFixture | null,
  ...extra,
})

export type ReleaseRowFixture = ReturnType<typeof releaseRow>

/** The list embeds at most 20 display reasons (`GATE_LIST_REASON_CAP`); `blocking_total` is the whole count. */
export const GATE_LIST_REASON_CAP = 20

/** 25 blocking reasons, in the server's display form: 22 failed and 2 broken tests, then a defect. */
export const NO_GO_REASONS: string[] = [
  'test_pay (checkout-e2e) is FAILED',
  ...Array.from({ length: 21 }, (_, i) => `test_checkout_step_${String(i + 1).padStart(2, '0')} (checkout-e2e) is FAILED`),
  'test_refund_partial (payments-api) is BROKEN',
  'test_refund_full (payments-api) is BROKEN',
  'Open P0 defect CHK-412: card declined on retry',
]

/** A recorded verdict as the list embeds it (reasons capped at 20). */
export function gateSummary(fields: Partial<ReleaseGateFixture> & { verdict: string }, reasons: string[] = []): ReleaseGateFixture {
  return {
    decided_at: isoAgo(0, 2),
    pass_rate: null,
    denominator: 0,
    evidence_count: 0,
    run_count: 0,
    status_counts: {},
    measured: true,
    insufficient_reason: null,
    ...fields,
    blocking_reasons: reasons.slice(0, GATE_LIST_REASON_CAP),
    blocking_total: reasons.length,
  }
}

const OWNER_OF = (person: { id: string; name: string }) => ({ owner_user_id: person.id, owner: { id: person.id, name: person.name } })

/** One in progress (NO_GO, a failed phase), one planned with no phases (never evaluated), one shipped (GO). */
function pageReleases(): ReleaseRowFixture[] {
  return [
    releaseRow(RELEASE_ACTIVE_ID, '2026.11', 'in_progress', {
      description: 'Checkout revamp',
      planned_date: daysAgo(-5),
      test_run_count: 2,
      is_active: true,
      activated_at: isoAgo(6),
      ...OWNER_OF(RELEASE_PEOPLE.dana),
      phases: [
        releasePhase(RELEASE_ACTIVE_ID, 'ph-build', 'Build verification', 'qa_testing', 'completed', 1),
        releasePhase(RELEASE_ACTIVE_ID, 'ph-soak', 'Payments soak', 'qa_testing', 'failed', 2),
        releasePhase(RELEASE_ACTIVE_ID, 'ph-uat', 'Customer acceptance', 'uat', 'in_progress', 3),
      ],
      gate: gateSummary(
        {
          verdict: 'NO_GO',
          pass_rate: 94,
          denominator: 412,
          evidence_count: 400,
          run_count: 2,
          status_counts: { PASSED: 376, FAILED: 22, BROKEN: 2 },
        },
        NO_GO_REASONS,
      ),
    }),
    releaseRow(RELEASE_PLANNING_ID, '2026.12', 'planning', { planned_date: daysAgo(-30) }),
    releaseRow(RELEASE_SHIPPED_ID, '2026.10', 'released', {
      released_at: isoAgo(10),
      test_run_count: 1,
      ...OWNER_OF(RELEASE_PEOPLE.qaLead),
      gate: gateSummary({
        verdict: 'GO',
        decided_at: isoAgo(10, 2),
        pass_rate: 99.19,
        denominator: 250,
        evidence_count: 248,
        run_count: 1,
        status_counts: { PASSED: 246, SKIPPED: 2 },
      }),
    }),
  ]
}

const linkedRun = (id: string, build: string, passed: number, failed: number, ago: number) => ({
  id,
  build_number: build,
  status: failed > 0 ? 'failed' : 'passed',
  total_tests: passed + failed,
  passed_tests: passed,
  failed_tests: failed,
  broken_tests: 0,
  skipped_tests: 0,
  pass_rate: (passed / (passed + failed)) * 100,
  created_at: isoAgo(ago),
  primary_suite_name: 'checkout-e2e',
  suite_names: ['checkout-e2e'],
  phase_id: null,
})

/** `PhaseGateResult` (contract §1.4): a LIVE preview, nothing recorded. */
export const phaseGate = (phaseId: string, phaseName: string, verdict: string, reasons: string[], evidence: number, denominator: number) => ({
  phase_id: phaseId,
  phase_name: phaseName,
  verdict,
  blocking_reasons: reasons,
  may_exit: verdict === 'GO',
  recorded: false,
  scorecard: {
    evidence_count: evidence,
    denominator,
    pass_rate: evidence > 0 ? Math.round(((evidence - reasons.length) / evidence) * 1000) / 10 : null,
    measured: evidence >= 5,
  },
})

/** `CompliancePackSummaryRead` (contract §3.3): no storage key, no snapshot. */
export const RELEASE_PACK = {
  id: 'cccccccc-0000-4000-8000-000000000001',
  release_id: RELEASE_SHIPPED_ID,
  release_name: '2026.10',
  release_version: '2026.10',
  project_id: PROJECT_ID,
  project_name: 'Checkout',
  bytes: 422_195, // 412.3 KB
  file_count: 9,
  manifest_sha256: `ab12cd34${'5e6f7a8b'.repeat(7)}`,
  generated_at: isoAgo(9),
  retention_expires_at: '2033-09-09T12:00:00.000Z',
  retired: false,
}

/** An activity-ledger row (`GET /projects/{id}/activity`). */
export const releaseEvent = (
  id: string,
  eventType: string,
  summary: string,
  actor: { type: string; id: string | null; name: string | null },
  releaseId: string,
  label: string,
  occurredAt: string,
) => ({
  id,
  project_id: PROJECT_ID,
  release_id: releaseId,
  occurred_at: occurredAt,
  category: 'release',
  event_type: eventType,
  actor: { ...actor, ref: null },
  entity: { type: 'release', id: releaseId, label, href: `/releases/${releaseId}` },
  target: null,
  summary,
  context: null,
  has_diff: false,
  source: null,
  group_key: null,
})

const person = (key: keyof typeof RELEASE_PEOPLE) => ({ type: 'user', id: RELEASE_PEOPLE[key].id, name: RELEASE_PEOPLE[key].name })

/** `ProjectMemberResponse` rows: three people, then who may NOT own a release (synthetic, service, inactive). */
export function projectMembers() {
  const member = (i: number, user: { id: string; username: string; name: string | null }, flags: Record<string, boolean> = {}) => ({
    id: `00000000-0000-4000-8000-0000000001${String(i).padStart(2, '0')}`,
    user_id: user.id,
    project_id: PROJECT_ID,
    role: 'QA_ENGINEER',
    created_at: isoAgo(60),
    email: `${user.username}@example.test`,
    username: user.username,
    full_name: user.name,
    is_service_account: false,
    is_synthetic: false,
    is_active: true,
    ...flags,
  })
  return [
    member(1, RELEASE_PEOPLE.qaLead),
    member(2, RELEASE_PEOPLE.priya),
    member(3, RELEASE_PEOPLE.dana),
    member(4, { id: '00000000-0000-4000-8000-0000000000c1', username: 'qa-lead-checkout', name: 'Checkout QA lead (system)' }, { is_synthetic: true }),
    member(5, { id: '00000000-0000-4000-8000-0000000000c2', username: 'ci-bot', name: 'CI bot' }, { is_service_account: true }),
    member(6, { id: '00000000-0000-4000-8000-0000000000c3', username: 'old.contractor', name: 'Old Contractor' }, { is_active: false }),
  ]
}

/** Everything the release reads answer from: fresh per call. */
export interface ReleasesWorld {
  rows: ReleaseRowFixture[]
  /** Every display reason per release (the detail's `blocking_reasons_display`). */
  reasons: Record<string, string[]>
  phaseGates: Record<string, ReturnType<typeof phaseGate>[]>
  baselines: Record<string, Record<string, unknown>>
  packs: (typeof RELEASE_PACK)[]
  events: ReturnType<typeof releaseEvent>[]
}

export function releasesWorld(): ReleasesWorld {
  return {
    rows: pageReleases(),
    reasons: { [RELEASE_ACTIVE_ID]: [...NO_GO_REASONS] },
    phaseGates: {
      [RELEASE_ACTIVE_ID]: [
        phaseGate('ph-build', 'Build verification', 'GO', [], 180, 190),
        phaseGate('ph-soak', 'Payments soak', 'NO_GO', ['test_pay (checkout-e2e) is FAILED'], 120, 124),
        phaseGate('ph-uat', 'Customer acceptance', 'NOT_EVALUATED', [], 0, 40),
      ],
    },
    baselines: {
      [RELEASE_ACTIVE_ID]: { comparable: true, baseline_release_id: RELEASE_SHIPPED_ID, pass_rate_delta: -5.19, denominator_delta: 162, evidence_delta: 152 },
      [RELEASE_SHIPPED_ID]: { comparable: false, reason: 'No earlier release of this project has a recorded verdict to compare with.' },
      [RELEASE_PLANNING_ID]: { comparable: false, reason: 'This release has no recorded verdict yet.' },
    },
    packs: [{ ...RELEASE_PACK }],
    events: [
      releaseEvent('ev-rel-1', 'release.activated', 'Release 2026.11 was activated', person('priya'), RELEASE_ACTIVE_ID, '2026.11', isoAgo(0, 1)),
      releaseEvent(
        'ev-rel-2',
        'release.phase_gate_overridden',
        'Phase gate Build verification overridden on release 2026.11: Customer waiver CAB-142',
        person('dana'),
        RELEASE_ACTIVE_ID,
        '2026.11',
        isoAgo(1),
      ),
      releaseEvent('ev-rel-3', 'release.created', 'Release 2026.12 created', { type: 'api_key', id: 'key-1', name: 'ci-bot' }, RELEASE_PLANNING_ID, '2026.12', isoAgo(3)),
    ],
  }
}

const idAt = (path: string, fromEnd: number) => {
  const parts = path.split('/')
  return parts[parts.length - 1 - fromEnd]
}

/** `GET /releases/{id}`: the row (with its `gate` and `owner`), its linked runs and metrics. */
function releaseDetailOf(world: ReleasesWorld, id: string) {
  const base = world.rows.find((r) => r.id === id)
  if (!base) return respond(404, { detail: 'Release not found' })
  const runs = id === RELEASE_ACTIVE_ID ? [linkedRun('run-1', '412', 180, 20, 2), linkedRun('run-2', '415', 196, 4, 1)] : []
  const passed = runs.reduce((s, r) => s + r.passed_tests, 0)
  const failed = runs.reduce((s, r) => s + r.failed_tests, 0)
  return {
    ...base,
    linked_runs: runs,
    outcomes: [],
    metrics: {
      total_runs: runs.length,
      total_tests: passed + failed,
      total_passed: passed,
      total_failed: failed,
      avg_pass_rate: runs.length ? (passed / (passed + failed)) * 100 : null,
    },
  }
}

/** `GET /releases/{id}/gate`: the stored snapshot; 404 when never evaluated (`ReleaseGateDetail`). */
function gateDetailOf(world: ReleasesWorld, id: string) {
  const row = world.rows.find((r) => r.id === id)
  const gate = row?.gate
  if (!row || !gate) return respond(404, { detail: 'No release gate decision has been recorded for this release' })
  const display = world.reasons[id] ?? gate.blocking_reasons
  return {
    release_id: id,
    verdict: gate.verdict,
    decided_at: gate.decided_at,
    // The stored strings: an ingested test is "<suite>::<16-hex fingerprint>"; the display form sits beside them.
    blocking_reasons: display.map((reason, i) =>
      reason.startsWith('Open ') ? reason : `checkout-e2e::${String(i).padStart(4, '0')}a1b2c3d4e5f6 is ${reason.split(' is ')[1]}`,
    ),
    ...(display.length > 0 ? { blocking_reasons_display: display } : {}),
    blocking_total: gate.blocking_total,
    scorecard: {
      denominator: gate.denominator,
      evidence_count: gate.evidence_count,
      pass_rate: gate.pass_rate,
      status_counts: gate.status_counts,
      run_count: gate.run_count,
      measured: gate.measured,
      insufficient_reason: gate.insufficient_reason,
      evidence_floor: 5,
    },
    from_snapshot: true,
  }
}

function phaseGatesOf(world: ReleasesWorld, id: string) {
  const phases = world.phaseGates[id] ?? []
  return {
    release_id: id,
    status: phases.some((p) => p.verdict === 'NO_GO') ? 'NO_GO' : phases.length ? 'GO' : 'NOT_EVALUATED',
    failing_phases: phases.filter((p) => p.verdict === 'NO_GO').map((p) => p.phase_name),
    unevaluated_phases: phases.filter((p) => p.verdict === 'NOT_EVALUATED').map((p) => p.phase_name),
    phase_count: phases.length,
    phases,
  }
}

/** The per-release pack history (`CompliancePackRead[]`), from the world's packs. */
function releasePacksOf(world: ReleasesWorld, id: string) {
  return world.packs
    .filter((p) => p.release_id === id)
    .map((p) => ({
      id: p.id,
      release_id: p.release_id,
      project_id: p.project_id,
      test_run_id: null,
      minio_key: `packs/${p.id}.zip`,
      manifest_sha256: p.manifest_sha256,
      file_count: p.file_count,
      bytes: p.bytes,
      retention_expires_at: p.retention_expires_at,
      generated_at: p.generated_at,
      generated_by_user_id: null,
      metadata_snapshot: null,
      notes: null,
    }))
}

/** Every release READ the list, the rail, a detail and the edit dialog make, answered from `world`. */
export function releasesReadHandlers(world: ReleasesWorld): ApiHandlers {
  return [
    ['/api/v1/releases', () => releasesPageOf(world.rows)],
    // The rail (REL-04): the project's packs (newest first, `total` counted) and its release events.
    ['/api/v1/compliance-packs', ({ url }) => {
      const limit = Number(url.searchParams.get('limit') ?? 10)
      const packs = [...world.packs].sort((a, b) => b.generated_at.localeCompare(a.generated_at))
      return { items: packs.slice(0, limit), total: packs.length }
    }],
    [/^\/api\/v1\/projects\/[^/]+\/activity$/, ({ url }) => {
      const limit = Number(url.searchParams.get('limit') ?? 50)
      return { items: world.events.slice(0, limit), next_cursor: null, ledger_started_at: isoAgo(40), window: { since: null, until: null } }
    }],
    [/^\/api\/v1\/projects\/[^/]+\/members$/, () => projectMembers()],
    [/^\/api\/v1\/releases\/[^/]+\/compliance-packs$/, ({ path }) => releasePacksOf(world, idAt(path, 1))],
    [/^\/api\/v1\/releases\/[^/]+\/gate$/, ({ path }) => gateDetailOf(world, idAt(path, 1))],
    [/^\/api\/v1\/releases\/[^/]+\/gate\/baseline$/, ({ path }) => world.baselines[idAt(path, 2)] ?? { comparable: false, reason: 'No baseline.' }],
    [/^\/api\/v1\/releases\/[^/]+\/phases\/gate$/, ({ path }) => phaseGatesOf(world, idAt(path, 2))],
    // TM-5 X8: test plan runs are off here, so the gate panel says nothing about them.
    [/^\/api\/v1\/releases\/[^/]+\/manual-runs$/, () => ({ enabled: false, blocking: false, truncated: false, runs: [] })],
    [/^\/api\/v1\/releases\/[^/]+$/, ({ path }) => releaseDetailOf(world, idAt(path, 0))],
  ]
}

/** The list, each release's detail, gate, baseline, phase gates and packs, the rail's packs and activity, the members. */
export const RELEASES_PAGE: ApiHandlers = [...releasesReadHandlers(releasesWorld()), ...LAYOUT]
