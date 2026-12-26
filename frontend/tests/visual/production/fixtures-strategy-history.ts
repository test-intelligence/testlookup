/**
 * TM-3 V2 / V5 / V6 "strategy history, requirement links and version labels" hermetic answers: the world
 * `tests/ci-e2e/test-strategy-history.spec.ts` and `prod-strategy-history.visual.spec.ts` open. It COMPOSES
 * `testCaseEditingWorld()` (never edits it) and lists its own handlers FIRST (first match wins).
 *
 * The strategy is a small server: four versions, v3 approved, v4 changed after it; `PUT …/strategies/{id}` checks
 * `expected_version` and writes a version, `POST …/restore` puts an old text back as a new one. The history case's
 * versions carry the links they were saved with; `PUT …/history/{n}/label` names a version once. Every write is
 * recorded (`writes`), so the spec pins the whole body.
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID, USER } from './fixtures'
import { recordIn, tmCaseId } from './fixtures-in-page-b'
import { HISTORY_CASE, OTHER_EDITOR, testCaseEditingWorld, type TestCaseEditingOptions } from './fixtures-test-case-editing'

type Row = Record<string, unknown>

export const STRATEGY_ID = '9d000000-0000-4000-8000-000000000001'
export const STRATEGIES_API = '/api/v1/test-management/strategies'
export const STRATEGY_API = `${STRATEGIES_API}/${STRATEGY_ID}`
export const CASE_HISTORY_API = `/api/v1/test-management/cases/${tmCaseId(HISTORY_CASE)}/history`
export const LABEL_TAKEN = 'v2 already has the label "release 2.3". A label is set once.'

export interface StrategyHistoryOptions extends TestCaseEditingOptions {
  /** Another person changed the strategy first: every write of it answers 409. */
  staleStrategy?: boolean
  /** Another person named v2 first. */
  labelTaken?: boolean
}

const TEXT: Row = {
  name: 'Web shop test strategy', version_label: '2026 H2', objective: 'Every release can take a payment and refund it.',
  scope: 'Web checkout, refunds and the saved basket.', out_of_scope: 'The mobile app.',
  test_approach: 'Risk-based: payment paths first.', automation_approach: 'API tests in every build, browser tests each night.',
  defect_management: null,
  test_types: [
    { type: 'api', priority: 'high', tools: ['pytest'], coverage_target_pct: 80, rationale: 'Fast and stable' },
    { type: 'browser', priority: 'medium', tools: ['Playwright'], coverage_target_pct: 40, rationale: 'The buying path' },
  ],
  risk_assessment: [{ risk: 'Payment provider outage', likelihood: 'low', impact: 'high', mitigation: 'Test against the sandbox daily' }],
  entry_criteria: ['The build is green'], exit_criteria: ['No open critical defect'],
  environments: [{ name: 'Staging', type: 'staging', purpose: 'Release checks' }],
}

