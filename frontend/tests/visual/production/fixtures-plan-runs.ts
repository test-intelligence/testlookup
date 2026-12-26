/**
 * TM-5 "test plan runs" hermetic answers: the world `tests/ci-e2e/test-plan-runs.spec.ts` and
 * `prod-plan-runs.visual.spec.ts` open. It COMPOSES `testPlanHistoryWorld()` (never edits it) and lists its own handlers
 * FIRST (first match wins).
 *
 * The plan "Sprint 42 regression" has two runs. "Run 2" is open: of its four test cases one passed at the second try,
 * one failed, one is blocked and was taken out of the plan since, one has no result. "Imported results" is closed and
 * holds what was recorded before runs existed. A result is appended and changes the counts; a closed run refuses one in
 * the server's sentence; a new run starts empty and becomes the plan's current one. What a role may do comes from
 * `GET /me/permissions`, as the server answers it. Every write is recorded (`writes`).
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID, USER } from './fixtures'
import { recordIn, TM_PLAN_ID, TM_PLAN_NAME, tmCaseId, tmCaseTitle } from './fixtures-in-page-b'
import { ACTIVE_CASE, CASE_STEPS, OTHER_EDITOR, PLAN_ITEM_IDS, RAN_STEPS } from './fixtures-test-case-editing'
import { testPlanHistoryWorld, type TestPlanHistoryOptions } from './fixtures-test-plan-history'

type Row = Record<string, unknown>

export const PLAN_RUNS_API = `/api/v1/test-management/plans/${TM_PLAN_ID}/runs`
export const PLAN_RUN_API = '/api/v1/test-management/plan-runs'
export const RUN_2 = '9f500000-0000-4000-8000-000000000002'
export const RUN_1 = '9f500000-0000-4000-8000-000000000001'
export const RUN_NEW = '9f500000-0000-4000-8000-000000000003'
export const runClosed = (name: string) =>
  `"${name}" is closed, so its results cannot change. Start a new run, or ask a QA lead to reopen this one.`

export interface PlanRunsOptions extends TestPlanHistoryOptions {
  /** The plan has no run yet. */
  none?: boolean
  /** Another person closed Run 2 after the page was read: the first result is refused. */
  closedMeanwhile?: boolean
  /** Two test cases were added to the plan after Run 2 was started. */
  newCases?: number
}

/** The permissions a role holds on a test plan, as `core/permissions.py` gives them. */
const GRANTED: Record<string, string[]> = {
  ADMIN: ['testplan.write', 'testplan.execute', 'testplan.schedule'],
  QA_LEAD: ['testplan.write', 'testplan.execute', 'testplan.schedule'],
  QA_ENGINEER: ['testplan.write', 'testplan.execute'],
  TESTER: ['testplan.write', 'testplan.execute'],
  VIEWER: [],
}
const RESULTS = ['passed', 'failed', 'blocked', 'skipped'] as const
const runItemId = (run: number, n: number) => `9f510000-0000-4000-8000-00000000${run}00${n}`
export const ITEM = { basket: runItemId(2, 1), second: runItemId(2, 2), third: runItemId(2, 3), removed: runItemId(2, 4) }

