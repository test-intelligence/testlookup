/**
 * /test-management Cases: the "New Test Case" form (CreateCaseModal).
 *
 * What the reader types is what is created: the one request body, the refusal
 * of a too-short title, the step list, and a failed save that loses nothing.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest'

import { useLibraryHealth } from '@/hooks/useTestLibrary'
import { useAuditLog, useTestCases } from '@/hooks/useTestManagement'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import type { ManagedTestCase } from '@/types/test-management'
import { TestCasesTab } from './TestManagementPage'

const members = vi.hoisted(() => ({ asked: [] as Array<string | null> }))

vi.mock('@/services/permissionsService', async () => (await import('@/test/projectRoleMocks')).sameRoleInEveryProject())
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useTestManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useTestManagement')>(),
  useAuditLog: vi.fn(),
  useTestCases: vi.fn(),
}))
vi.mock('@/hooks/useUserManagement', () => ({
  useProjectMembers: (projectId: string | null) => {
    members.asked.push(projectId)
    return {
      data: projectId === 'project-2' ? [{ user_id: 'u-ben', username: 'ben', full_name: 'Ben Ode' }] : [
        { user_id: 'u-zoe', username: 'zoe', full_name: 'Zoe Quinn' },
        { user_id: 'u-amir', username: 'amir', full_name: null },
        { user_id: 'u-mia', username: 'mia', full_name: 'Mia Lopez' },
      ],
    }
  },
}))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('@/hooks/useNow', () => ({ useNow: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('@/hooks/useDataFreshness', () => ({ useDataFreshness: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

const mutateCases = vi.fn()
const mutateHealth = vi.fn()

const casesOf = (projectId: string) => (
  <MemoryRouter initialEntries={['/test-management']}>
    <Routes>
      <Route path="/test-management" element={<TestCasesTab followAiTask={vi.fn()} projectId={projectId} lifecycleV2 />} />
    </Routes>
  </MemoryRouter>
)

function openForm() {
  render(casesOf('project-1'))
  fireEvent.click(screen.getByRole('button', { name: 'New test case from catalog toolbar' }))
  return within(form() as HTMLElement)
}

const form = () => screen.queryByRole('region', { name: 'New Test Case' })
const type = (element: HTMLElement, value: string) => fireEvent.change(element, { target: { value } })
const actions = () => screen.getAllByPlaceholderText('Action') as HTMLInputElement[]
const results = () => screen.getAllByPlaceholderText('Expected result') as HTMLInputElement[]
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Create Test Case' }))

describe('New Test Case', () => {
  let createCase: MockInstance<typeof testManagementService.createCase>

  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    members.asked.length = 0
    act(() => useAuthStore.setState({ user: { id: 'u-lead', role: 'QA_LEAD' } as never }))
    vi.mocked(useAuditLog).mockReturnValue({ data: undefined } as ReturnType<typeof useAuditLog>)
    vi.mocked(useTestCases).mockReturnValue({
      data: { items: [], total: 0, page: 1, size: 25, pages: 0 },
      error: undefined, isLoading: false, isValidating: false, mutate: mutateCases,
    } as unknown as ReturnType<typeof useTestCases>)
    vi.mocked(useLibraryHealth).mockReturnValue(
      { data: undefined, error: undefined, isLoading: false, mutate: mutateHealth } as unknown as ReturnType<typeof useLibraryHealth>,
    )
    createCase = vi.spyOn(testManagementService, 'createCase').mockResolvedValue({ id: 'case-new' } as ManagedTestCase)
  })
  afterEach(() => {
    vi.restoreAllMocks()
    act(() => useAuthStore.setState({ user: null }))
  })

  it('creates the case the reader described, then re-reads the list and the health and closes', async () => {
    const ui = openForm()
    type(ui.getByLabelText('Title *'), '  Refund a partial order  ')
    type(ui.getByLabelText('Test Type'), 'e2e')
    type(ui.getByLabelText('Priority'), 'critical')
    type(ui.getByLabelText('Assignee (optional)'), 'u-mia')
    type(ui.getByLabelText('Feature Area'), 'Payments')
    type(ui.getByLabelText('Suite Name'), 'RefundSuite')
    type(ui.getByLabelText('Objective'), 'Money goes back')
    type(ui.getByLabelText('Preconditions'), 'A paid order')
    type(actions()[0], 'Open the order')
    type(results()[0], 'The order is shown')
    fireEvent.click(ui.getByRole('button', { name: 'Add Step' }))
    type(actions()[1], 'Refund one line')
    type(ui.getByLabelText('Overall Expected Result'), 'One line refunded')
    type(ui.getByLabelText('Test Data'), 'order-77')
    type(ui.getByLabelText('Estimated Duration (min)'), '7.6')
    save()

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Test case created'))
    expect(createCase).toHaveBeenCalledTimes(1)
    expect(createCase).toHaveBeenCalledWith({
      project_id: 'project-1',
      title: 'Refund a partial order',
      test_type: 'e2e',
      priority: 'critical',
      assignee_id: 'u-mia',
      feature_area: 'Payments',
      suite_name: 'RefundSuite',
      objective: 'Money goes back',
      preconditions: 'A paid order',
      steps: [
        { step_number: 1, action: 'Open the order', expected_result: 'The order is shown' },
        { step_number: 2, action: 'Refund one line', expected_result: '' },
      ],
      expected_result: 'One line refunded',
      test_data: 'order-77',
      estimated_duration_minutes: 8,
      severity: 'medium',
      is_automated: false,
      automation_status: 'not_automated',
    })
    expect(mutateCases).toHaveBeenCalled()
    expect(mutateHealth).toHaveBeenCalled()
    expect(form()).toBeNull()
  })

  it('sends only the title and the defaults when nothing else is filled in: no empty strings, no blank step', async () => {
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'Tab')
    save()

    await waitFor(() => expect(createCase).toHaveBeenCalledTimes(1))
    // What JSON leaves out (undefined) is what the server never sees.
    expect(JSON.parse(JSON.stringify(createCase.mock.calls[0][0]))).toEqual({
      project_id: 'project-1',
      title: 'Tab',
      test_type: 'functional',
      priority: 'medium',
      steps: [],
      severity: 'medium',
      is_automated: false,
      automation_status: 'not_automated',
    })
    await waitFor(() => expect(form()).toBeNull())
  })

  it.each(['', 'ab', '  ab  '])('refuses the title %j (under 3 characters) before any request and keeps the form', (title) => {
    const ui = openForm()
    type(ui.getByLabelText('Feature Area'), 'Payments')
    type(ui.getByLabelText('Title *'), title)
    save()

    expect(toast.error).toHaveBeenCalledWith('Title must be at least 3 characters')
    expect(createCase).not.toHaveBeenCalled()
    expect(ui.getByLabelText('Feature Area')).toHaveValue('Payments')
  })

  it('an estimate under a minute is sent as one minute, never zero', async () => {
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'Quick check')
    type(ui.getByLabelText('Estimated Duration (min)'), '0.2')
    save()
    await waitFor(() => expect(createCase).toHaveBeenCalledTimes(1))
    expect(createCase.mock.calls[0][0]).toMatchObject({ estimated_duration_minutes: 1 })
    await waitFor(() => expect(form()).toBeNull())
  })

  it('removing a step keeps the others, renumbered from 1; the last step cannot be removed', async () => {
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'Three steps')
    // One step only: there is nothing to remove it with.
    const stepButtons = () => actions().map((input) => (input.parentElement?.parentElement as HTMLElement).querySelector('button'))
    expect(stepButtons()).toEqual([null])

    fireEvent.click(ui.getByRole('button', { name: 'Add Step' }))
    fireEvent.click(ui.getByRole('button', { name: 'Add Step' }))
    type(actions()[0], 'first')
    type(actions()[1], 'second')
    type(actions()[2], 'third')
    type(results()[2], 'third is done')
    fireEvent.click(stepButtons()[1] as HTMLButtonElement)

    expect(actions().map((input) => input.value)).toEqual(['first', 'third'])
    save()
    await waitFor(() => expect(createCase).toHaveBeenCalledTimes(1))
    expect(createCase.mock.calls[0][0].steps).toEqual([
      { step_number: 1, action: 'first', expected_result: '' },
      { step_number: 2, action: 'third', expected_result: 'third is done' },
    ])
    await waitFor(() => expect(form()).toBeNull())
  })

  it('numbers the saved steps 1, 2 when a step in the middle was left blank', async () => {
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'A gap in the steps')
    fireEvent.click(ui.getByRole('button', { name: 'Add Step' }))
    fireEvent.click(ui.getByRole('button', { name: 'Add Step' }))
    type(actions()[0], 'first')
    type(actions()[2], 'last')
    save()
    await waitFor(() => expect(form()).toBeNull())
    const steps = createCase.mock.calls[0][0].steps as Array<{ step_number: number; action: string }>
    expect(steps.map((step) => step.action)).toEqual(['first', 'last'])
    expect(steps.map((step) => step.step_number)).toEqual([1, 2])
  })

  it('a refused save says so and keeps every typed value, ready to try again; the list is not re-read', async () => {
    createCase.mockRejectedValueOnce(new Error('500'))
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'Refund a partial order')
    type(actions()[0], 'Open the order')
    save()

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to create test case'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(mutateCases).not.toHaveBeenCalled()
    expect(ui.getByLabelText('Title *')).toHaveValue('Refund a partial order')
    expect(actions()[0]).toHaveValue('Open the order')

    // The same form saves on the second try.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Create Test Case' })).toBeEnabled())
    save()
    await waitFor(() => expect(form()).toBeNull())
    expect(createCase).toHaveBeenCalledTimes(2)
    expect(createCase.mock.calls[1]).toEqual(createCase.mock.calls[0])
  })

  it('a second click while the save is in flight creates nothing more', async () => {
    let answer: (value: ManagedTestCase) => void = () => undefined
    createCase.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'Only once')
    save()

    const saving = await screen.findByRole('button', { name: /Saving…/ })
    expect(saving).toBeDisabled()
    fireEvent.click(saving)
    expect(createCase).toHaveBeenCalledTimes(1)
    await act(async () => { answer({ id: 'case-new' } as ManagedTestCase) })
    expect(form()).toBeNull()
  })

  it('typed text survives a switch to another project, but not the assignee, who is no member there', async () => {
    const view = render(casesOf('project-1'))
    fireEvent.click(screen.getByRole('button', { name: 'New test case from catalog toolbar' }))
    const ui = within(form() as HTMLElement)
    type(ui.getByLabelText('Title *'), 'Refund a partial order')
    type(ui.getByLabelText('Assignee (optional)'), 'u-mia')
    view.rerender(casesOf('project-2'))
    expect(ui.getByLabelText('Assignee (optional)')).toHaveDisplayValue('Unassigned')
    save()
    await waitFor(() => expect(form()).toBeNull())
    expect(createCase.mock.calls[0][0]).toMatchObject({ project_id: 'project-2', title: 'Refund a partial order', assignee_id: undefined })
  })

  it('Cancel closes the form and sends nothing', () => {
    const ui = openForm()
    type(ui.getByLabelText('Title *'), 'Never mind')
    fireEvent.click(ui.getByRole('button', { name: 'Cancel' }))
    expect(form()).toBeNull()
    expect(createCase).not.toHaveBeenCalled()
  })

  it("offers this project's members as assignees, by name (the username when there is none)", () => {
    const ui = openForm()
    const options = within(ui.getByLabelText('Assignee (optional)')).getAllByRole('option') as HTMLOptionElement[]
    expect(options.map((option) => [option.textContent, option.value])).toEqual([
      ['Unassigned', ''], ['amir', 'u-amir'], ['Mia Lopez', 'u-mia'], ['Zoe Quinn', 'u-zoe'],
    ])
    expect(new Set(members.asked)).toEqual(new Set(['project-1']))
  })
})