export function strategyHistoryWorld(options: StrategyHistoryOptions = {}) {
  const base = testCaseEditingWorld({ lifecycleV2: true, ...options })
  const actor = options.user ?? USER
  const row = (version: number, over: Row): Row => ({
    id: `9e000000-0000-4000-8000-0000000000${String(version).padStart(2, '0')}`, strategy_id: STRATEGY_ID, version, ...TEXT,
    status: 'approved', change_type: 'updated', change_summary: null, changed_fields: [], changed_by_id: OTHER_EDITOR.id,
    changed_by_name: OTHER_EDITOR.name, source: 'person', ...over,
  })
  const v1: Row = { status: 'draft', exit_criteria: ['No open critical defect', 'All smoke tests pass'], scope: 'Web checkout.' }
  const versions: Row[] = [
    row(4, {
      change_summary: 'Agreed with the payments team', changed_fields: ['exit_criteria'], created_at: isoAgo(1),
      exit_criteria: ['No open critical defect', 'Refunds tested on staging'],
    }),
    row(3, { change_type: 'approved', changed_fields: ['status'], changed_by_id: USER.id, changed_by_name: USER.full_name, created_at: isoAgo(3) }),
    row(2, { status: 'review', changed_fields: ['scope', 'exit_criteria', 'status'], created_at: isoAgo(6) }),
    row(1, { ...v1, change_type: 'created', source: 'ai', changed_by_id: null, changed_by_name: null, created_at: isoAgo(9) }),
  ]
  const strategy: Row = {
    id: STRATEGY_ID, project_id: PROJECT_ID, ...TEXT, status: 'approved', exit_criteria: versions[0].exit_criteria,
    ai_generated: true, ai_model_used: null, created_by_id: USER.id, created_at: isoAgo(9), updated_at: isoAgo(1),
    version: 4, approved_version: 3, approved_by_id: USER.id, approved_by_name: USER.full_name, approved_at: isoAgo(3),
    changed_since_approval: true,
  }
  const stale = () => respond(409, {
    detail: { current_version: 5, expected_version: strategy.version, message: 'Test strategy changed; refresh before saving edits' },
  })
  const save = (over: Row) => {
    strategy.version = Number(strategy.version) + 1
    strategy.updated_at = isoAgo(0)
    const text = Object.fromEntries([...Object.keys(TEXT), 'status'].map((key) => [key, strategy[key]]))
    versions.unshift(row(Number(strategy.version), {
      ...text, changed_by_id: actor.id, changed_by_name: actor.full_name, created_at: isoAgo(0), ...over,
    }))
  }

  const link = (key: string, link_type: string): Row => ({ requirement_key: key, requirement_key_norm: key, requirement_title: null, link_type })
  const caseVersions = base.history[tmCaseId(HISTORY_CASE)] as Row[]
  Object.assign(caseVersions[0], { requirement_links: [], label: null })
  Object.assign(caseVersions[1], { requirement_links: [link('SHOP-41', 'verifies')], label: null })
  Object.assign(caseVersions[2], { requirement_links: [link('SHOP-41', 'partially_verifies'), link('SHOP-57', 'verifies')], label: 'release 2.4' })

  const handlers: ApiHandlers = [
    [STRATEGY_API, (request) => {
      const body = recordIn(base.writes, request)
      if (options.staleStrategy) return stale()
      const approving = body.status === 'approved' && strategy.status !== 'approved'
      strategy.status = body.status
      save({ change_type: approving ? 'approved' : 'status_changed', changed_fields: ['status'] })
      if (approving) {
        Object.assign(strategy, {
          approved_version: strategy.version, approved_by_id: actor.id, approved_by_name: actor.full_name,
          approved_at: isoAgo(0), changed_since_approval: false,
        })
      }
      return strategy
    }, 'PUT'],
    [`${STRATEGY_API}/restore`, (request) => {
      const body = recordIn(base.writes, request)
      if (options.staleStrategy) return stale()
      const from = versions.find((v) => v.version === body.version) as Row
      for (const key of Object.keys(TEXT)) if (key !== 'version_label') strategy[key] = from[key]
      save({ change_type: 'restored', change_summary: `Restored from v${body.version}`, changed_fields: ['scope', 'exit_criteria'] })
      return { strategy, from_version: body.version, restored: true }
    }, 'POST'],
    [`${STRATEGY_API}/history`, () => versions],
    [STRATEGIES_API, () => [strategy]],
    [new RegExp(`^${CASE_HISTORY_API}/\\d+/label$`), (request) => {
      const body = recordIn(base.writes, request)
      const number = Number(request.path.split('/').at(-2))
      const found = caseVersions.find((v) => v.version === number) as Row
      if (options.labelTaken) {
        found.label = 'release 2.3'
        return respond(409, { detail: LABEL_TAKEN })
      }
      found.label = body.label
      return { test_case_id: tmCaseId(HISTORY_CASE), version: number, label: body.label }
    }, 'PUT'],
    ...base.handlers,
  ]
  return { ...base, handlers, strategy, versions }
}
