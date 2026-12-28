/**
 * W28 TCM-02 / TCM-05 (contract §2.2 frontend 14-15, §2.5 4) on the page.
 *
 *  - the Details toolbar (`Case actions`) renders first in the Details tab,
 *    only with lifecycle v2 on, TESTER+, one project and an authored case; the
 *    review line says whether this project requires review;
 *  - an edited-after-approval case is marked on its row's meta line and in the
 *    pane's subtitle (review on only);
 *  - Plans › Link Suite links the Active (approved / active) manual cases by
 *    default; `Also add cases that are not Approved or Active` adds the other non-retired
 *    ones; a deprecated / archived case is never linked; a row without
 *    `lifecycle_status` counts as not Active; the toast names what was left
 *    out; nothing Active says how to link the others;
 *  - Plans' items table: `#`, `Test Case`, `Status`, `Ran against`, `Actions`
 *    (Status stays index 2), and the version's steps open in a row under the
 *    item.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  useAuditLog,
  usePlanItems,
  useTestCaseHistory,
  useTestCases,
  useTestPlans,
} from '@/hooks/useTestManagement'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore, type User } from '@/store/authStore'
import type { ManagedTestCase, PaginatedResponse, TestCaseVersion, TestPlan, TestPlanItem } from '@/types/test-management'
import TestManagementPage, { TestCasesTab } from './TestManagementPage'

vi.mock('@/store/projectStore', () => {
  // W13 (deliberate set-up): `projects` as the real store always has it (the Views bar reads
  // the project's name from it, in All Projects too).
  const state = { activeProjectId: 'project-1', activeProject: { id: 'project-1', name: 'Project One' }, projects: [] }
  return {
    ALL_PROJECTS_ID: '__ALL__',
    useProjectStore: Object.assign((selector: (s: typeof state) => unknown) => selector(state), { subscribe: () => () => undefined }),
  }
})
// Every feature on but test plan runs: a plan with them is in TestManagementPage.plan-runs.test.tsx.
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: (key: string) => key !== 'test_plan_runs' }))
// W13 (deliberate set-up): the page's new reads (library health, the owner list, saved views) stubbed idle.
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useTestManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useTestManagement')>(),
  useAuditLog: vi.fn(),
  useTestCases: vi.fn(),
  useTestPlans: vi.fn(),
  usePlanItems: vi.fn(),
  useTestCaseHistory: vi.fn(),
  useUsers: () => ({ data: [] }),
}))
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('@/hooks/useNow', () => ({ useNow: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('@/hooks/useDataFreshness', () => ({ useDataFreshness: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...actual,
    testManagementService: {
      ...actual.testManagementService,
      listSuites: vi.fn(),
      getSuiteCases: vi.fn(),
      addPlanItem: vi.fn(),
      addPlanItems: vi.fn(),
      pinPlanItemsToLatest: vi.fn(),
      updatePlan: vi.fn(),
      getPlanHistory: vi.fn(),
    },
  }
})

const service = vi.mocked(testManagementService)

function signIn(role: string) {
  const user: User = {
    id: 'u-1', email: 'qa@example.test', username: 'qa', full_name: 'QA', role,
    is_active: true, must_change_password: false, avatar_color: null,
  }
  act(() => useAuthStore.setState({ user }))
}

function base(overrides: Partial<ManagedTestCase>): ManagedTestCase {
  return {
    id: 'case-x', project_id: 'project-1', title: 'x', test_type: 'functional', priority: 'high',
    severity: 'major', test_suite_id: null, status: 'draft', version: 1, is_automated: false,
    automation_status: 'not_automated', ai_generated: false, source: 'managed', author_id: 'u-author',
    allowed_actions: ['activate', 'request_review'], reason_required_actions: [], review_required: false,
    created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-09T00:00:00Z', ...overrides,
  }
}

const DRAFT = base({ id: 'c-1', title: 'Verify refund email' })
const EDITED = base({
  id: 'c-2', title: 'Sign in with SSO', status: 'active', version: 7, review_required: true,
  edited_after_approval: true, edited_since_approval_version: 6, allowed_actions: ['request_review', 'flag_stale'],
  reason_required_actions: ['flag_stale'],
})
const AUTOMATION = base({ id: 'auto-1', title: 'checkout_spec.ts › pays', source: 'automation', allowed_actions: [] })

function mockCases(items: ManagedTestCase[]) {
  const page: PaginatedResponse<ManagedTestCase> = { items, total: items.length, page: 1, size: 25, pages: 1 }
  vi.mocked(useTestCases).mockImplementation(() => ({
    data: page, error: undefined, isLoading: false, isValidating: false, mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTestCases>))
}

function renderTab({ lifecycleV2 = true, projectId = 'project-1' as string | null } = {}) {
  return render(
    <MemoryRouter initialEntries={['/test-management']}>
      <Routes>
        <Route path="/test-management" element={<TestCasesTab followAiTask={vi.fn()} projectId={projectId} lifecycleV2={lifecycleV2} />} />
      </Routes>
    </MemoryRouter>,
  )
}

const row = (id: string) => document.querySelector(`tr[data-case-row="${id}"]`) as HTMLTableRowElement
const pane = (title: string) => screen.getByRole('complementary', { name: title })

describe('/test-management: the Status moves in the Details tab (W28)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    signIn('TESTER')
    vi.mocked(useAuditLog).mockReturnValue({ data: undefined } as ReturnType<typeof useAuditLog>)
    vi.mocked(useTestCaseHistory).mockReturnValue(
      { data: undefined, isLoading: false, error: undefined, mutate: vi.fn() } as unknown as ReturnType<typeof useTestCaseHistory>,
    )
    mockCases([DRAFT, EDITED, AUTOMATION])
  })
  afterEach(() => {
    act(() => useAuthStore.setState({ user: null }))
  })

  it('renders the toolbar first in the Details tab with the review line (v2 on, TESTER, one project, authored)', () => {
    renderTab()
    fireEvent.click(row(DRAFT.id))
    const toolbar = within(pane(DRAFT.title)).getByRole('group', { name: 'Case actions' })
    expect(within(toolbar).getAllByRole('button').map((b) => b.textContent)).toEqual(['Make active', 'Request review', 'Clone', 'Edit'])
    expect(within(pane(DRAFT.title)).getByText('Review is optional in this project.')).toBeInTheDocument()
    // First thing above the details.
    const details = toolbar.closest('[data-case-status-control]')?.parentElement as HTMLElement
    expect(details.firstElementChild?.contains(toolbar)).toBe(true)
  })

  it('has no Status moves with lifecycle v2 off, for an automation row, for a viewer, or in All Projects', () => {
    let view = renderTab({ lifecycleV2: false })
    fireEvent.click(row(DRAFT.id))
    expect(within(pane(DRAFT.title)).queryByRole('button', { name: 'Make active' })).toBeNull()
    expect(within(pane(DRAFT.title)).queryByText(/^Review is/)).toBeNull()
    view.unmount()

    view = renderTab()
    fireEvent.click(row(AUTOMATION.id))
    expect(within(pane(AUTOMATION.title)).queryByRole('group', { name: 'Case actions' })).toBeNull()
    view.unmount()

    signIn('VIEWER')
    view = renderTab()
    fireEvent.click(row(DRAFT.id))
    expect(within(pane(DRAFT.title)).queryByRole('group', { name: 'Case actions' })).toBeNull()
    view.unmount()

    signIn('QA_LEAD')
    renderTab({ projectId: null })
    fireEvent.click(row(DRAFT.id))
    expect(within(pane(DRAFT.title)).queryByRole('group', { name: 'Case actions' })).toBeNull()
  })

  it('marks an edited-after-approval case on its row and in the pane, with Request review first', () => {
    renderTab()
    expect(row(EDITED.id)).toHaveTextContent('edited after approval')
    expect(row(DRAFT.id)).not.toHaveTextContent('edited after approval')
    fireEvent.click(row(EDITED.id))
    const editedPane = pane(EDITED.title)
    expect(editedPane.querySelector('[data-edited-after-approval-mark]')).toHaveTextContent('edited after approval')
    expect(editedPane.querySelector('[data-edited-after-approval]')).toHaveTextContent('Edited after approval (since v6; now v7).')
    expect(within(editedPane).getByText('Review is required before Active in this project.')).toBeInTheDocument()
    const toolbar = within(editedPane).getByRole('group', { name: 'Case actions' })
    expect(within(toolbar).getAllByRole('button')[0]).toHaveTextContent('Request review')
  })

  it('hides the edited-after-approval mark when the project no longer requires review', () => {
    mockCases([{ ...EDITED, review_required: false, edited_after_approval: false }])
    renderTab()
    expect(row(EDITED.id)).not.toHaveTextContent('edited after approval')
  })
})

// ── Plans ────────────────────────────────────────────────────────────────

const PLAN: TestPlan = {
  id: 'plan-1', project_id: 'project-1', name: 'Release 2.4 regression', status: 'active', ai_generated: false,
  total_cases: 2, executed_cases: 1, passed_cases: 1, failed_cases: 0, blocked_cases: 0,
  created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', version: 4,
}
// item-1 is pinned to v1 and its case is at v2; item-2 is from before pinning (it follows the case).
const ITEMS: TestPlanItem[] = [
  {
    id: 'item-1', plan_id: 'plan-1', test_case_id: 'c-1aaaaaaa', order_index: 0, execution_status: 'passed', test_case_title: 'Pay by card',
    executed_at: '2026-10-05T00:00:00Z', executed_case_version: 1, case_version: 2, created_at: '2026-10-01T00:00:00Z',
    pinned_case_version: 1,
  },
  {
    id: 'item-2', plan_id: 'plan-1', test_case_id: 'c-2bbbbbbb', order_index: 1, execution_status: 'not_run', test_case_title: null,
    executed_case_version: null, case_version: 1, created_at: '2026-10-01T00:00:00Z',
  },
]

function suiteRow(id: string, lifecycle: string | undefined, source = 'manual') {
  return {
    id, test_name: id, suite_name: 'Checkout', status: 'passed', duration_ms: null, class_name: null, package_name: null,
    created_at: null, source, ...(lifecycle === undefined ? {} : { lifecycle_status: lifecycle }),
  }
}

function renderPlans() {
  return render(
    <MemoryRouter initialEntries={['/test-management?tab=plans']}>
      <Routes>
        <Route path="/test-management" element={<TestManagementPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

async function openPlan() {
  renderPlans()
  fireEvent.click(screen.getByText(PLAN.name))
  return await screen.findByRole('table')
}

async function linkSuite(includeNotActive = false) {
  await openPlan()
  fireEvent.click(screen.getByRole('button', { name: 'Link Suite' }))
  const form = await screen.findByRole('region', { name: 'Link Test Suite to Plan' })
  const select = await within(form).findByRole('combobox')
  fireEvent.change(select, { target: { value: 'Checkout' } })
  if (includeNotActive) fireEvent.click(within(form).getByRole('checkbox', { name: 'Also add cases that are not Approved or Active' }))
  fireEvent.click(within(form).getByRole('button', { name: 'Link Suite' }))
}

describe('/test-management Plans (W28)', () => {
  const history: TestCaseVersion[] = [
    { id: 'v-2', test_case_id: 'c-1aaaaaaa', version: 2, title: 'Refund v2', status: 'active', change_type: 'updated', created_at: '2026-10-06T00:00:00Z', steps: [{ step_number: 1, action: 'New step text', expected_result: 'New' }] },
    { id: 'v-1', test_case_id: 'c-1aaaaaaa', version: 1, title: 'Refund', status: 'active', change_type: 'created', created_at: '2026-10-01T00:00:00Z', steps: [{ step_number: 1, action: 'Old step text', expected_result: 'Old' }] },
  ]

  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    signIn('QA_ENGINEER')
    vi.mocked(useAuditLog).mockReturnValue({ data: undefined } as ReturnType<typeof useAuditLog>)
    mockCases([])
    vi.mocked(useTestPlans).mockReturnValue({
      data: { items: [PLAN], total: 1, page: 1, size: 10, pages: 1 }, isLoading: false, mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTestPlans>)
    vi.mocked(usePlanItems).mockReturnValue({ data: ITEMS, isLoading: false, mutate: vi.fn() } as unknown as ReturnType<typeof usePlanItems>)
    vi.mocked(useTestCaseHistory).mockImplementation((id?: string) => ({
      data: id ? history : undefined, isLoading: false, error: undefined, mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTestCaseHistory>))
    service.listSuites.mockResolvedValue([
      { suite_name: 'Checkout', test_count: 5, authored_count: 3, passed_count: 5, failed_count: 0, last_run_at: null, last_run_id: null, pass_rate: 100 },
      { suite_name: 'Cart', test_count: 8, authored_count: 0, passed_count: 8, failed_count: 0, last_run_at: null, last_run_id: null, pass_rate: 100 },
    ])
    service.addPlanItem.mockResolvedValue({} as TestPlanItem)
    service.addPlanItems.mockImplementation(async (_plan, ids) => ({ added: ids.length, already_in_plan: 0, not_found: 0, plan_version: 5 }))
    service.pinPlanItemsToLatest.mockResolvedValue({ updated: 1, already_current: 0, plan_version: 5 })
  })
  afterEach(() => {
    act(() => useAuthStore.setState({ user: null }))
  })

  it('the items table: #, Test Case, Status, Pinned to, Ran against, Actions (Status stays the third cell)', async () => {
    const table = await openPlan()
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      '#', 'Test Case', 'Status', 'Pinned to', 'Ran against', 'Actions',
    ])
    const first = within(table).getAllByRole('row')[1]
    expect(within(first).getAllByRole('cell')[2]).toHaveTextContent('Passed')
  })

  it('D-62 / S-E-3: a plan row names its case and its status in words, never an id slice or an enum', async () => {
    const table = await openPlan()
    const [, first, second] = within(table).getAllByRole('row')
    expect(within(first).getAllByRole('cell')[1]).toHaveTextContent(/^Pay by card$/)
    expect(within(second).getAllByRole('cell')[1]).toHaveTextContent(/^Deleted test case$/)
    expect(within(second).getAllByRole('cell')[2]).toHaveTextContent(/^Not run$/)
    expect(table.textContent).not.toMatch(/c-1aaaaa|c-2bbbbb|not_run|not run/)
  })

  it('a version button opens that version\'s steps in a row under the item, one at a time', async () => {
    const table = await openPlan()
    fireEvent.click(within(table).getByRole('button', { name: /^v1/ }))
    const versionRow = table.querySelector('[data-plan-item-version-row="item-1"]') as HTMLElement
    expect(versionRow).not.toBeNull()
    expect(versionRow.querySelector('td')).toHaveAttribute('colspan', '6')
    expect(versionRow).toHaveTextContent('Steps it ran against (v1)')
    expect(versionRow).toHaveTextContent('Old step text')
    expect(versionRow).not.toHaveTextContent('New step text')
    fireEvent.click(within(table).getByRole('button', { name: /^v1/ }))
    expect(table.querySelector('[data-plan-item-version-row]')).toBeNull()
  })

  it('TM-3 V4: the Pinned to cell says the pin and where the case is now; its button opens the steps to run', async () => {
    const table = await openPlan()
    const [, first, second] = within(table).getAllByRole('row')
    expect(within(first).getAllByRole('cell')[3]).toHaveTextContent(/^v1 · case now v2Update to latest$/)
    // An item from before pinning follows the case, and can be pinned to what the case reads now.
    expect(within(second).getAllByRole('cell')[3]).toHaveTextContent(/^follows the casePin to v1$/)

    fireEvent.click(within(table).getByRole('button', { name: 'Pinned to v1' }))
    const stepsRow = table.querySelector('[data-plan-item-version-row="item-1"]') as HTMLElement
    expect(stepsRow).toHaveTextContent('Steps to run (pinned v1)')
    expect(stepsRow).toHaveTextContent('Old step text')
    // One row under an item at a time: the version it ran replaces the version it is pinned to.
    fireEvent.click(within(table).getByRole('button', { name: /^v1/ }))
    expect(table.querySelectorAll('[data-plan-item-version-row]')).toHaveLength(1)
    expect(table.querySelector('[data-plan-item-version-row="item-1"]')).toHaveTextContent('Steps it ran against (v1)')
  })

  it('TM-3 V4: Update to latest sends that item only, re-reads the items and says what happened', async () => {
    const mutateItems = vi.fn()
    vi.mocked(usePlanItems).mockReturnValue({ data: ITEMS, isLoading: false, mutate: mutateItems } as unknown as ReturnType<typeof usePlanItems>)
    const table = await openPlan()
    fireEvent.click(within(table).getByRole('button', { name: 'Update to latest' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Now on the latest version of its case'))
    expect(service.pinPlanItemsToLatest.mock.calls).toEqual([['plan-1', ['item-1']]])
    expect(mutateItems).toHaveBeenCalled()
    // One pinned item behind: no Update all (it would say the same as the row's button).
    expect(document.querySelector('[data-plan-update-all]')).toBeNull()

    fireEvent.click(within(table).getByRole('button', { name: 'Pin to v1' }))
    await waitFor(() => expect(service.pinPlanItemsToLatest).toHaveBeenCalledTimes(2))
    expect(service.pinPlanItemsToLatest.mock.calls[1]).toEqual(['plan-1', ['item-2']])
  })

  it('TM-3 V4: a refused update shows the server sentence', async () => {
    service.pinPlanItemsToLatest.mockRejectedValue({ response: { status: 404, data: { detail: 'Item not found' } } })
    const table = await openPlan()
    fireEvent.click(within(table).getByRole('button', { name: 'Update to latest' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Item not found'))
  })

  it('TM-3 V4: Update all to latest asks first, then sends the pinned items that are behind (never an unpinned one)', async () => {
    const items: TestPlanItem[] = [
      ITEMS[0],
      { ...ITEMS[0], id: 'item-3', test_case_id: 'c-3', test_case_title: 'Refund', pinned_case_version: 2, case_version: 5 },
      { ...ITEMS[0], id: 'item-4', test_case_id: 'c-4', test_case_title: 'Void', pinned_case_version: 3, case_version: 3 },
      ITEMS[1],
    ]
    vi.mocked(usePlanItems).mockReturnValue({ data: items, isLoading: false, mutate: vi.fn() } as unknown as ReturnType<typeof usePlanItems>)
    service.pinPlanItemsToLatest.mockResolvedValue({ updated: 2, already_current: 0, plan_version: 5 })
    await openPlan()
    fireEvent.click(screen.getByRole('button', { name: 'Update all to latest (2)' }))
    const confirm = await screen.findByTestId('plan-update-all-confirm')
    expect(confirm).toHaveTextContent("Update 2 test cases to the latest version of their case? Testers then run the steps as they read now. The plan's history keeps the versions they were pinned to.")
    expect(service.pinPlanItemsToLatest).not.toHaveBeenCalled()       // the first click sends nothing
    fireEvent.click(within(confirm).getByRole('button', { name: 'Update all' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('2 test cases are now on their latest version'))
    expect(service.pinPlanItemsToLatest.mock.calls).toEqual([['plan-1', ['item-1', 'item-3']]])
    await waitFor(() => expect(screen.queryByTestId('plan-update-all-confirm')).toBeNull())
  })

  it('TM-3 V4: a viewer reads the pins and is offered no button that moves one', async () => {
    signIn('VIEWER')
    const table = await openPlan()
    const [, first, second] = within(table).getAllByRole('row')
    expect(within(first).getAllByRole('cell')[3]).toHaveTextContent(/^v1 · case now v2$/)
    expect(within(second).getAllByRole('cell')[3]).toHaveTextContent(/^follows the case$/)
    expect(screen.queryByRole('button', { name: 'Update to latest' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Pin to/ })).toBeNull()
  })

  it('TM-3 V1: History shows the plan\'s versions in place of its test cases, and Test cases brings them back', async () => {
    service.getPlanHistory.mockResolvedValue([
      {
        id: 'pv-4', plan_id: 'plan-1', version: 4, name: PLAN.name, status: 'active', tags: [], item_count: 2, change_type: 'items_added',
        changed_fields: [], changed_by_name: 'Tess Tester', source: 'person', created_at: '2026-10-04T00:00:00Z',
        item_changes: { added: { count: 1, items: [{ test_case_id: 'c-1aaaaaaa', test_case_title: 'Pay by card', pinned_case_version: 1 }] } },
      },
    ])
    await openPlan()
    const views = document.querySelector('[data-plan-views]') as HTMLElement
    expect(within(views).getAllByRole('button').map((b) => b.textContent)).toEqual(['Test cases', 'Historyv4'])
    fireEvent.click(within(views).getByRole('button', { name: /^History/ }))
    const card = await waitFor(() => {
      const found = document.querySelector('[data-plan-history-version="4"]') as HTMLElement
      expect(found).not.toBeNull()
      return found
    })
    expect(card).toHaveTextContent('v4 — test cases added')
    expect(card).toHaveTextContent('Added 1 test case: Pay by card (v1)')
    expect(screen.queryByRole('table')).toBeNull()
    expect(service.getPlanHistory).toHaveBeenCalledWith('plan-1')
    fireEvent.click(within(views).getByRole('button', { name: 'Test cases' }))
    expect(await screen.findByRole('table')).toBeInTheDocument()
  })

  it('TM-3 V1: a status change names the plan version it was made on; a stale one re-reads the list and says so', async () => {
    const mutatePlans = vi.fn()
    vi.mocked(useTestPlans).mockReturnValue({
      data: { items: [PLAN], total: 1, page: 1, size: 10, pages: 1 }, isLoading: false, mutate: mutatePlans,
    } as unknown as ReturnType<typeof useTestPlans>)
    service.updatePlan.mockResolvedValueOnce({ ...PLAN, status: 'completed', version: 5 })
    renderPlans()
    const select = screen.getByDisplayValue('active')
    fireEvent.change(select, { target: { value: 'completed' } })
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Status updated'))
    expect(service.updatePlan.mock.calls).toEqual([['plan-1', { status: 'completed', expected_version: 4 }]])

    mutatePlans.mockClear()
    service.updatePlan.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { current_version: 6, expected_version: 4, message: 'Test plan changed; refresh before saving edits' } } },
    })
    fireEvent.change(select, { target: { value: 'archived' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      'This plan changed since the list was read. The list has been refreshed: try again.',
    ))
    expect(mutatePlans).toHaveBeenCalled()
  })

  it('D-61: the Link Suite form names Approved and Active, and each option counts authored cases, not run tests', async () => {
    await openPlan()
    fireEvent.click(screen.getByRole('button', { name: 'Link Suite' }))
    const form = await screen.findByRole('region', { name: 'Link Test Suite to Plan' })
    expect(form).toHaveTextContent("Adds the suite's Approved and Active authored cases to this plan.")
    expect(form).toHaveTextContent('Deprecated and Archived cases are never added.')
    expect(form).not.toHaveTextContent('(the others when you tick the box)')
    const select = await within(form).findByRole('combobox')
    const options = within(select).getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['— Select a suite —', 'Checkout (3 authored cases)', 'Cart (no authored cases)'])
    expect(within(form).getByRole('checkbox', { name: 'Also add cases that are not Approved or Active' })).not.toBeChecked()
  })

  it('Link Suite links only the Active cases by default and says how many were left out', async () => {
    service.getSuiteCases.mockResolvedValue({
      items: [
        suiteRow('m-active', 'active'), suiteRow('m-approved', 'approved'), suiteRow('m-draft', 'draft'),
        suiteRow('m-deprecated', 'deprecated'), suiteRow('m-unknown', undefined), suiteRow('auto-1', undefined, 'automation'),
      ],
      total: 6, page: 1, pages: 1, size: 500,
    } as never)
    await linkSuite()
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    // TM-3 V1: ONE request for the suite (one plan version), never one per case.
    expect(service.addPlanItems.mock.calls).toEqual([['plan-1', ['m-active', 'm-approved']]])
    expect(service.addPlanItem).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('Linked 2 test cases from "Checkout" · 2 not Approved or Active left out')
  })

  it('TM-3 V1: Link Suite says what the plan already held and what is gone, from the answer', async () => {
    service.getSuiteCases.mockResolvedValue({
      items: [suiteRow('m-1', 'active'), suiteRow('m-2', 'active'), suiteRow('m-3', 'approved'), suiteRow('m-draft', 'draft')],
      total: 4, page: 1, pages: 1, size: 500,
    } as never)
    service.addPlanItems.mockResolvedValue({ added: 1, already_in_plan: 1, not_found: 1, plan_version: 5 })
    await linkSuite()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      'Linked 1 test case from "Checkout" · 1 already in the plan · 1 no longer in the project · 1 not Approved or Active left out',
    ))
  })

  it('TM-3 V1: a refused Link Suite shows the server sentence', async () => {
    service.getSuiteCases.mockResolvedValue({ items: [suiteRow('m-1', 'active')], total: 1, page: 1, pages: 1, size: 500 } as never)
    service.addPlanItems.mockRejectedValue({ response: { status: 403, data: { detail: 'Requires TESTER or above' } } })
    await linkSuite()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Requires TESTER or above'))
  })

  it('the box adds the non-retired others; a retired case is never linked', async () => {
    service.getSuiteCases.mockResolvedValue({
      items: [suiteRow('m-active', 'active'), suiteRow('m-draft', 'draft'), suiteRow('m-archived', 'archived'), suiteRow('m-unknown', undefined)],
      total: 4, page: 1, pages: 1, size: 500,
    } as never)
    await linkSuite(true)
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    expect(service.addPlanItems.mock.calls).toEqual([['plan-1', ['m-active', 'm-draft', 'm-unknown']]])
    expect(toast.success).toHaveBeenCalledWith('Linked 3 test cases from "Checkout"')
  })

  it('links as before when every manual case is Active (no suffix)', async () => {
    service.getSuiteCases.mockResolvedValue({
      items: [suiteRow('m-1', 'active'), suiteRow('m-2', 'active')], total: 2, page: 1, pages: 1, size: 500,
    } as never)
    await linkSuite()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Linked 2 test cases from "Checkout"'))
  })

  it('nothing Active: says how to link the others and links nothing', async () => {
    service.getSuiteCases.mockResolvedValue({
      items: [suiteRow('m-draft', 'draft'), suiteRow('m-deprecated', 'deprecated')], total: 2, page: 1, pages: 1, size: 500,
    } as never)
    await linkSuite()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      'No Approved or Active cases in "Checkout". Tick "Also add cases that are not Approved or Active" to add the others.',
    ))
    expect(service.addPlanItems).not.toHaveBeenCalled()
  })
})
