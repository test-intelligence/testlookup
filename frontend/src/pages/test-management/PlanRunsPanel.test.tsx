/**
 * TM-5: the Runs view of a plan. Who may start a run, what the form sends, a
 * refusal in the server's own sentence, and the words for a plan without runs
 * and for results no run holds yet.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const granted = vi.hoisted(() => ({ list: [] as string[] }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: (name: string) => granted.list.includes(name) }) }))
vi.mock('@/hooks/useReleases', () => ({
  useReleases: () => ({ data: { items: [{ id: 'rel-1', name: '2.4 GA', project_id: 'pr-1' }, { id: 'rel-9', name: 'Of another project', project_id: 'pr-2' }] } }),
}))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({ testManagementService: { listPlanRuns: vi.fn(), startPlanRun: vi.fn(), updatePlanRun: vi.fn(), listTestEnvironments: vi.fn() } }))

import { testManagementService } from '@/services/testManagementService'
import { PLAN_ID, RUN_ID, counts, environment, listOf, planRun, refused } from '@/test/planRunMocks'
import PlanRunsPanel from './PlanRunsPanel'
import { RUNS_EMPTY_TITLE, RUNS_OLDER_RESULTS } from './planRunsModel'

const service = vi.mocked(testManagementService)
const onOpen = vi.fn()
const runs = (items = [planRun()], older = false) => ({ ...listOf(items), older_results: older })

function show() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <PlanRunsPanel plan={{ id: PLAN_ID, project_id: 'pr-1' }} onOpen={onOpen} />
    </SWRConfig>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  granted.list = ['testplan.write', 'testplan.execute']
  service.listPlanRuns.mockResolvedValue(runs())
  service.listTestEnvironments.mockResolvedValue({ items: [] })
})

describe('PlanRunsPanel', () => {
  it('lists each run with what was recorded, and marks the one the plan shows', async () => {
    const old = planRun({ id: 'run-1', number: 1, name: 'Imported results', source: 'import', current: false, state: 'closed', created_by_name: null, build: null })
    service.listPlanRuns.mockResolvedValue(runs([planRun({ release_name: '2.4 GA' }), old]))
    show()
    const row = (await screen.findByRole('button', { name: 'Run 2' })).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('shown in the plan')
    expect(row).toHaveTextContent('2.4 GA')
    expect(row).toHaveTextContent('2 of 4 run: 1 passed, 1 failed')
    const earlier = screen.getByRole('button', { name: 'Imported results' }).closest('tr') as HTMLElement
    expect(earlier).toHaveTextContent('Results from before test plan runs')
    expect(earlier).toHaveTextContent('Closed')
    expect(earlier).not.toHaveTextContent('shown in the plan')
    fireEvent.click(within(row).getByRole('button', { name: 'Run 2' }))
    expect(onOpen.mock.calls).toEqual([[RUN_ID]])
  })

  it('starts a run with only what was entered and opens it', async () => {
    service.startPlanRun.mockResolvedValue({ ...planRun({ id: 'run-3', name: 'Run 3', number: 3 }), started: ['run-3'] })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Start a run' }))
    expect(screen.getByLabelText('Name (optional)')).toHaveAttribute('placeholder', 'Run 3')
    // The newest run is still open: its open cases are named before another takes its place.
    expect(screen.getByText('Run 2 is still open: 2 test cases have no result.')).toBeInTheDocument()
    expect(within(screen.getByLabelText('Release (optional)')).queryByText('Of another project')).toBeNull()
    fireEvent.change(screen.getByLabelText('Release (optional)'), { target: { value: 'rel-1' } })
    fireEvent.change(screen.getByLabelText('Build (optional)'), { target: { value: ' 2.4.0 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('run-3'))
    expect(service.startPlanRun.mock.calls).toEqual([[PLAN_ID, { release_id: 'rel-1', build: '2.4.0' }]])
    expect(toast.success).toHaveBeenCalledWith('Run 3 started')
  })

  it('without environments the form does not mention them', async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Start a run' }))
    await waitFor(() => expect(service.listTestEnvironments).toHaveBeenCalledWith('pr-1'))
    expect(document.querySelector('[data-plan-run-environments]')).toBeNull()
  })

  it('starts one run for each chosen environment and stays with the list', async () => {
    service.listTestEnvironments.mockResolvedValue({ items: [environment(1, 'Chrome', { type: 'browser' }), environment(2, 'Firefox', { type: 'browser' })] })
    service.startPlanRun.mockResolvedValue({ ...planRun({ id: 'run-4', name: 'Run 4', number: 4 }), started: ['run-3', 'run-4'] })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Start a run' }))
    fireEvent.click(await screen.findByLabelText(/Chrome/))
    expect(screen.getByRole('button', { name: 'Start run' })).toBeEnabled()
    fireEvent.click(screen.getByLabelText(/Firefox/))
    fireEvent.click(screen.getByRole('button', { name: 'Start 2 runs' }))
    await waitFor(() => expect(service.startPlanRun.mock.calls).toEqual([[PLAN_ID, { environment_ids: ['env-1', 'env-2'] }]]))
    expect(toast.success).toHaveBeenCalledWith('2 runs started')
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Start 2 runs' })).toBeNull())
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('takes ten environments at a time', async () => {
    service.listTestEnvironments.mockResolvedValue({ items: Array.from({ length: 11 }, (_, n) => environment(n, `Device ${n}`, { type: 'device' })) })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Start a run' }))
    const boxes = await screen.findAllByRole('checkbox')
    boxes.slice(0, 10).forEach((box) => fireEvent.click(box))
    expect(boxes[10]).toBeDisabled()
    expect(screen.getByText(/At most 10 can be started at a time/)).toBeInTheDocument()
    fireEvent.click(boxes[0])
    expect(boxes[10]).toBeEnabled()
  })

  it('names the environment of each run', async () => {
    service.listPlanRuns.mockResolvedValue(runs([planRun({ environment_name: 'Staging' }), planRun({ id: 'run-1', number: 1, name: 'Run 1' })]))
    show()
    expect((await screen.findByRole('button', { name: 'Run 2' })).closest('tr')).toHaveTextContent('Staging')
    expect(screen.getByRole('button', { name: 'Run 1' }).closest('tr')).not.toHaveTextContent('Staging')
  })

  it('shows a refusal in the form, once, in the server\'s sentence', async () => {
    service.startPlanRun.mockRejectedValue(refused(422, 'This plan has no test cases, so there is nothing to run.'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Start a run' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start run' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This plan has no test cases, so there is nothing to run.')
    expect(toast.error).not.toHaveBeenCalled()
    expect(onOpen).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Start run' })).toBeEnabled()
  })

  it('offers no start without the permission', async () => {
    granted.list = ['testplan.execute']
    show()
    await screen.findByRole('button', { name: 'Run 2' })
    expect(screen.queryByRole('button', { name: 'Start a run' })).toBeNull()
    expect(screen.queryByText(RUNS_OLDER_RESULTS)).toBeNull()
  })

  it('says there is no run yet, and that older results wait for one', async () => {
    service.listPlanRuns.mockResolvedValue(runs([], true))
    show()
    expect(await screen.findByText(RUNS_EMPTY_TITLE)).toBeInTheDocument()
    expect(screen.getByText(RUNS_OLDER_RESULTS)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Start a run' })).toHaveLength(1)
  })

  it('a finished run is not called unfinished in the form', async () => {
    service.listPlanRuns.mockResolvedValue(runs([planRun({ counts: counts({ not_run: 0, passed: 3 }) })]))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Start a run' }))
    expect(screen.queryByText(/still open/)).toBeNull()
  })
})
