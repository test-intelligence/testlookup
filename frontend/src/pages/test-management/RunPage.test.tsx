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
const flag = vi.hoisted(() => ({ on: true as boolean | undefined }))
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureFlagStatus: () => flag.on }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: (name: string) => granted.list.includes(name) }) }))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [] } }) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({
  testManagementService: {
    getPlanRun: vi.fn(), listPlanRunItems: vi.fn(), getPlanRunItem: vi.fn(), recordPlanRunResult: vi.fn(), updatePlanRun: vi.fn(),
    closePlanRun: vi.fn(), reopenPlanRun: vi.fn(), deletePlanRun: vi.fn(), addNewCasesToPlanRun: vi.fn(),
  },
}))

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { testManagementService } from '@/services/testManagementService'
import { PLAN_ID, RUN_ID, counts, listOf, planRun, refused, runItem, runItemDetail } from '@/test/planRunMocks'
import RunPage from './RunPage'
import { ALL_RECORDED, FAILED_STEP_NEEDS_NOTE, NO_STEPS, RUNS_OFF_TITLE, STEPS_NOT_SAVED } from './planRunsModel'

const service = vi.mocked(testManagementService)
const onBack = vi.fn()
const ALL = ['testplan.write', 'testplan.execute', 'testplan.schedule']
const ROWS = [
  runItem(1, 'Pay by card', { status: 'passed', result_count: 2, executed_by_name: 'Tess Tester', executed_at: '2026-12-20T10:00:00Z' }),
  runItem(2, 'Pay by voucher', { current_version: 5 }), runItem(3, 'Refund an order'),
]
const DETAILS = Object.fromEntries(ROWS.map((row, n) => [row.id, runItemDetail(n + 1, row.case_title, { ...row, next_not_run_id: n === 1 ? ROWS[2].id : null })]))

async function show() {
  const view = render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <SwrMutateBridge />
      <MemoryRouter><RunPage runId={RUN_ID} onBack={onBack} /></MemoryRouter>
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
  flag.on = true
  service.getPlanRun.mockResolvedValue(planRun())
  service.listPlanRunItems.mockResolvedValue(listOf(ROWS))
  service.getPlanRunItem.mockImplementation(async (_run, id) => DETAILS[id])
})

describe('the run', () => {
  it.each([[false, 1], [undefined, 0]])('with the feature %s nothing is asked, and off is said (%i)', (on, said) => {
    flag.on = on
    render(<MemoryRouter><RunPage runId={RUN_ID} onBack={onBack} /></MemoryRouter>)
    expect(screen.queryAllByText(RUNS_OFF_TITLE)).toHaveLength(said)
    expect(service.getPlanRun).not.toHaveBeenCalled()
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

  it('closing says what has no result, and a refusal is one toast', async () => {
    service.closePlanRun.mockRejectedValueOnce(refused(409, '"Run 2" is already closed.')).mockResolvedValueOnce(planRun({ state: 'closed' }))
    await show()
    fireEvent.click(screen.getByRole('button', { name: 'Close run' }))
    const box = screen.getByTestId('plan-run-close')
    expect(box).toHaveTextContent('Close Run 2? 2 test cases have no result. Its results cannot change after that, unless it is reopened.')
    fireEvent.click(within(box).getByRole('button', { name: 'Close run' }))
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([['"Run 2" is already closed.']]))
    // The refusal means the page was out of date, so the run is read again.
    await waitFor(() => expect(service.getPlanRun.mock.calls.length).toBeGreaterThan(1))
    fireEvent.click(within(screen.getByTestId('plan-run-close')).getByRole('button', { name: 'Close run' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Run 2 closed'))
    expect(service.closePlanRun.mock.calls).toEqual([[RUN_ID], [RUN_ID]])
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
        { id: 'r2', number: 2, status: 'passed', recorded_at: '2026-12-20T10:00:00Z', recorded_by_name: 'Tess Tester', source: 'person', case_version: 3, duration_minutes: 0, steps: [] },
        { id: 'r1', number: 1, status: 'failed', notes: 'No receipt', recorded_at: '2026-12-20T09:30:00Z', recorded_by_name: null, source: 'person', steps: [
          { step_number: 1, status: 'passed' }, { step_number: 2, status: 'failed', note: 'Timeout' }] },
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
