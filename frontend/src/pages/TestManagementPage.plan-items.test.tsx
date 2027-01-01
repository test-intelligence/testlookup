/**
 * /test-management Plans, an open plan: recording an execution, and what Link
 * Suite does when a read or a link fails (TestManagementPage.status.test.tsx
 * holds which cases it links).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { TestPlan, TestPlanItem } from '@/types/test-management'
import TestManagementPage from './TestManagementPage'

vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: () => false }))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    testManagementService: {
      ...real.testManagementService,
      listPlans: vi.fn(), getPlanItems: vi.fn(), removePlanItem: vi.fn(), executeItem: vi.fn(),
      listSuites: vi.fn(), getSuiteCases: vi.fn(), addPlanItem: vi.fn(), addPlanItems: vi.fn(),
    },
  }
})

const service = vi.mocked(testManagementService)

const PLAN: TestPlan = {
  id: 'plan-1', project_id: 'project-1', name: 'Sprint 42 regression', status: 'active', ai_generated: false,
  total_cases: 2, executed_cases: 0, passed_cases: 0, failed_cases: 0, blocked_cases: 0,
  created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z',
}
const item = (id: string, title: string, overrides: Partial<TestPlanItem> = {}): TestPlanItem => ({
  id, plan_id: 'plan-1', test_case_id: `case-of-${id}`, order_index: 0, execution_status: 'not_run',
  test_case_title: title, created_at: '2026-10-01T00:00:00Z', ...overrides,
})
const authored = (id: string) => ({ id, test_name: id, source: 'manual', lifecycle_status: 'active' })
const suiteCases = (items: Array<Record<string, unknown>>, total = items.length) =>
  ({ items, total, page: 1, pages: 1, size: 500 }) as never
const refusal = (status: number) => ({ response: { status, data: { detail: 'no' } } })
/** What the one bulk request answers (TM-3 V1: Link Suite is ONE request and ONE plan version). */
const linked = (added: number, already_in_plan = 0, not_found = 0) =>
  ({ added, already_in_plan, not_found, plan_version: 2 }) as never

/** The plan's card, opened on its items. */
async function openPlan() {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={['/test-management?tab=plans']}>
        <Routes>
          <Route path="/test-management" element={<TestManagementPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
  const heading = await screen.findByRole('heading', { name: PLAN.name })
  fireEvent.click(heading)
  const card = heading.closest('.card') as HTMLElement
  await within(card).findByRole('button', { name: 'Link Suite' })
  return card
}

// The first match is the row's own cell; an open "Record result" choice under it names the case again.
const itemRow = (title: string) => screen.getAllByText(title)[0].closest('tr') as HTMLElement
const statusOf = (title: string) => within(itemRow(title)).getAllByRole('cell')[2]
/** Issue 981: "Record result" opens the choice under the row; a result there is what records it. */
const recordChoice = (title: string) => screen.getByRole('group', { name: `Record a result for ${title}` })
const record = (title: string, result: string) => {
  fireEvent.click(within(itemRow(title)).getByRole('button', { name: 'Record result' }))
  fireEvent.click(within(recordChoice(title)).getByRole('button', { name: result }))
}
const linkForm = () => screen.queryByRole('region', { name: 'Link Test Suite to Plan' })
const linkButton = () => within(linkForm() as HTMLElement).getByRole('button', { name: 'Link Suite' })

async function chooseSuite(name = 'Checkout') {
  const card = await openPlan()
  fireEvent.click(within(card).getByRole('button', { name: 'Link Suite' }))
  fireEvent.change(await within(linkForm() as HTMLElement).findByRole('combobox'), { target: { value: name } })
  fireEvent.click(linkButton())
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  act(() => {
    useAuthStore.setState({ user: { id: 'u-qa', role: 'TESTER' } as never })
    useProjectStore.setState({ activeProjectId: 'project-1', activeProject: { id: 'project-1', name: 'One' } as never })
  })
  service.listPlans.mockResolvedValue({ items: [PLAN], total: 1, page: 1, size: 10, pages: 1 })
  service.getPlanItems.mockResolvedValue([item('i-1', 'Pay by card'), item('i-2', 'Pay by voucher')])
  service.listSuites.mockResolvedValue([{ suite_name: 'Checkout', authored_count: 2 }, { suite_name: 'Cart', authored_count: 1 }] as never)
})
afterEach(() => {
  act(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: 'all', activeProject: null })
  })
})

