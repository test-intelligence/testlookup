/**
 * /test-management Plans: the plan list's writes and failures: New Plan, a
 * status change, the Word / PDF export, the pager, a clone (TM-6), and an AI plan
 * whose progress cannot be read.
 *
 * The real hooks run on a fresh SWR cache over a stubbed service, so "the list
 * is re-read" is a second `listPlans` request.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { PaginatedResponse, TestPlan } from '@/types/test-management'
import TestManagementPage from './TestManagementPage'

vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: () => false }))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), loading: vi.fn() }),
}))
vi.mock('@/services/testCaseFoldersService', () => ({ testCaseFoldersService: { clonePlan: vi.fn() } }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    testManagementService: {
      ...real.testManagementService,
      listPlans: vi.fn(), getPlan: vi.fn(), createPlan: vi.fn(), updatePlan: vi.fn(), getPlanItems: vi.fn(),
      downloadPlanWord: vi.fn(), downloadPlanPdf: vi.fn(), aiCreatePlanAsync: vi.fn(), aiTaskStatus: vi.fn(),
    },
  }
})

const service = vi.mocked(testManagementService)
const clonePlan = vi.mocked(testCaseFoldersService.clonePlan)

function plan(overrides: Partial<TestPlan> = {}): TestPlan {
  return {
    id: 'plan-1', project_id: 'project-1', name: 'Sprint 42 regression', status: 'draft', ai_generated: false,
    total_cases: 10, executed_cases: 4, passed_cases: 3, failed_cases: 1, blocked_cases: 0,
    created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', ...overrides,
  }
}
const pageOf = (items: TestPlan[], overrides: Partial<PaginatedResponse<TestPlan>> = {}): PaginatedResponse<TestPlan> =>
  ({ items, total: items.length, page: 1, size: 10, pages: 1, ...overrides })

function selectProject(id: string, name = id) {
  act(() => useProjectStore.setState({ activeProjectId: id, activeProject: id === 'all' ? null : ({ id, name } as never) }))
}

function renderPlans(query = '') {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={[`/test-management?tab=plans${query}`]}>
        <Routes>
          <Route path="/test-management" element={<TestManagementPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}

const card = async (name = 'Sprint 42 regression') =>
  (await screen.findByRole('heading', { name })).closest('.card') as HTMLElement
const planForm = () => screen.queryByRole('region', { name: 'New Test Plan' })
const type = (label: string, value: string) =>
  fireEvent.change(within(planForm() as HTMLElement).getByLabelText(label), { target: { value } })
const createPlan = () => fireEvent.click(within(planForm() as HTMLElement).getByRole('button', { name: 'Create Plan' }))

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  act(() => useAuthStore.setState({ user: { id: 'u-qa', role: 'QA_ENGINEER' } as never }))
  selectProject('project-1', 'Project One')
  service.listPlans.mockResolvedValue(pageOf([plan()]))
  service.getPlanItems.mockResolvedValue([])
})
afterEach(() => {
  act(() => useAuthStore.setState({ user: null }))
  selectProject('all')
})

describe('Plans: Clone (TM-6)', () => {
  const COPY = plan({ id: 'plan-2', name: 'Copy of Sprint 42 regression', executed_cases: 0, passed_cases: 0, failed_cases: 0, cloned_from_id: 'plan-1' })
  const open = async (name?: string) => fireEvent.click(within(await card(name)).getByRole('heading'))

  it('sends one request, reads the list again and opens the new plan, which names its original', async () => {
    service.getPlan.mockResolvedValue(plan())
    clonePlan.mockImplementation(async () => {
      service.listPlans.mockResolvedValue(pageOf([COPY, plan()]))
      return COPY
    })
    renderPlans()
    await open()
    expect(document.querySelector('[data-cloned-from]')).toBeNull()
    fireEvent.click(within(await card()).getByRole('button', { name: 'Clone' }))
    const copy = await card(COPY.name)
    expect(clonePlan.mock.calls).toEqual([['plan-1']])
    expect(toast.success).toHaveBeenCalledWith('Copy of Sprint 42 regression created as a draft')
    await waitFor(() => expect(copy.querySelector('[data-cloned-from]')).toHaveTextContent('Cloned from Sprint 42 regression'))
    expect(service.getPlan).toHaveBeenCalledWith('plan-1')
    expect(service.getPlanItems).toHaveBeenLastCalledWith('plan-2')
    // The plan that was open has closed: one plan is open at a time.
    expect(within(await card()).queryByRole('button', { name: 'Clone' })).toBeNull()
  })

  it('says why it was refused, and the list stays as it is', async () => {
    clonePlan.mockRejectedValue({ response: { status: 403, data: { detail: 'Requires at least TESTER role' } } })
    renderPlans()
    await open()
    fireEvent.click(within(await card()).getByRole('button', { name: 'Clone' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Requires at least TESTER role'))
    expect(service.listPlans).toHaveBeenCalledTimes(1)
    expect(within(await card()).getByRole('button', { name: 'Clone' })).toBeEnabled()
  })

  it('is not offered to a viewer', async () => {
    act(() => useAuthStore.setState({ user: { id: 'u-v', role: 'VIEWER' } as never }))
    renderPlans()
    await open()
    expect(await screen.findByRole('button', { name: 'Word' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clone' })).toBeNull()
  })
})

describe('Plans: a link to one plan (TM-4 A1)', () => {
  const OLD = plan({ id: '5b1f6c1e-7f0a-4c55-9a53-0d6f0d1f9a90', name: 'Sprint 7 regression' })

  it('shows that plan, open, wherever it is in the list; Show all plans goes back to the list', async () => {
    service.getPlan.mockResolvedValue(OLD)
    renderPlans('&plan=5b1f6c1e-7f0a-4c55-9a53-0d6f0d1f9a90')
    expect(within(await card(OLD.name)).getByRole('button', { name: 'Clone' })).toBeInTheDocument()
    expect(service.getPlan).toHaveBeenCalledWith('5b1f6c1e-7f0a-4c55-9a53-0d6f0d1f9a90')
    expect(service.getPlanItems).toHaveBeenCalledWith('5b1f6c1e-7f0a-4c55-9a53-0d6f0d1f9a90')
    expect(screen.queryByRole('heading', { name: 'Sprint 42 regression' })).toBeNull()
    expect(document.querySelector('[data-linked-plan]')).toHaveTextContent('Showing one plan.')

    fireEvent.click(screen.getByRole('button', { name: 'Show all plans' }))
    await card()
    expect(screen.queryByRole('heading', { name: OLD.name })).toBeNull()
    expect(document.querySelector('[data-linked-plan]')).toBeNull()
  })

  it('says when that plan cannot be read, with the way back to the list', async () => {
    service.getPlan.mockRejectedValue({ response: { status: 404, data: { detail: 'Test plan not found' } } })
    renderPlans('&plan=5b1f6c1e-7f0a-4c55-9a53-0d6f0d1f9a90')
    await waitFor(() => expect(service.getPlan).toHaveBeenCalled())
    expect(screen.queryByRole('heading', { name: 'Sprint 42 regression' })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: 'Show all plans' }))
    await card()
  })
})

describe('Plans: the list', () => {
  it('reads the project\'s plans ten at a time; Next page asks for the next ten', async () => {
    service.listPlans.mockImplementation(async (_project, params) => params?.page === 2
      ? pageOf([plan({ id: 'plan-11', name: 'Eleventh plan' })], { total: 11, page: 2, pages: 2 })
      : pageOf([plan()], { total: 11, pages: 2 }))
    renderPlans()
    await card()
    expect(service.listPlans.mock.calls).toEqual([['project-1', { page: 1, size: 10 }]])
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await card('Eleventh plan')
    expect(service.listPlans.mock.lastCall).toEqual(['project-1', { page: 2, size: 10 }])
    expect(screen.queryByRole('heading', { name: 'Sprint 42 regression' })).toBeNull()
  })

  it('a card counts what ran and what did not, and its bar is the share of all cases', async () => {
    renderPlans()
    const sprint = await card()
    expect(sprint).toHaveTextContent('3 passed')
    expect(sprint).toHaveTextContent('1 failed')
    expect(sprint).toHaveTextContent('6 not run')
    expect(sprint).toHaveTextContent('4/10 executed')
    expect(within(sprint).getByTitle('Passed: 3')).toHaveStyle({ width: '30%' })
    expect(within(sprint).getByTitle('Failed: 1')).toHaveStyle({ width: '10%' })
    expect(within(sprint).getByTitle('Not run')).toHaveStyle({ width: '60%' })
  })

  it('All Projects reads every project\'s plans and offers no new one', async () => {
    selectProject('all')
    service.listPlans.mockResolvedValue(pageOf([]))
    renderPlans()
    expect(await screen.findByText('No test plans found across all projects')).toBeInTheDocument()
    expect(service.listPlans).toHaveBeenCalledWith(null, { page: 1, size: 10 })
    expect(screen.queryByRole('button', { name: 'New Plan' })).toBeNull()
  })

  it('another project\'s plans replace the first project\'s', async () => {
    service.listPlans.mockImplementation(async (project) =>
      pageOf([project === 'project-2' ? plan({ id: 'plan-b', project_id: 'project-2', name: 'Plan of two' }) : plan()]))
    renderPlans()
    await card()
    selectProject('project-2', 'Project Two')
    await card('Plan of two')
    expect(screen.queryByRole('heading', { name: 'Sprint 42 regression' })).toBeNull()
  })

  it('a project switch starts at the new project\'s first page', async () => {
    service.listPlans.mockImplementation(async (project, params) => {
      if (project === 'project-1') return pageOf([plan({ name: `Page ${String(params?.page)}` })], { total: 11, page: Number(params?.page), pages: 2 })
      return params?.page === 1
        ? pageOf([plan({ id: 'plan-b', name: 'Plan of two' })])
        : pageOf([], { total: 1, page: 2, pages: 1 })
    })
    renderPlans()
    await card('Page 1')
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await card('Page 2')
    selectProject('project-2', 'Project Two')
    await waitFor(() => expect(service.listPlans.mock.lastCall?.[0]).toBe('project-2'))
    await waitFor(() => expect(document.querySelector('.animate-spin')).toBeNull())
    expect(screen.getByRole('heading', { name: 'Plan of two' })).toBeInTheDocument()
  })

  it('a failed plans read does not say there are none', async () => {
    service.listPlans.mockRejectedValue(new Error('500'))
    renderPlans()
    await waitFor(() => expect(service.listPlans).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(document.querySelector('.animate-spin')).toBeNull())
    expect(screen.queryByText('No test plans')).toBeNull()
    service.listPlans.mockResolvedValue(pageOf([plan()]))
    fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await card()).toBeInTheDocument()
  })

  // The days are stored as midnight UTC; this suite runs in America/Chicago.
  it('shows the planned days that were picked', async () => {
    service.listPlans.mockResolvedValue(pageOf([
      plan({ planned_start_date: '2026-11-02T00:00:00Z', planned_end_date: '2026-11-13T00:00:00Z' }),
    ]))
    renderPlans()
    const sprint = await card()
    expect(within(sprint).getByText(/^Start:/)).toHaveTextContent('Start: Nov 2, 2026')
    expect(within(sprint).getByText(/^End:/)).toHaveTextContent('End: Nov 13, 2026')
  })
})

describe('Plans: New Plan', () => {
  it('rejects reversed dates, focuses Planned End, then accepts a same-day plan', async () => {
    service.createPlan.mockResolvedValue(plan())
    renderPlans()
    await card()
    fireEvent.click(screen.getByRole('button', { name: 'New Plan' }))
    type('Plan Name *', 'Date validation')
    type('Planned Start', '2026-12-31')
    type('Planned End', '2026-12-01')
    createPlan()
    expect(screen.getByRole('alert')).toHaveTextContent('Planned end must be on or after planned start.')
    expect(screen.getByLabelText('Planned End')).toHaveFocus()
    expect(service.createPlan).not.toHaveBeenCalled()
    type('Planned End', '2026-12-31')
    createPlan()
    await waitFor(() => expect(service.createPlan).toHaveBeenCalledTimes(1))
    expect(service.createPlan.mock.calls[0][0]).toMatchObject({ planned_start_date: '2026-12-31', planned_end_date: '2026-12-31' })
  })

  it('creates the plan as typed in this project, empty of cases, then shows it in the list', async () => {
    service.createPlan.mockResolvedValue(plan({ id: 'plan-2', name: 'Release 9 smoke' }))
    renderPlans()
    await card()
    fireEvent.click(screen.getByRole('button', { name: 'New Plan' }))
    type('Plan Name *', '  Release 9 smoke ')
    type('Description', 'Before the release')
    type('Objective', 'No blocker left')
    type('Planned Start', '2026-11-02')
    type('Planned End', '2026-11-13')
    service.listPlans.mockResolvedValue(pageOf([plan({ id: 'plan-2', name: 'Release 9 smoke' }), plan()]))
    createPlan()

    await card('Release 9 smoke')
    expect(service.createPlan.mock.calls).toEqual([[{
      project_id: 'project-1',
      name: 'Release 9 smoke',
      description: 'Before the release',
      objective: 'No blocker left',
      planned_start_date: '2026-11-02',
      planned_end_date: '2026-11-13',
      status: 'draft',
      ai_generated: false,
      total_cases: 0, executed_cases: 0, passed_cases: 0, failed_cases: 0, blocked_cases: 0,
    }]])
    expect(toast.success).toHaveBeenCalledWith('Test plan created')
    await waitFor(() => expect(planForm()).toBeNull())
  })

  it('the empty list offers it too; a name alone sends no empty fields', async () => {
    service.listPlans.mockResolvedValue(pageOf([]))
    service.createPlan.mockResolvedValue(plan())
    renderPlans()
    const empty = (await screen.findByText('No test plans')).parentElement as HTMLElement
    fireEvent.click(within(empty).getByRole('button', { name: 'New Plan' }))
    type('Plan Name *', 'First plan')
    createPlan()
    await waitFor(() => expect(service.createPlan).toHaveBeenCalledTimes(1))
    const body = JSON.parse(JSON.stringify(service.createPlan.mock.calls[0][0])) as Record<string, unknown>
    expect(body).toMatchObject({ project_id: 'project-1', name: 'First plan', status: 'draft' })
    for (const field of ['description', 'objective', 'planned_start_date', 'planned_end_date']) expect(body).not.toHaveProperty(field)
    await waitFor(() => expect(planForm()).toBeNull())
  })

  it('a blank name is refused before any request', async () => {
    renderPlans()
    await card()
    fireEvent.click(screen.getByRole('button', { name: 'New Plan' }))
    type('Plan Name *', '   ')
    createPlan()
    expect(toast.error).toHaveBeenCalledWith('Name is required')
    expect(service.createPlan).not.toHaveBeenCalled()
    expect(planForm()).not.toBeNull()
  })

  it('a refused create says so, keeps the text, and leaves the list as it was', async () => {
    let refuse: (reason: Error) => void = () => undefined
    service.createPlan.mockReturnValueOnce(new Promise((_, reject) => { refuse = reject }))
    renderPlans()
    await card()
    fireEvent.click(screen.getByRole('button', { name: 'New Plan' }))
    type('Plan Name *', 'Release 9 smoke')
    createPlan()
    // One request only while it is in flight.
    const busy = within(planForm() as HTMLElement).getByRole('button', { name: /Creating…/ })
    expect(busy).toBeDisabled()
    await act(async () => { refuse(new Error('500')) })

    expect(toast.error).toHaveBeenCalledWith('Failed to create plan')
    expect(toast.success).not.toHaveBeenCalled()
    expect(within(planForm() as HTMLElement).getByLabelText('Plan Name *')).toHaveValue('Release 9 smoke')
    expect(within(planForm() as HTMLElement).getByRole('button', { name: 'Create Plan' })).toBeEnabled()
    expect(service.listPlans).toHaveBeenCalledTimes(1)
  })

  it('Cancel closes the form and sends nothing', async () => {
    renderPlans()
    await card()
    fireEvent.click(screen.getByRole('button', { name: 'New Plan' }))
    type('Plan Name *', 'Never mind')
    fireEvent.click(within(planForm() as HTMLElement).getByRole('button', { name: 'Cancel' }))
    expect(planForm()).toBeNull()
    expect(service.createPlan).not.toHaveBeenCalled()
  })
})

describe('Plans: a plan\'s status', () => {
  it('is saved for that plan and read back; the card does not open', async () => {
    service.listPlans
      .mockResolvedValueOnce(pageOf([plan(), plan({ id: 'plan-2', name: 'Other plan' })]))
      .mockResolvedValue(pageOf([plan(), plan({ id: 'plan-2', name: 'Other plan', status: 'in_progress' })]))
    service.updatePlan.mockResolvedValue(plan())
    renderPlans()
    const status = within(await card('Other plan')).getByRole('combobox')
    fireEvent.click(status)
    fireEvent.change(status, { target: { value: 'in_progress' } })
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Status updated'))
    expect(service.updatePlan.mock.calls).toEqual([['plan-2', { status: 'in_progress' }]])
    expect(within(await card('Other plan')).getByRole('combobox')).toHaveValue('in_progress')
    expect(within(await card()).getByRole('combobox')).toHaveValue('draft')
    expect(service.getPlanItems).not.toHaveBeenCalled()
  })

  it('a refused change says so and the plan keeps the status it has', async () => {
    service.updatePlan.mockRejectedValue(new Error('403'))
    renderPlans()
    const status = within(await card()).getByRole('combobox')
    fireEvent.change(status, { target: { value: 'completed' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to update status'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(status).toHaveValue('draft')
    expect(service.listPlans).toHaveBeenCalledTimes(1)
  })
})

describe('Plans: export', () => {
  it.each([
    ['Word', 'downloadPlanWord', 'downloadPlanPdf', 'WORD'],
    ['PDF', 'downloadPlanPdf', 'downloadPlanWord', 'PDF'],
  ] as const)('%s exports this plan, one export at a time; a failure names the format', async (label, wanted, other, format) => {
    let refuse: (reason: Error) => void = () => undefined
    service[wanted].mockReturnValueOnce(new Promise((_, reject) => { refuse = reject }))
    renderPlans()
    const sprint = await card()
    fireEvent.click(within(sprint).getByRole('heading', { name: 'Sprint 42 regression' }))
    fireEvent.click(within(sprint).getByRole('button', { name: label }))

    expect(service[wanted].mock.calls).toEqual([['plan-1']])
    expect(within(sprint).getByRole('button', { name: 'Exporting…' })).toBeDisabled()
    const second = within(sprint).getByTitle(label === 'Word' ? 'Export plan to PDF' : 'Export plan to Word')
    expect(second).toBeDisabled()
    await act(async () => { refuse(new Error('500')) })

    expect(toast.error).toHaveBeenCalledWith(`Failed to export plan as ${format}`)
    expect(within(sprint).getByRole('button', { name: label })).toBeEnabled()
    expect(second).toBeEnabled()
    expect(service[other]).not.toHaveBeenCalled()
  })
})

describe('Plans: an AI plan that cannot be followed', () => {
  afterEach(() => { vi.useRealTimers() })

  const aiButton = () => screen.getByRole('button', { name: 'AI Create Plan' })
  const nextPoll = () => act(async () => { await vi.advanceTimersByTimeAsync(3000) })

  async function startAiPlan() {
    renderPlans()
    await card()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    await act(async () => { fireEvent.click(aiButton()) })
  }

  it('gives up after three failed status reads in a row, without saying the plan failed', async () => {
    service.aiCreatePlanAsync.mockResolvedValue({ task_id: 't-9', status: 'queued' })
    service.aiTaskStatus.mockRejectedValue(new Error('502'))
    await startAiPlan()
    expect(aiButton()).toBeDisabled()
    await nextPoll()
    await nextPoll()
    expect(toast.error).not.toHaveBeenCalled()
    await nextPoll()
    expect(vi.mocked(toast.error).mock.calls).toEqual([
      ['Could not check on the test plan. Refresh the list in a moment.', { id: 'ai-plan-t-9' }],
    ])
    expect(aiButton()).toBeEnabled()
    // It stopped asking, and did not claim a plan.
    await nextPoll()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(3)
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('a read that answers starts the count again', async () => {
    service.aiCreatePlanAsync.mockResolvedValue({ task_id: 't-9', status: 'queued' })
    service.aiTaskStatus
      .mockRejectedValueOnce(new Error('502')).mockRejectedValueOnce(new Error('502'))
      .mockResolvedValueOnce({ task_id: 't-9', status: 'pending' })
      .mockRejectedValueOnce(new Error('502')).mockRejectedValueOnce(new Error('502'))
      .mockResolvedValueOnce({ task_id: 't-9', status: 'success' })
    await startAiPlan()
    for (let poll = 0; poll < 6; poll += 1) await nextPoll()
    expect(toast.error).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('AI built the test plan.', { id: 'ai-plan-t-9' })
    expect(service.listPlans).toHaveBeenCalledTimes(2)
  })

  it('a start request that never got an answer says so and follows nothing', async () => {
    service.aiCreatePlanAsync.mockRejectedValue(new Error('Network Error'))
    await startAiPlan()
    expect(toast.error).toHaveBeenCalledWith('Could not start the test plan. Try again.')
    expect(toast.loading).not.toHaveBeenCalled()
    await nextPoll()
    expect(service.aiTaskStatus).not.toHaveBeenCalled()
    expect(aiButton()).toBeEnabled()
  })

  it('a project switch stops the follow: no more reads, and the button works for the new project', async () => {
    service.aiCreatePlanAsync.mockResolvedValue({ task_id: 't-9', status: 'queued' })
    service.aiTaskStatus.mockResolvedValue({ task_id: 't-9', status: 'pending' })
    await startAiPlan()
    await nextPoll()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(1)
    await act(async () => { useProjectStore.setState({ activeProjectId: 'project-2', activeProject: { id: 'project-2', name: 'Two' } as never }) })
    await nextPoll()
    await nextPoll()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(1)
    await act(async () => { fireEvent.click(aiButton()) })
    expect(service.aiCreatePlanAsync.mock.calls).toEqual([[{ project_id: 'project-1' }], [{ project_id: 'project-2' }]])
  })
})

describe('Plans: a card\'s name and chevron are real buttons (issue 1000)', () => {
  it('each opens and closes the plan once, and says whether it is open', async () => {
    service.listPlans.mockResolvedValue(pageOf([plan()]))
    renderPlans()
    const own = await card()
    const name = () => within(own).getByRole('button', { name: 'Sprint 42 regression' })
    const chevron = () => within(own).getByRole('button', { name: /^(Show|Hide) Sprint 42 regression$/ })
    expect(name()).toHaveAttribute('aria-expanded', 'false')
    expect(name().className).toContain('hover:underline')
    expect(chevron()).toHaveAccessibleName('Show Sprint 42 regression')

    fireEvent.click(name())
    expect(name()).toHaveAttribute('aria-expanded', 'true')
    expect(chevron()).toHaveAccessibleName('Hide Sprint 42 regression')
    await waitFor(() => expect(service.getPlanItems).toHaveBeenCalledWith('plan-1'))

    fireEvent.click(chevron())
    expect(name()).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(chevron())
    expect(name()).toHaveAttribute('aria-expanded', 'true')
  })
})
