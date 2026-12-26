/** TM-5: one test plan run and its test cases, for the tests of the run screens. */
import type { TestPlanRunDetail, TestPlanRunItem, TestPlanRunItemDetail } from '@/types/test-management'

export const RUN_ID = '9f500000-0000-4000-8000-000000000001'
export const PLAN_ID = '9f500000-0000-4000-8000-0000000000aa'

export const counts = (over: Partial<TestPlanRunDetail['counts']> = {}) => ({
  total: 4, not_run: 2, passed: 1, failed: 1, blocked: 0, skipped: 0, ...over,
})

export const planRun = (over: Partial<TestPlanRunDetail> = {}): TestPlanRunDetail => ({
  id: RUN_ID, project_id: 'pr-1', plan_id: PLAN_ID, plan_name: 'Release regression', number: 2, name: 'Run 2', state: 'open',
  source: 'person', current: true, plan_version: 3, release_id: null, release_name: null, build: '2.4.0-rc1', counts: counts(),
  created_by_name: 'Tess Tester', created_at: '2026-12-20T09:00:00Z', closed_by_name: null, closed_at: null,
  new_cases: 0, result_count: 2, ...over,
})

export const runItem = (n: number, title: string, over: Partial<TestPlanRunItem> = {}): TestPlanRunItem => ({
  id: `9f500000-0000-4000-8000-00000000010${n}`, run_id: RUN_ID, plan_item_id: `pi-${n}`, test_case_id: `case-${n}`, case_title: title,
  suite_name: 'Checkout', case_version: 3, current_version: 3, status: 'not_run', result_count: 0, failed_steps: 0, ...over,
})

export const runItemDetail = (n: number, title: string, over: Partial<TestPlanRunItemDetail> = {}): TestPlanRunItemDetail => ({
  ...runItem(n, title), run_state: 'open', recorded: true, objective: null, preconditions: 'A signed-in customer', test_data: null,
  expected_result: 'The order is paid', results: [], next_not_run_id: null,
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