export function planRunsWorld(options: PlanRunsOptions = {}) {
  const base = testPlanHistoryWorld(options)
  const actor = options.user ?? USER

  const result = (number: number, status: string, days: number, over: Row = {}): Row => ({
    id: `9f520000-0000-4000-8000-0000000000${String(number).padStart(2, '0')}`, number, status, notes: null, duration_minutes: null, case_version: 1,
    recorded_by_name: OTHER_EDITOR.name, recorded_at: isoAgo(days), source: 'person', steps: [], ...over,
  })
  const item = (id: string, runId: string, caseIndex: number, over: Row = {}): Row => ({
    id, run_id: runId, plan_item_id: PLAN_ITEM_IDS.notRun, test_case_id: tmCaseId(caseIndex), case_title: tmCaseTitle(caseIndex), suite_name: 'Checkout',
    case_version: 1, current_version: caseIndex === ACTIVE_CASE ? 2 : 1, steps: CASE_STEPS, results: [], recorded: true,
    objective: 'A shopper keeps the basket.', preconditions: 'Signed in, with an empty cart', test_data: null, expected_result: 'The cart is unchanged after a refresh',
    ...over,
  })
  const run = (over: Row): Row => ({
    project_id: PROJECT_ID, plan_id: TM_PLAN_ID, plan_name: TM_PLAN_NAME, state: 'open', source: 'person', plan_version: 2, release_id: null, release_name: null,
    build: null, created_by_name: OTHER_EDITOR.name, closed_by_name: null, closed_at: null, ...over,
  })
  const runs: Row[] = options.none ? [] : [
    run({ id: RUN_2, number: 2, name: 'Run 2', release_name: 'Release 2.4', build: '2.4.0-rc1', created_at: isoAgo(4) }),
    run({
      id: RUN_1, number: 1, name: 'Imported results', state: 'closed', source: 'import', plan_version: 1, created_by_name: null, created_at: isoAgo(20),
      closed_by_name: 'Lena Lead', closed_at: isoAgo(4),
    }),
  ]
  const items: Record<string, Row[]> = {
    [RUN_2]: [
      item(ITEM.basket, RUN_2, ACTIVE_CASE, {
        plan_item_id: PLAN_ITEM_IDS.ran, steps: RAN_STEPS,
        results: [
          result(2, 'passed', 3, { duration_minutes: 4, steps: [{ step_number: 1, status: 'passed' }, { step_number: 2, status: 'passed' }] }),
          result(1, 'failed', 3.2, { notes: 'The badge stayed at 0 after the first click.', steps: [
            { step_number: 1, status: 'passed' }, { step_number: 2, status: 'failed', note: 'The badge shows 0' },
          ] }),
        ],
      }),
      item(ITEM.second, RUN_2, 2),
      item(ITEM.third, RUN_2, 6, { plan_item_id: PLAN_ITEM_IDS.unrecorded, results: [result(3, 'failed', 2, { notes: 'The total is off by one cent.' })] }),
      item(ITEM.removed, RUN_2, 3, { plan_item_id: null, results: [result(4, 'blocked', 2, { notes: 'No test account for this shop.' })] }),
    ],
    [RUN_1]: [item(runItemId(1, 1), RUN_1, ACTIVE_CASE, { plan_item_id: PLAN_ITEM_IDS.ran, results: [result(5, 'passed', 20, { source: 'import', case_version: null })] })],
  }
  const state = { closedMeanwhile: options.closedMeanwhile ?? false, newCases: options.newCases ?? 0 }

  const statusOf = (row: Row) => String((row.results as Row[])[0]?.status ?? 'not_run')
  const countsOf = (rows: Row[]) => ({
    total: rows.length, not_run: rows.filter((row) => statusOf(row) === 'not_run').length,
    ...Object.fromEntries(RESULTS.map((status) => [status, rows.filter((row) => statusOf(row) === status).length])),
  })
  const listed = (row: Row): Row => ({ ...row, current: row === runs[0], counts: countsOf(items[String(row.id)] ?? []) })
  const detail = (row: Row): Row => ({
    ...listed(row), new_cases: row.id === RUN_2 ? state.newCases : 0,
    result_count: (items[String(row.id)] ?? []).reduce((sum, i) => sum + (i.results as Row[]).length, 0),
  })
  const itemRow = (row: Row): Row => {
    const [newest] = row.results as Row[]
    const { steps: _steps, results, recorded: _recorded, objective: _o, preconditions: _p, test_data: _t, expected_result: _e, ...rest } = row
    return {
      ...rest, status: statusOf(row), result_count: (results as Row[]).length, executed_by_name: newest?.recorded_by_name ?? null,
      executed_at: newest?.recorded_at ?? null, notes: newest?.notes ?? null, duration_minutes: newest?.duration_minutes ?? null,
      ran_version: newest?.case_version ?? null, failed_steps: ((newest?.steps ?? []) as Row[]).filter((step) => step.status === 'failed').length,
    }
  }
  const page = (rows: Row[], size: number) => ({ items: rows, total: rows.length, page: 1, size, pages: rows.length ? 1 : 0 })
  const segment = (request: ApiRequest, n: number) => decodeURIComponent(request.path.split('/')[n] ?? '')
  const runOf = (request: ApiRequest) => runs.find((row) => row.id === segment(request, 5)) as Row
  const itemsOf = (request: ApiRequest) => items[segment(request, 5)] ?? []
  const itemOf = (request: ApiRequest) => itemsOf(request).find((row) => row.id === segment(request, 7)) as Row
  const nextNotRun = (rows: Row[], from: Row): unknown => {
    const at = rows.indexOf(from)
    return [...rows.slice(at + 1), ...rows.slice(0, at)].find((row) => statusOf(row) === 'not_run')?.id ?? null
  }
  const itemDetail = (request: ApiRequest): Row => {
    const row = itemOf(request)
    return { ...row, ...itemRow(row), run_state: runOf(request).state, next_not_run_id: nextNotRun(itemsOf(request), row) }
  }
  const at = (tail: string) => new RegExp(`^${PLAN_RUN_API}/[0-9a-f-]+${tail}$`)
  const say = (status: number, text: string) => respond(status, { detail: text })

  const handlers: ApiHandlers = [
    ['/api/v1/me/permissions', () => {
      const held = GRANTED[String(actor.role)] ?? []
      return {
        role: actor.role, additional_roles: [], project_id: PROJECT_ID, project_role: actor.role, project_additional_roles: [],
        read_permissions: ['project.read', ...held], write_permissions: held, conditional: {},
      }
    }],
    [PLAN_RUNS_API, (request) => {
      const body = recordIn(base.writes, request)
      const number = runs.length + 1
      const made = run({
        id: RUN_NEW, number, name: body.name ?? `Run ${number}`, build: body.build ?? null, created_by_name: actor.full_name, created_at: isoAgo(0),
      })
      items[RUN_NEW] = [ACTIVE_CASE, 2, 6].map((caseIndex, n) => item(runItemId(3, n + 1), RUN_NEW, caseIndex))
      runs.unshift(made)
      return respond(201, detail(made))
    }, 'POST'],
    [PLAN_RUNS_API, () => ({ ...page(runs.map(listed), 20), older_results: false })],
    [at('/items/[0-9a-f-]+/results'), (request) => {
      const body = recordIn(base.writes, request)
      const owner = runOf(request)
      if (state.closedMeanwhile) Object.assign(owner, { state: 'closed', closed_at: isoAgo(0), closed_by_name: OTHER_EDITOR.name })
      state.closedMeanwhile = false
      if (owner.state === 'closed') return say(409, runClosed(String(owner.name)))
      const row = itemOf(request)
      const steps = (body.steps ?? []) as Row[]
      const from = ['failed', 'blocked', 'passed', 'skipped'].find((status) => steps.some((step) => step.status === status))
      ;(row.results as Row[]).unshift(result(20 + base.writes.length, String(body.status ?? from), 0, {
        notes: body.notes ?? null, duration_minutes: body.duration_minutes ?? null, steps, recorded_by_name: actor.full_name,
      }))
      return respond(201, itemDetail(request))
    }, 'POST'],
    [at('/items/[0-9a-f-]+'), (request) => itemDetail(request)],
    [at('/items'), (request) => {
      const status = request.url.searchParams.get('status')
      const search = (request.url.searchParams.get('search') ?? '').toLowerCase()
      return page(itemsOf(request).filter((row) => (!status || statusOf(row) === status) && String(row.case_title).toLowerCase().includes(search)).map(itemRow), 50)
    }],
    [at('/close'), (request) => {
      recordIn(base.writes, request)
      return detail(Object.assign(runOf(request), { state: 'closed', closed_at: isoAgo(0), closed_by_name: actor.full_name }))
    }, 'POST'],
    [at('/reopen'), (request) => {
      recordIn(base.writes, request)
      return detail(Object.assign(runOf(request), { state: 'open', closed_at: null, closed_by_name: null }))
    }, 'POST'],
    [at('/add-new-cases'), (request) => {
      recordIn(base.writes, request)
      const added = state.newCases
      for (let n = 0; n < added; n += 1) items[RUN_2].push(item(runItemId(2, 5 + n), RUN_2, 7 + n))
      state.newCases = 0
      return { added, run: detail(runOf(request)) }
    }, 'POST'],
    [at(''), (request) => {
      recordIn(base.writes, request)
      runs.splice(runs.indexOf(runOf(request)), 1)
      return respond(204)
    }, 'DELETE'],
    [at(''), (request) => detail(Object.assign(runOf(request), recordIn(base.writes, request))), 'PATCH'],
    [at(''), (request) => (runOf(request) ? detail(runOf(request)) : say(404, 'Run not found'))],
    ...base.handlers,
  ]
  return { ...base, handlers, runs, runItems: items }
}
