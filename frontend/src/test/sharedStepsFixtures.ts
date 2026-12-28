/** TM-6 L2: one project's shared steps for the vitests, as the server answers them. */
import type { SharedSteps, SharedStepsDetail, SharedStepsList, SharedStepsVersion, SharedStepUse } from '@/types/test-library'
import type { TestStep } from '@/types/test-management'

export const LOGIN_ID = '66666666-6666-4666-8666-666666666601'
export const LOGOUT_ID = '66666666-6666-4666-8666-666666666602'
export const CASE_IDS = [1, 2, 3, 4].map((n) => `77777777-7777-4777-8777-77777777770${n}`)

export const step = (step_number: number, action: string, expected_result = ''): TestStep => ({ step_number, action, expected_result })
export const LOGIN_STEPS = [step(1, 'Open the sign-in page', 'The form is shown'), step(2, 'Sign in')]
export const LONGER_STEPS = [...LOGIN_STEPS, step(3, 'Close the welcome message')]

export function sharedSteps(id: string, name: string, over: Partial<SharedSteps> = {}): SharedSteps {
  return {
    id, project_id: 'project-1', name, description: null, version: 1, step_count: 2, used_by: 0, outdated: 0,
    updated_at: '2026-12-01T10:00:00Z', updated_by_name: 'Priya Shah', ...over,
  }
}

export const LOGIN = sharedSteps(LOGIN_ID, 'Log in', { description: 'For every shop', version: 3, step_count: 3, used_by: 4, outdated: 2 })
export const LOGOUT = sharedSteps(LOGOUT_ID, 'Log out', { step_count: 1 })
export const SHARED_LIST: SharedStepsList = { project_id: 'project-1', items: [LOGIN, LOGOUT], max_blocks: 500 }

export const LOGIN_DETAIL: SharedStepsDetail = {
  ...LOGIN,
  steps: LONGER_STEPS,
  test_cases: [
    { id: CASE_IDS[0], title: 'Pay by card', status: 'active', version: 5, uses_versions: [1, 2], outdated: true },
    { id: CASE_IDS[1], title: 'Pay by cheque', status: 'deprecated', version: 2, uses_versions: [1], outdated: false },
    { id: CASE_IDS[2], title: 'Read the invoice', status: 'draft', version: 1, uses_versions: [3], outdated: false },
    { id: CASE_IDS[3], title: 'Return an order', status: 'draft', version: 7, uses_versions: [2], outdated: true },
  ],
}
export const LOGOUT_DETAIL: SharedStepsDetail = { ...LOGOUT, steps: [step(1, 'Log out')], test_cases: [] }

export const LOGIN_VERSIONS: SharedStepsVersion[] = [
  { version: 3, steps: LONGER_STEPS, change_summary: 'The message is new', changed_by_name: 'Priya Shah', created_at: '2026-12-01T10:00:00Z' },
  { version: 2, steps: LOGIN_STEPS, change_summary: 'Other words', changed_by_name: 'Priya Shah', created_at: '2026-11-15T10:00:00Z' },
  { version: 1, steps: LOGIN_STEPS, change_summary: null, changed_by_name: null, created_at: '2026-11-01T10:00:00Z' },
]

/** Steps as a test case holds them. */
export const from = (steps: readonly TestStep[], id = LOGIN_ID, version = 1): TestStep[] =>
  steps.map((one) => ({ ...one, shared_block_id: id, shared_block_version: version }))
export const numbered = (steps: readonly TestStep[]): TestStep[] => steps.map((one, index) => ({ ...one, step_number: index + 1 }))
export const LOGIN_USE: SharedStepUse = { id: LOGIN_ID, name: 'Log in', version: 1, step_count: 2, current_version: 3, removed: false }
