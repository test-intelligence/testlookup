/** TM-5: one test plan run and its test cases, for the tests of the run screens. */
import type {
  MyExecution, TestEnvironment, TestPlanRunDefect, TestPlanRunDetail, TestPlanRunFile, TestPlanRunItem, TestPlanRunItemDetail, TestPlanRunReport,
  TestPlanRunResult,
} from '@/types/test-management'

export const RUN_ID = '9f500000-0000-4000-8000-000000000001'
export const PLAN_ID = '9f500000-0000-4000-8000-0000000000aa'

export const counts = (over: Partial<TestPlanRunDetail['counts']> = {}) => ({
  total: 4, not_run: 2, passed: 1, failed: 1, blocked: 0, skipped: 0, ...over,
})

export const planRun = (over: Partial<TestPlanRunDetail> = {}): TestPlanRunDetail => ({
  id: RUN_ID, project_id: 'pr-1', plan_id: PLAN_ID, plan_name: 'Release regression', number: 2, name: 'Run 2', state: 'open',
  source: 'person', current: true, plan_version: 3, release_id: null, release_name: null, build: '2.4.0-rc1', counts: counts(),
  created_by_name: 'Tess Tester', created_at: '2026-12-20T09:00:00Z', closed_by_name: null, closed_at: null,
  new_cases: 0, result_count: 2, environment_id: null, environment_name: null, ...over,
})

export const runItem = (n: number, title: string, over: Partial<TestPlanRunItem> = {}): TestPlanRunItem => ({
  id: `9f500000-0000-4000-8000-00000000010${n}`, run_id: RUN_ID, plan_item_id: `pi-${n}`, test_case_id: `case-${n}`, case_title: title,
  suite_name: 'Checkout', case_version: 3, current_version: 3, status: 'not_run', result_count: 0, failed_steps: 0, ...over,
})

export const FILE_RULES = { extensions: ['jpg', 'log', 'png', 'txt'], max_bytes: 1024 * 1024, per_result: 3 }

export const runFile = (n: number, name: string, over: Partial<TestPlanRunFile> = {}): TestPlanRunFile => ({
  id: `file-${n}`, result_id: 'r1', file_name: name, media_type: name.endsWith('.png') ? 'image/png' : 'text/plain', size_bytes: 122_880,
  scan_status: 'clean', uploaded_by_name: 'Tess Tester', uploaded_at: '2026-12-20T10:05:00Z', can_remove: true, ...over,
})

export const runDefect = (n: number, title: string, over: Partial<TestPlanRunDefect> = {}): TestPlanRunDefect => ({
  id: `defect-${n}`, title, severity: 'P2', status: 'OPEN', waits_for_review: false, jira_key: null, jira_url: null,
  linked_by_name: 'Tess Tester', linked_at: '2026-12-20T10:10:00Z', can_remove: true, ...over,
})

export const runResult = (n: number, status: TestPlanRunResult['status'], over: Partial<TestPlanRunResult> = {}): TestPlanRunResult => ({
  id: `r${n}`, number: n, status, recorded_at: '2026-12-20T10:00:00Z', recorded_by_name: 'Tess Tester', source: 'person', case_version: 3,
  steps: [], files: [], defects: [], ...over,
})

export const runItemDetail = (n: number, title: string, over: Partial<TestPlanRunItemDetail> = {}): TestPlanRunItemDetail => ({
  ...runItem(n, title), run_state: 'open', recorded: true, objective: null, preconditions: 'A signed-in customer', test_data: null,
  expected_result: 'The order is paid', results: [], next_not_run_id: null, file_rules: FILE_RULES,
  steps: [
    { step_number: 1, action: 'Open the basket', expected_result: 'Two items' },
    { step_number: 2, action: 'Pay by card', expected_result: null },
  ],
  ...over,
})

export const listOf = <T,>(items: T[], over: { page?: number; pages?: number; total?: number; size?: number } = {}) =>
  ({ items, total: items.length, page: 1, size: 50, pages: 1, ...over })

export const refused = (status: number, text: string) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { isAxiosError: true, response: { status, data: { detail: text } } })

export const environment = (n: number, name: string, over: Partial<TestEnvironment> = {}): TestEnvironment => ({
  id: `env-${n}`, project_id: 'pr-1', name, type: 'test', runs: 0, created_at: '2026-12-01T09:00:00Z', ...over,
})

export const reportPerson = (over: Partial<TestPlanRunReport['people'][number]> = {}): TestPlanRunReport['people'][number] => ({
  user_id: 'u-1', name: 'Tess Tester', recorded: 2, passed: 1, failed: 1, blocked: 0, skipped: 0, assigned: 3, to_do: 1, ...over,
})

export const runReport = (over: Partial<TestPlanRunReport> = {}): TestPlanRunReport => ({
  run: planRun(), generated_at: '2026-12-20T12:00:00Z',
  suites: [{ suite_name: 'Checkout', counts: counts({ total: 3, not_run: 1 }) }, { suite_name: null, counts: counts({ total: 1, not_run: 1, passed: 0, failed: 0 }) }],
  suites_total: 2, people: [reportPerson()], unassigned_to_do: 1,
  environments: [{ run_id: RUN_ID, number: 2, name: 'Run 2', state: 'open', environment_name: null, counts: counts() }],
  burndown: [
    { at: '2026-12-20T09:00:00Z', remaining: 4 }, { at: '2026-12-20T10:00:00Z', remaining: 3 }, { at: '2026-12-20T12:00:00Z', remaining: 2 },
  ],
  problems: [runItem(2, 'Pay by voucher', { status: 'failed', result_count: 1, notes: 'Voucher refused', executed_by_name: 'Tess Tester', executed_at: '2026-12-20T10:30:00Z' })],
  problems_total: 1, ...over,
})

export const myExecution = (n: number, title: string, over: Partial<MyExecution> = {}): MyExecution => ({
  run_item_id: `9f500000-0000-4000-8000-00000000020${n}`, case_title: title, suite_name: 'Checkout', status: 'not_run', run_id: RUN_ID,
  run_name: 'Run 2', plan_name: 'Release regression', project_id: 'pr-1', project_name: 'Shop', environment_name: 'Staging', release_name: '2.4 GA',
  build: '2.4.0-rc1', assigned_at: '2026-12-20T09:15:00Z', assigned_by_name: 'Lea Lead', ...over,
})
