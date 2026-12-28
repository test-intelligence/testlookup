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
 * The project has two environments, "Staging" and "Chrome on Windows"; Run 2 is on Staging. Its test case without a
 * result is assigned to Tom Becker, whose result another tester may not record; a QA lead can assign the others. The
 * report is computed from the run's test cases, except the burndown, which is a fixed line. My executions lists what
 * is assigned to the reader (`mine`: the ones that are, at the start).
 *
 * The failed test case of Run 2 has a screenshot and a log on its result, and a defect that waits for approval. Files
 * are attached and removed, and defects raised, linked and taken off, as the server does it: a defect of a tester, a
 * P0 or P1 one and one for Jira wait for approval. The project's Jira project is "PAY".
 *
 * Not a spec file.
 */
import { respond, respondRaw, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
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
export const noAssigning = (name: string) => `"${name}" is closed, so nobody can be assigned to it.`

export interface PlanRunsOptions extends TestPlanHistoryOptions {
  /** Test plan runs are off for the project: every run route answers 404. */
  off?: boolean
  /** The plan has no run yet. */
  none?: boolean
  /** Another person closed Run 2 after the page was read: the first result or assignment is refused. */
  closedMeanwhile?: boolean
  /** Two test cases were added to the plan after Run 2 was started. */
  newCases?: number
  /** Test cases of Run 2 (by run item) that are assigned to the reader. */
  mine?: string[]
}

export const ENVIRONMENTS_API = '/api/v1/test-management/environments'
export const MY_EXECUTIONS_API = '/api/v1/test-management/my-executions'
export const ENV = { staging: '9f530000-0000-4000-8000-000000000001', chrome: '9f530000-0000-4000-8000-000000000002' }
export const TOM = { id: '9f540000-0000-4000-8000-000000000001', name: 'Tom Becker' }
export const heldBy = (name: string) =>
  `This test case is assigned to ${name}. Only ${name}, a QA engineer or a QA lead can record its result.`

/** What the server takes as a file, by default. */
const FILE_RULES = {
  extensions: ['csv', 'gif', 'har', 'jpeg', 'jpg', 'json', 'log', 'mp4', 'pdf', 'png', 'txt', 'webm', 'webp', 'xml', 'zip'],
  max_bytes: 26_214_400, per_result: 10,
}
export const FILE = { shot: '9f550000-0000-4000-8000-000000000001', log: '9f550000-0000-4000-8000-000000000002' }
export const DEFECT = { waits: '9f560000-0000-4000-8000-000000000001', filed: '9f560000-0000-4000-8000-000000000002', slow: '9f560000-0000-4000-8000-000000000003' }
export const FAILED_RESULT = '9f520000-0000-4000-8000-000000000003'
export const malwareIn = (name: string) => `The malware scanner found Win.Test.EICAR_HDB-1 in "${name}", so it was not attached.`
/** A shop's page with an error, 480 × 270. */
export const SCREENSHOT = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAeAAAAEOCAMAAABmRDRVAAAAG1BMVEUfOl/WRUX////09vjJ1uR6iJn96Oi0KirZioq9BK5kAAACLElEQVR42u3dyw2AIBRFQf/af8XGBpREQHjOqeDl'
  + 'zo6FDoMkSZIkSZIkZW68yTqAr6Zi4QEswIABAwYMGDBgwIABAxZgAQYMGLAAC7AkSZIkSZJUplmhAwxYgAVYgAVYgAUYsAALsAALsAALMGABFmAB1rfAUyO5691dgAEbErAhAQMGDBiw'
  + 'uwC7CzBgQwI2JGDAvQAvlUsd0l3PdwEGbEjAhgQMGDBgwO4C7C7AgA0J2JCAAQMGDNhdgN0FGLAhARsSMGDAgAEDBuwuwO4CDNiQgA0JGDBgwIDdBdhdgAEbErAhAQMGDBgwYMDuAgwY'
  + 'MGBDAgYMGDBgwIDdBdhdgAEbErAhYwD78LYvvgMGDBgwYMDuAuwuwIANCdiQgAH3AbxmKf+Q7gIMGDBgQwI2JGDAgAEDdpeHDncBBmxIwIYEDBgwYMDuAuwuwIANCdiQgAEDBgwYMGB3'
  + 'AXYXYMCGjAqsWAEGLMACLMACLMACDFiABViABViABRiwAAuwAAuwAAuwAP8ReFPXAQYswAIswAIswAIMGDBgARZgARZgAQacArwHDjBgwIABAwYMGDBgwIABAwYMGLCnSgEWYAEWYMCA'
  + 'AQuwAAuwagMfTQYRMGDAgAEDBgwYMGDAgAF76BBgwIABC7AAC7AACzBgwIAFWIAFWIAFGLCfU/r7qAALsAALsAALMGABFmABFmABFmABBizAAizAAizAAgxYgAVYgAVYgAUYsAALsACr'
  + 'eiduMXRzrbhhLAAAAABJRU5ErkJggg==',
  'base64',
)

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
    recorded_by_name: OTHER_EDITOR.name, recorded_at: isoAgo(days), source: 'person', steps: [], files: [], defects: [], ...over,
  })
  const file = (id: string, name: string, size: number, over: Row = {}): Row => ({
    id, file_name: name, media_type: name.endsWith('.png') ? 'image/png' : 'text/plain', size_bytes: size, scan_status: 'clean',
    uploaded_by_name: OTHER_EDITOR.name, uploaded_at: isoAgo(2), can_remove: actor.role !== 'TESTER', ...over,
  })
  const defect = (id: string, title: string, over: Row = {}): Row => ({
    id, title, severity: 'P2', status: 'OPEN', waits_for_review: false, jira_key: null, jira_url: null, ...over,
  })
  const linked = (row: Row, by: string, mine: boolean): Row => ({ ...row, linked_by_name: by, linked_at: isoAgo(2), can_remove: mine || actor.role !== 'TESTER' })
  const openDefects: Row[] = [
    defect(DEFECT.waits, 'The total is off by one cent', { severity: 'P1', waits_for_review: true }),
    defect(DEFECT.filed, 'Rounding differs between basket and receipt', { status: 'IN_PROGRESS', jira_key: 'PAY-214', jira_url: 'https://jira.example.com/browse/PAY-214' }),
    defect(DEFECT.slow, 'The basket takes ten seconds to open', { severity: 'P3' }),
  ]
  const item = (id: string, runId: string, caseIndex: number, over: Row = {}): Row => ({
    id, run_id: runId, plan_item_id: PLAN_ITEM_IDS.notRun, test_case_id: tmCaseId(caseIndex), case_title: tmCaseTitle(caseIndex), suite_name: 'Checkout',
    case_version: 1, current_version: caseIndex === ACTIVE_CASE ? 2 : 1, steps: CASE_STEPS, results: [], recorded: true,
    file_rules: FILE_RULES, objective: 'A shopper keeps the basket.', preconditions: 'Signed in, with an empty cart', test_data: null, expected_result: 'The cart is unchanged after a refresh',
    ...over,
  })
  const run = (over: Row): Row => ({
    project_id: PROJECT_ID, plan_id: TM_PLAN_ID, plan_name: TM_PLAN_NAME, state: 'open', source: 'person', plan_version: 2, release_id: null, release_name: null,
    build: null, environment_id: null, environment_name: null, created_by_name: OTHER_EDITOR.name, closed_by_name: null, closed_at: null, ...over,
  })
  const me = { id: String(actor.id), name: String(actor.full_name) }
  const environments: Row[] = [
    { id: ENV.chrome, project_id: PROJECT_ID, name: 'Chrome on Windows', type: 'browser', created_at: isoAgo(30) },
    { id: ENV.staging, project_id: PROJECT_ID, name: 'Staging', type: 'staging', created_at: isoAgo(30) },
  ]
  const runs: Row[] = options.none ? [] : [
    run({
      id: RUN_2, number: 2, name: 'Run 2', release_name: 'Release 2.4', build: '2.4.0-rc1', created_at: isoAgo(4),
      environment_id: ENV.staging, environment_name: 'Staging',
    }),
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
      item(ITEM.second, RUN_2, 2, { assigned_to_id: TOM.id, assigned_to_name: TOM.name }),
      item(ITEM.third, RUN_2, 6, { plan_item_id: PLAN_ITEM_IDS.unrecorded, results: [result(3, 'failed', 2, {
        notes: 'The total is off by one cent.', defects: [linked(openDefects[0], OTHER_EDITOR.name, false)],
        files: [file(FILE.shot, 'basket-total.png', 184_320), file(FILE.log, 'checkout-service-2026-09-18.log', 1_572_864, { scan_status: 'not_scanned' })],
      })] }),
      item(ITEM.removed, RUN_2, 3, { plan_item_id: null, results: [result(4, 'blocked', 2, { notes: 'No test account for this shop.' })] }),
    ],
    [RUN_1]: [item(runItemId(1, 1), RUN_1, ACTIVE_CASE, { plan_item_id: PLAN_ITEM_IDS.ran, results: [result(5, 'passed', 20, { source: 'import', case_version: null })] })],
  }
  for (const row of items[RUN_2]) if (options.mine?.includes(String(row.id))) Object.assign(row, { assigned_to_id: me.id, assigned_to_name: me.name })
  const state = { closedMeanwhile: options.closedMeanwhile ?? false, newCases: options.newCases ?? 0 }
  const closeMeanwhile = (owner: Row) => {
    if (state.closedMeanwhile) Object.assign(owner, { state: 'closed', closed_at: isoAgo(0), closed_by_name: OTHER_EDITOR.name })
    state.closedMeanwhile = false
  }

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
  /** The server's rule: a tester may not record a test case that is assigned to somebody else. */
  const refusalOf = (row: Row): string | null =>
    actor.role === 'TESTER' && row.assigned_to_id && row.assigned_to_id !== me.id ? heldBy(String(row.assigned_to_name)) : null
  const itemDetail = (request: ApiRequest): Row => {
    const row = itemOf(request)
    return { ...row, ...itemRow(row), run_state: runOf(request).state, next_not_run_id: nextNotRun(itemsOf(request), row), record_refusal: refusalOf(row) }
  }
  const resultOf = (request: ApiRequest) =>
    itemsOf(request).flatMap((row) => row.results as Row[]).find((row) => row.id === segment(request, 7)) as Row
  const filesClosed = (name: string) => `"${name}" is closed, so the files of its results cannot change.`
  const onResult = '/results/[0-9a-f-]+'
  const at = (tail: string) => new RegExp(`^${PLAN_RUN_API}/[0-9a-f-]+${tail}$`)
  const say = (status: number, text: string) => respond(status, { detail: text })

  const reportOf = (row: Row): Row => {
    const rows = items[String(row.id)]
    const names = new Map(rows.filter((one) => one.assigned_to_id).map((one) => [String(one.assigned_to_name), String(one.assigned_to_id)]))
    for (const one of rows) if (statusOf(one) !== 'not_run') names.set(String(itemRow(one).executed_by_name), names.get(String(itemRow(one).executed_by_name)) ?? me.id)
    const people = [...names].sort(([a], [b]) => a.localeCompare(b)).map(([name, userId]) => {
      const recorded = rows.filter((one) => statusOf(one) !== 'not_run' && itemRow(one).executed_by_name === name)
      const theirs = rows.filter((one) => one.assigned_to_name === name)
      return {
        user_id: userId, name, recorded: recorded.length, ...Object.fromEntries(RESULTS.map((status) => [status, recorded.filter((one) => statusOf(one) === status).length])),
        assigned: theirs.length, to_do: theirs.filter((one) => statusOf(one) === 'not_run').length,
      }
    })
    const problems = [...rows.filter((one) => statusOf(one) === 'failed'), ...rows.filter((one) => statusOf(one) === 'blocked')]
    const counts = countsOf(rows)
    const left = counts.not_run
    return {
      run: detail(row), generated_at: isoAgo(0), suites: [{ suite_name: 'Checkout', counts }], suites_total: 1, people,
      unassigned_to_do: rows.filter((one) => statusOf(one) === 'not_run' && !one.assigned_to_id).length,
      environments: (row.together ? runs.filter((one) => one.together) : [row]).map((one) => ({
        run_id: one.id, number: one.number, name: one.name, state: one.state, environment_name: one.environment_name, counts: countsOf(items[String(one.id)]),
      })),
      burndown: [[4, counts.total], [3.5, counts.total], [3, left + 2], [2.5, left + 2], [2, left], [1, left], [0, left]].map(([days, remaining]) => ({
        at: isoAgo(days), remaining: Math.min(remaining, counts.total),
      })),
      problems: problems.map(itemRow), problems_total: problems.length,
    }
  }

  const handlers: ApiHandlers = [
    ...(options.off ? [[new RegExp(`^${PLAN_RUN_API}/`), () => say(404, 'Test plan runs are off for this project.')]] as ApiHandlers : []),
    ['/api/v1/me/permissions', () => {
      const held = GRANTED[String(actor.role)] ?? []
      return {
        role: actor.role, additional_roles: [], project_id: PROJECT_ID, project_role: actor.role, project_additional_roles: [],
        read_permissions: ['project.read', ...held], write_permissions: held, conditional: {},
      }
    }],
    [PLAN_RUNS_API, (request) => {
      const body = recordIn(base.writes, request)
      const chosen = (body.environment_ids ?? [null]) as (string | null)[]
      const started = chosen.map((environmentId) => {
        const number = runs.length + 1
        const id = number === 3 ? RUN_NEW : `${RUN_NEW.slice(0, -1)}${number}`
        const environment = environments.find((one) => one.id === environmentId)
        items[id] = [ACTIVE_CASE, 2, 6].map((caseIndex, n) => item(runItemId(number, n + 1), id, caseIndex))
        runs.unshift(run({
          id, number, name: body.name ?? `Run ${number}`, build: body.build ?? null, created_by_name: actor.full_name, created_at: isoAgo(0),
          environment_id: environment?.id ?? null, environment_name: environment?.name ?? null, together: chosen.length > 1,
        }))
        return id
      })
      return respond(201, { ...detail(runs[0]), started })
    }, 'POST'],
    [PLAN_RUNS_API, () => ({ ...page(runs.map(listed), 20), older_results: false })],
    [at('/items/[0-9a-f-]+/results'), (request) => {
      const body = recordIn(base.writes, request)
      const owner = runOf(request)
      closeMeanwhile(owner)
      if (owner.state === 'closed') return say(409, runClosed(String(owner.name)))
      const row = itemOf(request)
      if (refusalOf(row)) return say(403, String(refusalOf(row)))
      const steps = (body.steps ?? []) as Row[]
      const from = ['failed', 'blocked', 'passed', 'skipped'].find((status) => steps.some((step) => step.status === status))
      ;(row.results as Row[]).unshift(result(20 + base.writes.length, String(body.status ?? from), 0, {
        notes: body.notes ?? null, duration_minutes: body.duration_minutes ?? null, steps, recorded_by_name: actor.full_name,
      }))
      return respond(201, itemDetail(request))
    }, 'POST'],
    [at(`${onResult}/files`), (request) => {
      const name = /filename="([^"]+)"/.exec(request.route.request().postDataBuffer()?.toString('utf8') ?? '')?.[1] ?? 'file'
      base.writes.push({ line: `POST ${request.path}`, body: { file: name } })
      if (runOf(request).state === 'closed') return say(409, filesClosed(String(runOf(request).name)))
      if (name.startsWith('infected')) return say(422, malwareIn(name))
      const made = file(`9f550000-0000-4000-8000-0000000001${String(base.writes.length).padStart(2, '0')}`, name, 2_048, {
        uploaded_by_name: actor.full_name, uploaded_at: isoAgo(0), can_remove: true,
      })
      ;(resultOf(request).files as Row[]).push(made)
      return respond(201, { ...made, result_id: resultOf(request).id })
    }, 'POST'],
    [at('/files/[0-9a-f-]+'), (request) => (
      request.path.endsWith(FILE.log) ? respondRaw('10:00 total 41.99\n', 'text/plain') : respondRaw(SCREENSHOT, 'image/png')
    )],
    [at('/files/[0-9a-f-]+'), (request) => {
      recordIn(base.writes, request)
      for (const one of itemsOf(request).flatMap((row) => row.results as Row[])) one.files = (one.files as Row[]).filter((held) => held.id !== segment(request, 7))
      return respond(204)
    }, 'DELETE'],
    [at(`${onResult}/defect-draft`), (request) => {
      const row = itemsOf(request).find((one) => (one.results as Row[]).includes(resultOf(request))) as Row
      const failed = resultOf(request)
      return {
        title: String(row.case_title), severity: 'P2', component: 'Checkout', jira_project_key: 'PAY', jira_refusal: null, always_reviewed: actor.role === 'TESTER',
        description: [
          `Test case: ${row.case_title} (version 1)`, `Run: ${runOf(request).name} of the test plan ${TM_PLAN_NAME}`, 'Release: Release 2.4', 'Build: 2.4.0-rc1',
          'Environment: Staging', '', 'Steps:', '1. Open the basket (passed)', '2. Compare the total with the receipt (failed)', '   Expected: Both show the same amount',
          '', 'Notes:', String(failed.notes ?? ''), '', `Files on the result: ${(failed.files as Row[]).map((one) => one.file_name).join(', ')}`,
        ].join('\n'),
      }
    }],
    [at(`${onResult}/linkable-defects`), (request) => {
      const search = (request.url.searchParams.get('search') ?? '').toLowerCase()
      const held = (resultOf(request).defects as Row[]).map((one) => one.id)
      return {
        items: openDefects.filter((one) => !held.includes(one.id) && `${one.title} ${one.jira_key ?? ''}`.toLowerCase().includes(search))
          .map((one) => ({ ...one, same_case: one.id === DEFECT.filed })),
      }
    }],
    [at(`${onResult}/defects`), (request) => {
      const body = recordIn(base.writes, request)
      const held = resultOf(request).defects as Row[]
      if (held.some((one) => one.title === body.title)) return say(409, 'This result already has an open defect with this title.')
      const made = defect(`9f560000-0000-4000-8000-0000000001${String(base.writes.length).padStart(2, '0')}`, String(body.title), {
        severity: body.severity, waits_for_review: actor.role === 'TESTER' || body.file_in_jira === true || ['P0', 'P1'].includes(String(body.severity)),
      })
      held.push(linked(made, String(actor.full_name), true))
      return respond(201, held[held.length - 1])
    }, 'POST'],
    [at(`${onResult}/defects/link`), (request) => {
      const body = recordIn(base.writes, request)
      const held = resultOf(request).defects as Row[]
      held.push(linked(openDefects.find((one) => one.id === body.defect_id) as Row, String(actor.full_name), true))
      return respond(201, held[held.length - 1])
    }, 'POST'],
    [at(`${onResult}/defects/[0-9a-f-]+`), (request) => {
      recordIn(base.writes, request)
      const from = resultOf(request)
      from.defects = (from.defects as Row[]).filter((one) => one.id !== segment(request, 9))
      return respond(204)
    }, 'DELETE'],
    [at('/items/[0-9a-f-]+'), (request) => itemDetail(request)],
    [at('/items'), (request) => {
      const status = request.url.searchParams.get('status')
      const search = (request.url.searchParams.get('search') ?? '').toLowerCase()
      const whose = request.url.searchParams.get('assigned_to')
      const theirs = (row: Row) => !whose || (whose === 'none' ? !row.assigned_to_id : row.assigned_to_id === (whose === 'me' ? me.id : whose))
      return page(itemsOf(request).filter((row) => (
        (!status || statusOf(row) === status) && theirs(row) && String(row.case_title).toLowerCase().includes(search)
      )).map(itemRow), 50)
    }],
    [at('/assign-options'), (request) => {
      const rows = itemsOf(request)
      return {
        people: [me, TOM, { id: '9f540000-0000-4000-8000-000000000002', name: OTHER_EDITOR.name }],
        suites: [{ suite_name: 'Checkout', cases: rows.length, unassigned: rows.filter((row) => !row.assigned_to_id).length }],
      }
    }],
    [at('/assign'), (request) => {
      const body = recordIn(base.writes, request)
      const owner = runOf(request)
      closeMeanwhile(owner)
      if (owner.state === 'closed') return say(409, noAssigning(String(owner.name)))
      const person = [me, TOM].find((one) => one.id === body.assignee_id) ?? { id: null, name: null }
      const ids = body.run_item_ids as string[] | undefined
      const changed = itemsOf(request).filter((row) => (!ids || ids.includes(String(row.id))) && (row.assigned_to_id ?? null) !== person.id)
      for (const row of changed) Object.assign(row, { assigned_to_id: person.id, assigned_to_name: person.name })
      return { assigned: changed.length, assignee_id: person.id, assignee_name: person.name }
    }, 'POST'],
    [at('/report'), (request) => reportOf(runOf(request))],
    [ENVIRONMENTS_API, (request) => {
      const body = recordIn(base.writes, request)
      const held = environments.find((one) => String(one.name).toLowerCase() === String(body.name).toLowerCase())
      if (held) return say(409, `This project already has an environment named "${held.name}".`)
      const made = { id: ENV.staging.replace(/1$/, '3'), project_id: PROJECT_ID, name: body.name, type: body.type, created_at: isoAgo(0) }
      environments.unshift(made)
      return respond(201, { ...made, runs: 0 })
    }, 'POST'],
    [ENVIRONMENTS_API, () => ({ items: environments.map((one) => ({ ...one, runs: runs.filter((row) => row.environment_id === one.id).length })) })],
    [new RegExp(`^${ENVIRONMENTS_API}/[0-9a-f-]+$`), (request) => {
      recordIn(base.writes, request)
      environments.splice(environments.findIndex((one) => one.id === segment(request, 5)), 1)
      return respond(204)
    }, 'DELETE'],
    [MY_EXECUTIONS_API, (request) => {
      const mine = runs.filter((row) => row.state === 'open').flatMap((row) => (items[String(row.id)] ?? []).filter((one) => one.assigned_to_id === me.id)
        .map((one) => ({
          run_item_id: one.id, case_title: one.case_title, suite_name: one.suite_name, status: statusOf(one), run_id: row.id, run_name: row.name,
          run_number: row.number, plan_id: TM_PLAN_ID, plan_name: TM_PLAN_NAME, project_id: PROJECT_ID, project_name: 'Checkout',
          environment_name: row.environment_name, release_name: row.release_name, build: row.build, assigned_at: isoAgo(1), assigned_by_name: 'Lena Lead',
        })))
      const toDo = mine.filter((row) => row.status === 'not_run')
      return { ...page(request.url.searchParams.get('to_do') === 'true' ? toDo : mine, 25), enabled: true, to_do: toDo.length }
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
    [at(''), (request) => {
      const body = recordIn(base.writes, request)
      const named = 'environment_id' in body ? { environment_name: environments.find((one) => one.id === body.environment_id)?.name ?? null } : {}
      return detail(Object.assign(runOf(request), body, named))
    }, 'PATCH'],
    [at(''), (request) => (runOf(request) ? detail(runOf(request)) : say(404, 'Run not found'))],
    ...base.handlers,
  ]
  return { ...base, handlers, runs, runItems: items }
}