describe('an open plan: recording an execution', () => {
  it('one click on "Record result" records nothing: it offers the four results, and Cancel closes it', async () => {
    await openPlan()
    // The row no longer carries one-click result buttons that look like status chips.
    for (const old of ['passed', 'failed', 'blocked']) expect(within(itemRow('Pay by voucher')).queryByRole('button', { name: old })).toBeNull()
    fireEvent.click(within(itemRow('Pay by voucher')).getByRole('button', { name: 'Record result' }))

    expect(service.executeItem).not.toHaveBeenCalled()
    expect(within(recordChoice('Pay by voucher')).getAllByRole('button').map((button) => button.textContent)).toEqual(['Passed', 'Failed', 'Blocked', 'Skipped', 'Cancel'])
    fireEvent.click(within(recordChoice('Pay by voucher')).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('group', { name: 'Record a result for Pay by voucher' })).toBeNull()
    expect(service.executeItem).not.toHaveBeenCalled()
  })

  it.each(['passed', 'failed', 'blocked', 'skipped'])('"%s" is recorded for that case, and the plan and its counts are read back', async (result) => {
    service.executeItem.mockResolvedValue(item('i-2', 'Pay by voucher'))
    await openPlan()
    service.getPlanItems.mockResolvedValue([item('i-1', 'Pay by card'), item('i-2', 'Pay by voucher', { execution_status: result })])
    service.listPlans.mockResolvedValue({ items: [{ ...PLAN, executed_cases: 1 }], total: 1, page: 1, size: 10, pages: 1 })
    const label = result[0].toUpperCase() + result.slice(1)
    record('Pay by voucher', label)

    await waitFor(() => expect(statusOf('Pay by voucher')).toHaveTextContent(label))
    expect(service.executeItem.mock.calls).toEqual([['plan-1', 'i-2', { execution_status: result }]])
    expect(statusOf('Pay by card')).toHaveTextContent('Not run')
    expect(await screen.findByText('1/2 executed')).toBeInTheDocument()
    expect(toast.success).toHaveBeenCalledWith('Execution recorded')
    // Recorded: the choice closes.
    expect(screen.queryByRole('group', { name: 'Record a result for Pay by voucher' })).toBeNull()
  })

  it.each([
    ['the server sentence', refusal(409), 'no'],
    ['a sentence of its own without one', new Error('network'), 'Failed to record execution'],
  ])('a refused execution says %s, once, keeps the status, and only its own buttons waited', async (_name, refused, said) => {
    let refuse: (reason: unknown) => void = () => undefined
    service.executeItem.mockReturnValueOnce(new Promise((_, reject) => { refuse = reject }))
    await openPlan()
    record('Pay by card', 'Failed')
    for (const button of within(itemRow('Pay by card')).getAllByRole('button', { name: 'Record result' })) expect(button).toBeDisabled()
    for (const button of within(recordChoice('Pay by card')).getAllByRole('button')) expect(button).toBeDisabled()
    expect(within(itemRow('Pay by voucher')).getByRole('button', { name: 'Record result' })).toBeEnabled()
    await act(async () => { refuse(refused) })

    expect(vi.mocked(toast.error).mock.calls).toEqual([[said]])
    expect(toast.success).not.toHaveBeenCalled()
    expect(statusOf('Pay by card')).toHaveTextContent('Not run')
    // Refused: the choice stays open for another try.
    expect(within(recordChoice('Pay by card')).getByRole('button', { name: 'Failed' })).toBeEnabled()
    expect(service.getPlanItems).toHaveBeenCalledTimes(1)
    expect(service.listPlans).toHaveBeenCalledTimes(1)
  })

  it('a plan without cases says how to add them', async () => {
    service.getPlanItems.mockResolvedValue([])
    const card = await openPlan()
    expect(within(card).getByText('No test cases in this plan yet. Link a suite or add test cases.')).toBeInTheDocument()
    expect(service.getPlanItems).toHaveBeenCalledWith('plan-1')
  })

  it('a failed read of the items does not say the plan has none', async () => {
    service.getPlanItems.mockRejectedValue(refusal(500))
    const card = await openPlan()
    expect(within(card).queryByText(/No test cases in this plan yet/)).toBeNull()
    service.getPlanItems.mockResolvedValue([item('i-1', 'Pay by card')])
    fireEvent.click(within(within(card).getByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await within(card).findByText('Pay by card')).toBeInTheDocument()
  })
})

describe('an open plan: taking a test case out (issue 964)', () => {
  const remove = (title: string) => within(itemRow(title)).queryByRole('button', { name: `Remove ${title} from the plan` })
  const confirm = () => screen.getByTestId('plan-item-remove-confirm')

  it('asks first, then removes that case and reads the plan again', async () => {
    service.removePlanItem.mockResolvedValue(undefined)
    await openPlan()
    fireEvent.click(remove('Pay by voucher') as HTMLElement)
    expect(confirm()).toHaveTextContent('Remove Pay by voucher from the plan?')
    expect(service.removePlanItem).not.toHaveBeenCalled()
    service.getPlanItems.mockResolvedValue([item('i-1', 'Pay by card')])
    fireEvent.click(within(confirm()).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(screen.queryByText('Pay by voucher')).toBeNull())
    expect(service.removePlanItem).toHaveBeenCalledWith('plan-1', 'i-2')
    expect(toast.success).toHaveBeenCalledWith('Removed from the plan')
  })

  it('a refusal keeps the case in the list and says so', async () => {
    service.removePlanItem.mockRejectedValue(refusal(409))
    await openPlan()
    fireEvent.click(remove('Pay by voucher') as HTMLElement)
    fireEvent.click(within(confirm()).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(itemRow('Pay by voucher')).toBeInTheDocument()
  })
})

describe('an open plan: Link Suite', () => {
  it('links the chosen suite of this project in ONE request, and says what it added and what the plan already held', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([authored('m-1'), authored('m-2'), authored('m-3')]))
    service.addPlanItems.mockResolvedValue(linked(2, 1))
    await chooseSuite()
    await waitFor(() => expect(linkForm()).toBeNull())
    expect(service.listSuites).toHaveBeenCalledWith('project-1')
    expect(service.getSuiteCases.mock.calls).toEqual([['Checkout', 'project-1', { size: 500 }]])
    expect(service.addPlanItems.mock.calls).toEqual([['plan-1', ['m-1', 'm-2', 'm-3']]])
    expect(service.addPlanItem).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('Linked 2 test cases from "Checkout" · 1 already in the plan')
    expect(toast.error).not.toHaveBeenCalled()
    // The plan's items and its counts are read again.
    await waitFor(() => expect(service.getPlanItems).toHaveBeenCalledTimes(2))
    expect(service.listPlans).toHaveBeenCalledTimes(2)
  })

  it('one case reads "1 test case"; a suite over the 500 cap says some may be missing', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([authored('m-1')], 501))
    service.addPlanItems.mockResolvedValue(linked(1))
    await chooseSuite()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Linked 1 test case from "Checkout"'))
    expect(toast).toHaveBeenCalledWith(
      'Note: this suite has more cases than the bulk-link cap (500). Some may need to be added manually.', { icon: '⚠' },
    )
  })

  it('a suite of automation rows only has nothing to link: it says so and the form stays', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([{ id: 'a-1', test_name: 'a', source: 'automation' }]))
    await chooseSuite()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('No managed test cases found in this suite to link'))
    expect(service.addPlanItems).not.toHaveBeenCalled()
    // Within the cap: no note about it.
    expect(toast).not.toHaveBeenCalled()
    await waitFor(() => expect(linkButton()).toBeEnabled())
  })

  it('a suite whose every case is retired has nothing to link, and is not told to tick the box for them', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([
      { ...authored('m-1'), lifecycle_status: 'deprecated' }, { ...authored('m-2'), lifecycle_status: 'archived' },
    ]))
    await chooseSuite()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('No managed test cases found in this suite to link'))
    expect(service.addPlanItems).not.toHaveBeenCalled()
  })

  it('a suite whose cases cannot be read links nothing and can be tried again', async () => {
    service.getSuiteCases.mockRejectedValue({ response: { status: 500 } })
    await chooseSuite('Cart')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to link suite'))
    expect(service.addPlanItems).not.toHaveBeenCalled()
    expect(toast.success).not.toHaveBeenCalled()
    await waitFor(() => expect(linkButton()).toBeEnabled())
    expect(within(linkForm() as HTMLElement).getByRole('combobox')).toHaveValue('Cart')
  })

  it('cases the project no longer has are counted, beside what was linked', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([authored('m-1'), authored('m-2'), authored('m-3')]))
    service.addPlanItems.mockResolvedValue(linked(1, 0, 2))
    await chooseSuite()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Linked 1 test case from "Checkout" · 2 no longer in the project'))
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('a refused request links nothing, says the server sentence, and the suite can be linked again', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([authored('m-1')]))
    service.addPlanItems.mockRejectedValue({ response: { status: 403, data: { detail: 'Requires TESTER or above' } } })
    await chooseSuite()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Requires TESTER or above'))
    expect(toast.success).not.toHaveBeenCalled()
    await waitFor(() => expect(linkButton()).toBeEnabled())
    expect(service.getPlanItems).toHaveBeenCalledTimes(1)
  })

  it('a request that fails without a sentence says the link failed', async () => {
    service.getSuiteCases.mockResolvedValue(suiteCases([authored('m-1')]))
    service.addPlanItems.mockRejectedValue(new Error('Network Error'))
    await chooseSuite()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to link suite'))
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('a failed list of suites says so and leaves nothing to link', async () => {
    service.listSuites.mockRejectedValue(refusal(500))
    const card = await openPlan()
    fireEvent.click(within(card).getByRole('button', { name: 'Link Suite' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load suites'))
    const options = within(await within(linkForm() as HTMLElement).findByRole('combobox')).getAllByRole('option')
    expect(options.map((option) => option.textContent)).toEqual(['— Select a suite —'])
    expect(linkButton()).toBeDisabled()
  })

  it('Cancel closes the form and links nothing', async () => {
    const card = await openPlan()
    fireEvent.click(within(card).getByRole('button', { name: 'Link Suite' }))
    fireEvent.change(await within(linkForm() as HTMLElement).findByRole('combobox'), { target: { value: 'Checkout' } })
    fireEvent.click(within(linkForm() as HTMLElement).getByRole('button', { name: 'Cancel' }))
    expect(linkForm()).toBeNull()
    expect(service.getSuiteCases).not.toHaveBeenCalled()
  })
})
