/**
 * TM-5: one test plan run. What each permission offers, recording step by
 * step, the note a failed step asks for, typed input that is not lost, a
 * closed run, and refusals in the server's own sentence, shown once.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const granted = vi.hoisted(() => ({ list: [] as string[] }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: (name: string) => granted.list.includes(name) }) }))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [] } }) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({
  testManagementService: {
    getPlanRun: vi.fn(), listPlanRunItems: vi.fn(), getPlanRunItem: vi.fn(), recordPlanRunResult: vi.fn(), updatePlanRun: vi.fn(),
    closePlanRun: vi.fn(), reopenPlanRun: vi.fn(), deletePlanRun: vi.fn(), addNewCasesToPlanRun: vi.fn(),
    getPlanRunAssignOptions: vi.fn(), assignPlanRunCases: vi.fn(), getPlanRunReport: vi.fn(), listTestEnvironments: vi.fn(),
    exportPlanResultsUrl: () => '/export',
  },
}))
vi.mock('@/components/testManagement/SignatureList', () => ({ default: () => null }))
// The chart kit draws nothing in jsdom.
vi.mock('@/components/charts/BurndownChart', () => ({ default: () => <div>The burndown</div> }))

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { testManagementService } from '@/services/testManagementService'
import { useProjectStore } from '@/store/projectStore'
import { LOGIN_STEPS, LOGIN_USE, from, numbered, step } from '@/test/sharedStepsFixtures'
import {
  PLAN_ID, RUN_ID, counts, environment, listOf, planRun, refused, reportPerson, runItem, runItemDetail, runReport, runResult,
} from '@/test/planRunMocks'
import RunPage from './RunPage'
import { ALL_RECORDED, FAILED_STEP_NEEDS_NOTE, NO_STEPS, RUNS_OFF_TITLE, STEPS_NOT_SAVED } from './planRunsModel'

const service = vi.mocked(testManagementService)
const onBack = vi.fn()
const onOpenRun = vi.fn()
const ALL = ['testplan.write', 'testplan.execute', 'testplan.schedule']
const ROWS = [
  runItem(1, 'Pay by card', { status: 'passed', result_count: 2, executed_by_name: 'Tess Tester', executed_at: '2026-12-20T10:00:00Z' }),
  runItem(2, 'Pay by voucher', { current_version: 5 }), runItem(3, 'Refund an order'),
]
const DETAILS = Object.fromEntries(ROWS.map((row, n) => [row.id, runItemDetail(n + 1, row.case_title, { ...row, next_not_run_id: n === 1 ? ROWS[2].id : null })]))

async function show(at: string | { pathname: string; state: unknown } = '/') {
  const view = render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={[at]}><RunPage runId={RUN_ID} onBack={onBack} onOpenRun={onOpenRun} /></MemoryRouter>
    </SWRConfig>,
  )
  await screen.findByRole('heading', { name: 'Run 2' })
  return view
}
const pane = () => document.querySelector('[data-run-execution]') as HTMLElement
async function openCase(title: string) {
  fireEvent.click(await screen.findByRole('button', { name: title }))
  await waitFor(() => expect(within(pane()).getByRole('heading', { name: 'Steps' })).toBeInTheDocument())
}
const stepButton = (n: number, name: string) => within(screen.getByRole('group', { name: `Step ${n}` })).getByRole('button', { name })
const resultButton = (name: string) => within(screen.getByRole('group', { name: 'Result' })).getByRole('button', { name })
const names = () => screen.queryAllByRole('button').map((b) => b.textContent?.trim()).filter((t) => ['Edit', 'Close run', 'Reopen', 'Delete'].includes(t ?? ''))

beforeEach(() => {
  vi.resetAllMocks()
  granted.list = [...ALL]
  service.getPlanRun.mockResolvedValue(planRun())
  service.listPlanRunItems.mockResolvedValue(listOf(ROWS))
  service.getPlanRunItem.mockImplementation(async (_run, id) => DETAILS[id])
})

describe('the run', () => {
  it('a run of a project that has them off says so, and offers the way back', async () => {
    service.getPlanRun.mockRejectedValue(refused(409, `${RUNS_OFF_TITLE}.`))
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <MemoryRouter><RunPage runId={RUN_ID} onBack={onBack} onOpenRun={onOpenRun} /></MemoryRouter>
      </SWRConfig>,
    )
    expect(await screen.findByText(RUNS_OFF_TITLE)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'All plans' }))
    expect(onBack).toHaveBeenCalledWith(null)
  })

  it('says what it is and how far it is', async () => {
    await show()
    expect(screen.getByText('The newest run of Release regression: the plan shows its results.')).toBeInTheDocument()
    expect(document.querySelector('[data-plan-run-progress]')).toHaveTextContent('2 of 4 run: 1 passed, 1 failed')
    const row = (await screen.findByRole('button', { name: 'Pay by voucher' })).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('v3, case now v5')
    expect(screen.getByRole('button', { name: 'Pay by card' }).closest('tr')).toHaveTextContent('2 results')
  })

  it.each([
    ['open', ALL, 2, ['Edit', 'Close run']],
    ['open', ALL, 0, ['Edit', 'Close run', 'Delete']],
    ['closed', ALL, 2, ['Reopen']],
    ['closed', ['testplan.write', 'testplan.execute'], 2, []],
    ['open', ['testplan.schedule'], 0, []],
    ['open', [], 0, []],
  ] as const)('%s, with %j and %i results, offers %j', async (state, permissions, results, expected) => {
    granted.list = [...permissions]
    service.getPlanRun.mockResolvedValue(planRun({ state, result_count: results, closed_at: state === 'closed' ? '2026-12-21T08:00:00Z' : null }))
    await show()
    expect(names()).toEqual(expected)
  })

  it('closing says what has no result, and a refusal is said in the form, which stays', async () => {
    service.closePlanRun.mockRejectedValueOnce(refused(409, '"Run 2" is already closed.')).mockResolvedValueOnce(planRun({ state: 'closed' }))
    await show()
    fireEvent.click(screen.getByRole('button', { name: 'Close run' }))
    const box = screen.getByTestId('plan-run-close')
    expect(box).toHaveTextContent('Close Run 2? 2 test cases have no result. Its results cannot change after that, unless it is reopened.')
    fireEvent.click(within(box).getByRole('button', { name: 'Close run' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('"Run 2" is already closed.')
    // The refusal means the page was out of date, so the run is read again.
    await waitFor(() => expect(service.getPlanRun.mock.calls.length).toBeGreaterThan(1))
    expect(toast.error).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByTestId('plan-run-close')).getByRole('button', { name: 'Close run' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Run 2 closed'))
    expect(service.closePlanRun.mock.calls).toEqual([[RUN_ID, undefined], [RUN_ID, undefined]])
  })

  it('closed by someone else meanwhile: the form is gone, so the refusal is one toast', async () => {
    service.closePlanRun.mockRejectedValueOnce(refused(409, '"Run 2" is already closed.'))
    await show()
    fireEvent.click(screen.getByRole('button', { name: 'Close run' }))
    service.getPlanRun.mockResolvedValue(planRun({ state: 'closed' }))
    fireEvent.click(within(screen.getByTestId('plan-run-close')).getByRole('button', { name: 'Close run' }))
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([['"Run 2" is already closed.']]))
    expect(screen.queryByTestId('plan-run-close')).not.toBeInTheDocument()
  })

  it('reopening needs a reason of three letters', async () => {
    service.getPlanRun.mockResolvedValue(planRun({ state: 'closed', closed_at: '2026-12-21T08:00:00Z', closed_by_name: 'Lea Lead' }))
    service.reopenPlanRun.mockResolvedValue(planRun())
    await show()
    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }))
    const send = screen.getByRole('button', { name: 'Reopen run' })
    fireEvent.change(screen.getByPlaceholderText('Reason'), { target: { value: ' ab ' } })
    expect(send).toBeDisabled()
    fireEvent.change(screen.getByPlaceholderText('Reason'), { target: { value: ' one more fix ' } })
    fireEvent.click(send)
    await waitFor(() => expect(service.reopenPlanRun.mock.calls).toEqual([[RUN_ID, 'one more fix']]))
  })

  it('deleting goes back to the plan and does not ask for the run again', async () => {
    service.getPlanRun.mockResolvedValue(planRun({ result_count: 0, counts: counts({ total: 3, not_run: 3, passed: 0, failed: 0 }) }))
    service.deletePlanRun.mockResolvedValue(undefined as never)
    await show()
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    const reads = service.getPlanRun.mock.calls.length
    fireEvent.click(within(screen.getByTestId('plan-run-delete')).getByRole('button', { name: 'Delete run' }))
    await waitFor(() => expect(onBack).toHaveBeenCalledWith(PLAN_ID))
    await act(async () => { await Promise.resolve() })
    expect(service.getPlanRun.mock.calls).toHaveLength(reads)
  })

  it('test cases the plan gained can be added', async () => {
    service.getPlanRun.mockResolvedValue(planRun({ new_cases: 1 }))
    service.addNewCasesToPlanRun.mockResolvedValue({ added: 1 } as never)
    await show()
    expect(screen.getByText('1 test case was added to the plan after this run was started.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add to this run' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('1 test case added to Run 2'))
  })

  it('a closed run does not offer them', async () => {
    service.getPlanRun.mockResolvedValue(planRun({ state: 'closed', closed_at: '2026-12-21T08:00:00Z', new_cases: 1 }))
    await show()
    expect(screen.queryByText('1 test case was added to the plan after this run was started.')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Add to this run' })).toBeNull()
  })

  it('a filter asks for that result from the first page', async () => {
    await show()
    expect(screen.queryByRole('button', { name: /^Blocked/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Not run 2' }))
    await waitFor(() => expect(service.listPlanRunItems).toHaveBeenLastCalledWith(RUN_ID, { page: 1, size: 50, status: 'not_run', search: undefined }))
  })

  it('goes to the last page there is when the filter got shorter', async () => {
    service.listPlanRunItems.mockImplementation(async (_run, { page = 1 } = {}) => (
      page === 1 ? listOf(ROWS, { total: 51, pages: 2 }) : listOf([ROWS[2]], { total: 51, pages: 2, page: 2 })
    ))
    await show()
    fireEvent.click(await screen.findByRole('button', { name: /next/i }))
    await waitFor(() => expect(service.listPlanRunItems).toHaveBeenLastCalledWith(RUN_ID, expect.objectContaining({ page: 2 })))
    service.listPlanRunItems.mockImplementation(async (_run, { page = 1 } = {}) => (page === 1 ? listOf(ROWS, { total: 50 }) : listOf([], { total: 50, page })))
    service.recordPlanRunResult.mockResolvedValue({ ...DETAILS[ROWS[2].id], status: 'passed', next_not_run_id: null })
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Pay by card' })).toBeNull())
    await openCase('Refund an order')
    fireEvent.click(resultButton('Passed'))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('button', { name: 'Pay by card' })).toBeInTheDocument()
  })
})

const PEOPLE = [{ id: 'u-1', name: 'Tess Tester', username: 'tess' }, { id: 'u-2', name: 'Quinn Engineer', username: 'quinn' }]
const SUITES = [{ suite_name: 'Checkout', cases: 3, unassigned: 3 }, { suite_name: null, cases: 1, unassigned: 1 }]
const assignBar = () => document.querySelector('[data-plan-run-assign]') as HTMLElement

describe('assigning', () => {
  beforeEach(() => { service.getPlanRunAssignOptions.mockResolvedValue({ people: PEOPLE, suites: SUITES }) })
  async function startAssigning() {
    await show()
    await screen.findByRole('button', { name: 'Pay by card' })
    fireEvent.click(screen.getByRole('button', { name: 'Assign' }))
    await waitFor(() => expect(within(assignBar()).getByLabelText('To')).toBeInTheDocument())
  }
  const send = () => fireEvent.click(within(assignBar()).getByRole('button', { name: 'Assign' }))

  it.each([
    ['open', ALL, true], ['closed', ALL, false], ['open', ['testplan.write', 'testplan.execute'], false],
  ] as const)('a run that is %s, with %j: offered %s, and nothing is asked before', async (state, permissions, offered) => {
    granted.list = [...permissions]
    service.getPlanRun.mockResolvedValue(planRun({ state, closed_at: state === 'closed' ? '2026-12-21T08:00:00Z' : null }))
    await show()
    expect(screen.queryByRole('button', { name: 'Assign' }) !== null).toBe(offered)
    expect(service.getPlanRunAssignOptions).not.toHaveBeenCalled()
    expect(screen.queryAllByRole('checkbox')).toEqual([])
  })

  it('covers the whole run until test cases are ticked, then only those', async () => {
    service.assignPlanRunCases.mockResolvedValue({ assigned: 2, assignee_name: 'Tess Tester' })
    await startAssigning()
    expect(within(assignBar()).getByLabelText('Assign')).toHaveDisplayValue('All 4 test cases of the run')
    expect(within(assignBar()).getByRole('button', { name: 'Assign' })).toBeDisabled()
    fireEvent.click(screen.getByLabelText('Tick Pay by card'))
    fireEvent.click(screen.getByLabelText('Tick Refund an order'))
    expect(pane()).toBeNull()
    expect(within(assignBar()).getByLabelText('Assign')).toHaveDisplayValue('2 ticked test cases')
    fireEvent.change(within(assignBar()).getByLabelText('To'), { target: { value: 'u-1' } })
    send()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('2 test cases assigned to Tess Tester'))
    expect(service.assignPlanRunCases.mock.calls).toEqual([[RUN_ID, { assignee_id: 'u-1', scope: 'cases', run_item_ids: [ROWS[0].id, ROWS[2].id] }]])
    // Nothing is ticked any more, and the bar stays for the next person.
    expect(screen.getByLabelText('Tick Pay by card')).not.toBeChecked()
    expect(within(assignBar()).getByLabelText('Assign')).toHaveDisplayValue('All 4 test cases of the run')
  })

  it('takes one suite, the one without a name too, and gives it to nobody', async () => {
    service.assignPlanRunCases.mockResolvedValue({ assigned: 1, assignee_name: null })
    await startAssigning()
    const covers = within(assignBar()).getByLabelText('Assign')
    expect(within(covers).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'All 4 test cases of the run', 'Checkout (3 test cases)', 'No suite (1 test case)',
    ])
    fireEvent.change(covers, { target: { value: 'suite:1' } })
    fireEvent.change(within(assignBar()).getByLabelText('To'), { target: { value: 'nobody' } })
    send()
    await waitFor(() => expect(service.assignPlanRunCases.mock.calls).toEqual([[RUN_ID, { assignee_id: null, scope: 'suite', suite_name: null }]]))
    expect(toast.success).toHaveBeenCalledWith('1 test case assigned to nobody')
  })

  it('ticks the page and unticks it, and Done puts the list back', async () => {
    await startAssigning()
    fireEvent.click(screen.getByLabelText('Tick every test case on this page'))
    expect(within(assignBar()).getByLabelText('Assign')).toHaveDisplayValue(`${ROWS.length} ticked test cases`)
    fireEvent.click(screen.getByLabelText('Tick every test case on this page'))
    expect(screen.getByLabelText('Tick Pay by card')).not.toBeChecked()
    fireEvent.click(within(assignBar()).getByRole('button', { name: 'Done' }))
    expect(assignBar()).toBeNull()
    expect(screen.queryAllByRole('checkbox')).toEqual([])
  })

  it('a refusal stays in the bar in the server\'s sentence, once', async () => {
    const gone = 'This person cannot record results in this project. Choose somebody else.'
    service.assignPlanRunCases.mockRejectedValue(refused(422, gone))
    await startAssigning()
    fireEvent.change(within(assignBar()).getByLabelText('To'), { target: { value: 'u-2' } })
    send()
    expect(await within(assignBar()).findByRole('alert')).toHaveTextContent(gone)
    expect(toast.error).not.toHaveBeenCalled()
    fireEvent.change(within(assignBar()).getByLabelText('To'), { target: { value: 'u-1' } })
    expect(within(assignBar()).queryByRole('alert')).toBeNull()
  })

  it('filters by who a test case is assigned to; "me" only for someone who records', async () => {
    const { unmount } = await show()
    const whose = () => screen.getByLabelText('Assigned to')
    expect(within(whose()).getAllByRole('option').map((option) => option.textContent)).toEqual(['Assigned to anyone', 'Assigned to me', 'Assigned to nobody'])
    fireEvent.change(whose(), { target: { value: 'me' } })
    await waitFor(() => expect(service.listPlanRunItems).toHaveBeenLastCalledWith(RUN_ID, expect.objectContaining({ page: 1, assigned_to: 'me' })))
    unmount()
    granted.list = []
    await show()
    expect(within(whose()).queryByRole('option', { name: 'Assigned to me' })).toBeNull()
  })
})

describe('a test case assigned to someone else', () => {
  const HELD = 'This test case is assigned to Quinn Engineer. Only Quinn Engineer, a QA engineer or a QA lead can record its result.'

  it('shows the steps and says who can record its result, without a form', async () => {
    service.getPlanRunItem.mockImplementation(async (_run, id) => ({ ...DETAILS[id], assigned_to_id: 'u-2', assigned_to_name: 'Quinn Engineer', record_refusal: HELD }))
    await show()
    await openCase('Pay by voucher')
    expect(screen.getByText(HELD)).toBeInTheDocument()
    expect(document.querySelector('[data-run-result-form]')).toBeNull()
    expect(screen.getByText('Open the basket')).toBeInTheDocument()
  })

  it('a reader is not told about a permission they do not have anyway', async () => {
    granted.list = []
    service.getPlanRunItem.mockImplementation(async (_run, id) => ({ ...DETAILS[id], assigned_to_id: 'u-2', assigned_to_name: 'Quinn Engineer', record_refusal: HELD }))
    await show()
    await openCase('Pay by voucher')
    expect(screen.queryByText(HELD)).toBeNull()
    expect(pane()).toHaveTextContent('Assigned to Quinn Engineer')
  })

  it('assigned meanwhile: the refusal stays in the form with what was typed', async () => {
    service.recordPlanRunResult.mockRejectedValue(refused(403, HELD))
    await show()
    await openCase('Pay by voucher')
    fireEvent.click(resultButton('Blocked'))
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'No access' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(HELD)
    expect(screen.getByLabelText('Notes')).toHaveValue('No access')
    expect(toast.error).not.toHaveBeenCalled()
  })
})

describe('the ways into and out of the run', () => {
  it('My executions opens it at the test case, a page away or not', async () => {
    await show({ pathname: '/', state: { runItem: { run: RUN_ID, item: ROWS[2].id } } })
    await waitFor(() => expect(pane()).toHaveAttribute('data-run-execution', ROWS[2].id))
  })

  it('a test case of another run in the history opens nothing', async () => {
    await show({ pathname: '/', state: { runItem: { run: 'another-run', item: ROWS[2].id } } })
    await screen.findByRole('button', { name: 'Pay by card' })
    expect(pane()).toBeNull()
  })

  it('names the project when it is not the one in the top bar', async () => {
    useProjectStore.setState({ activeProjectId: 'pr-2', projects: [{ id: 'pr-1', name: 'Shop' }, { id: 'pr-2', name: 'Search' }] as never })
    const { unmount } = await show()
    expect(screen.getByText(/Project: Shop\./)).toBeInTheDocument()
    unmount()
    useProjectStore.setState({ activeProjectId: 'pr-1' })
    await show()
    expect(screen.queryByText(/Project: Shop/)).toBeNull()
    useProjectStore.setState({ activeProjectId: null, projects: [] })
  })

  it('the report is a view of its own address, and leads back to a test case and to a person\'s list', async () => {
    service.getPlanRunReport.mockResolvedValue(runReport({ people: [reportPerson({ user_id: 'u-1' })] }))
    await show('/?view=report')
    fireEvent.click(await screen.findByRole('button', { name: 'Tess Tester' }))
    await waitFor(() => expect(service.listPlanRunItems).toHaveBeenLastCalledWith(RUN_ID, expect.objectContaining({ assigned_to: 'u-1' })))
    expect(screen.getByLabelText('Assigned to')).toHaveDisplayValue('Assigned to Tess Tester')
    fireEvent.click(screen.getByRole('button', { name: 'Report' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Pay by voucher' }))
    await waitFor(() => expect(pane()).toHaveAttribute('data-run-execution', runItem(2, '').id))
    expect(screen.getByRole('button', { name: 'Test cases', pressed: true })).toBeInTheDocument()
  })

  it('a value the address does not know shows the test cases', async () => {
    await show('/?view=burndown')
    expect(screen.getByRole('button', { name: 'Test cases', pressed: true })).toBeInTheDocument()
    expect(service.getPlanRunReport).not.toHaveBeenCalled()
  })
})

describe('editing the environment of a run', () => {
  async function edit(over: Parameters<typeof planRun>[0]) {
    service.getPlanRun.mockResolvedValue(planRun(over))
    service.updatePlanRun.mockResolvedValue(planRun(over))
    service.listTestEnvironments.mockResolvedValue({ items: [environment(1, 'Chrome'), environment(2, 'Staging')] })
    await show()
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await within(screen.getByLabelText('Environment (optional)')).findByRole('option', { name: 'Chrome' })
  }

  it('sends it only when it was changed', async () => {
    await edit({ environment_id: 'env-2', environment_name: 'Staging' })
    expect(screen.getByLabelText('Environment (optional)')).toHaveDisplayValue('Staging')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.updatePlanRun.mock.calls).toEqual([[RUN_ID, { name: 'Run 2', release_id: null, build: '2.4.0-rc1' }]]))
  })

  it('keeps the name of a deleted one until another is chosen', async () => {
    await edit({ environment_id: null, environment_name: 'Old lab' })
    expect(screen.getByLabelText('Environment (optional)')).toHaveDisplayValue('Old lab (deleted)')
    fireEvent.change(screen.getByLabelText('Environment (optional)'), { target: { value: 'env-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.updatePlanRun.mock.calls[0][1]).toMatchObject({ environment_id: 'env-1' }))
  })
})

describe('recording a result', () => {
  it('takes the result from the steps, and goes to the next test case without one', async () => {
    service.recordPlanRunResult.mockResolvedValue({ ...DETAILS[ROWS[1].id], status: 'failed' })
    await show()
    await openCase('Pay by voucher')
    expect(screen.getByRole('button', { name: 'Save and next' })).toBeDisabled()
    fireEvent.click(stepButton(2, 'Failed'))
    fireEvent.change(screen.getByLabelText('Note for step 2'), { target: { value: 'Voucher refused' } })
    fireEvent.click(screen.getByRole('button', { name: 'Pass the other steps' }))
    expect(screen.getByText('from the steps')).toBeInTheDocument()
    expect(resultButton('Failed')).toHaveAttribute('data-implied')
    expect(resultButton('Failed')).toHaveAttribute('aria-pressed', 'false')
    fireEvent.change(screen.getByLabelText('Minutes'), { target: { value: '4' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and next' }))
    await waitFor(() => expect(pane()).toHaveAttribute('data-run-execution', ROWS[2].id))
    expect(service.recordPlanRunResult.mock.calls).toEqual([[RUN_ID, ROWS[1].id, {
      duration_minutes: 4, steps: [{ step_number: 1, status: 'passed' }, { step_number: 2, status: 'failed', note: 'Voucher refused' }],
    }]])
    expect(toast.success).toHaveBeenCalledWith('Recorded as failed')
    // The next case starts empty and nothing is asked about the saved one.
    await waitFor(() => expect(stepButton(2, 'Failed')).toHaveAttribute('aria-pressed', 'false'))
    expect(screen.queryByTestId('run-result-discard')).toBeNull()
  })

  it('names the shared steps where they start, and shows the files of the test case (TM-6)', async () => {
    service.getPlanRunItem.mockResolvedValue({
      ...DETAILS[ROWS[1].id], steps: numbered([step(1, 'Pay'), ...from(LOGIN_STEPS)]), shared_steps: [LOGIN_USE],
      files: [{ id: 'file-1', file_name: 'cards.csv', media_type: 'text/csv', size_bytes: 2048, scan_status: 'clean', uploaded_at: '2026-12-01T10:00:00Z' }],
    })
    await show()
    await openCase('Pay by voucher')
    expect(Array.from(document.querySelectorAll('[data-shared-label]')).map((one) => one.textContent)).toEqual(['Log in · shared steps, version 1'])
    expect(stepButton(3, 'Failed')).toBeInTheDocument()
    expect(within(pane()).getByRole('list', { name: 'Files' })).toHaveTextContent('cards.csv')
  })

  it('a failed step with another result needs a note', async () => {
    service.recordPlanRunResult.mockResolvedValue({ ...DETAILS[ROWS[1].id], status: 'passed' })
    await show()
    await openCase('Pay by voucher')
    fireEvent.click(stepButton(1, 'Failed'))
    fireEvent.click(resultButton('Passed'))
    expect(screen.getByRole('alert')).toHaveTextContent(FAILED_STEP_NEEDS_NOTE)
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'A known typo' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.recordPlanRunResult.mock.calls[0][2]).toEqual({
      status: 'passed', notes: 'A known typo', steps: [{ step_number: 1, status: 'failed' }],
    }))
    expect(pane()).toHaveAttribute('data-run-execution', ROWS[1].id)
  })

  it('a refused result stays in the form with the server\'s sentence', async () => {
    service.recordPlanRunResult.mockRejectedValue(refused(409, '"Run 2" is closed, so its results cannot change. Start a new run, or ask a QA lead to reopen this one.'))
    await show()
    await openCase('Pay by voucher')
    fireEvent.click(resultButton('Blocked'))
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'No access' } })
    // Someone else closed it meanwhile: the header says so at once. The test case is not read again,
    // because the form, and what was typed, would go with it.
    service.getPlanRun.mockResolvedValue(planRun({ state: 'closed' }))
    service.getPlanRunItem.mockImplementation(async (_run, id) => ({ ...DETAILS[id], run_state: 'closed' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('"Run 2" is closed, so its results cannot change. Start a new run, or ask a QA lead to reopen this one.')
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Close run' })).toBeNull())
    expect(screen.getByLabelText('Notes')).toHaveValue('No access')
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('asks before typed input is left, and keeps it on no', async () => {
    await show()
    await openCase('Pay by voucher')
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'half typed' } })
    fireEvent.click(screen.getByRole('button', { name: 'Refund an order' }))
    fireEvent.click(within(screen.getByTestId('run-result-discard')).getByRole('button', { name: 'Keep editing' }))
    expect(screen.getByLabelText('Notes')).toHaveValue('half typed')
    // Closing the run would take the input away as well.
    fireEvent.click(screen.getByRole('button', { name: 'Close run' }))
    expect(screen.queryByTestId('plan-run-close')).toBeNull()
    fireEvent.click(within(screen.getByTestId('run-result-discard')).getByRole('button', { name: 'Discard' }))
    expect(screen.getByTestId('plan-run-close')).toBeInTheDocument()
  })

  it('a failed re-read keeps the open form and what is typed in it', async () => {
    await show()
    await openCase('Pay by voucher')
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'half typed' } })
    service.getPlanRunItem.mockRejectedValue(refused(503, 'busy'))
    await act(async () => { window.dispatchEvent(new Event('focus')); await new Promise((done) => setTimeout(done, 20)) })
    expect(screen.getByLabelText('Notes')).toHaveValue('half typed')
  })

  it('the last result says that every test case has one', async () => {
    service.recordPlanRunResult.mockResolvedValue({ ...DETAILS[ROWS[2].id], status: 'passed', next_not_run_id: null })
    await show()
    await openCase('Refund an order')
    fireEvent.click(screen.getByRole('button', { name: 'Pass all steps' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save and next' }))
    await waitFor(() => expect(toast).toHaveBeenCalledWith(ALL_RECORDED))
    expect(pane()).toHaveAttribute('data-run-execution', ROWS[2].id)
  })

  it('without the permission, or in a closed run, the steps are read and nothing is recorded', async () => {
    granted.list = ['testplan.write', 'testplan.schedule']
    const { unmount } = await show()
    await openCase('Pay by voucher')
    expect(screen.getByText('Open the basket')).toBeInTheDocument()
    expect(document.querySelector('[data-run-result-form]')).toBeNull()
    unmount()
    granted.list = [...ALL]
    service.getPlanRunItem.mockImplementation(async (_run, id) => ({ ...DETAILS[id], run_state: 'closed' }))
    await show()
    await openCase('Pay by voucher')
    expect(document.querySelector('[data-run-result-form]')).toBeNull()
    expect(screen.queryByRole('group', { name: 'Step 1' })).toBeNull()
  })

  it.each([[true, NO_STEPS], [false, STEPS_NOT_SAVED]])('without steps (text saved: %s) the test case gets a result as a whole', async (recorded, text) => {
    service.getPlanRunItem.mockImplementation(async (_run, id) => ({ ...DETAILS[id], recorded, steps: [] }))
    service.recordPlanRunResult.mockResolvedValue({ ...DETAILS[ROWS[1].id], status: 'skipped' })
    await show()
    fireEvent.click(await screen.findByRole('button', { name: 'Pay by voucher' }))
    expect(await screen.findByText(text)).toBeInTheDocument()
    fireEvent.click(resultButton('Skipped'))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.recordPlanRunResult.mock.calls[0][2]).toEqual({ status: 'skipped' }))
  })

  it('earlier results stay listed with their notes and the steps that did not pass', async () => {
    service.getPlanRunItem.mockImplementation(async (_run, id) => ({
      ...DETAILS[id],
      results: [
        runResult(2, 'passed', { duration_minutes: 0 }),
        runResult(1, 'failed', {
          notes: 'No receipt', recorded_by_name: null, case_version: null,
          steps: [{ step_number: 1, status: 'passed' }, { step_number: 2, status: 'failed', note: 'Timeout' }],
        }),
      ],
    }))
    await show()
    await openCase('Pay by card')
    const [newest, first] = [...document.querySelectorAll('[data-run-result]')]
    expect(newest).toHaveTextContent('by Tess Tester, v3, 0 min')
    expect(first).toHaveTextContent('No receipt')
    expect(first).toHaveTextContent('Step 2: failed. Timeout')
    expect(first).not.toHaveTextContent('Step 1')
  })
})
