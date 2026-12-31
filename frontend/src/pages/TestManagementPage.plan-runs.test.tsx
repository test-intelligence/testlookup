/**
 * TM-5 on /test-management Plans: with test plan runs on, an open plan names
 * the run its results belong to and lists its runs; a run opens in the page
 * under its own address. Off, the plan reads as before and a run's address
 * says that runs are off, in the server's words.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const flags = vi.hoisted(() => ({ on: true as boolean | undefined }))
// Its own read, tested in signing.test.tsx.
vi.mock('@/components/testManagement/SignatureList', () => ({ default: () => null }))
vi.mock('@/hooks/useFeatureFlags', () => ({
  useFeatureEnabled: (key: string) => key === 'test_plan_runs' && flags.on === true,
  useFeatureFlagStatus: (key: string) => (key === 'test_plan_runs' ? flags.on : false),
}))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: () => true }) }))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [] } }) }))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    testManagementService: {
      ...real.testManagementService,
      listPlans: vi.fn(), getPlanItems: vi.fn(), executeItem: vi.fn(), listPlanRuns: vi.fn(), getPlanRun: vi.fn(), listPlanRunItems: vi.fn(),
      getPlanRunReport: vi.fn(), listTestEnvironments: vi.fn(),
    },
  }
})

import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { PLAN_ID, RUN_ID, listOf, planRun, refused, runItem } from '@/test/planRunMocks'
import type { TestPlan, TestPlanItem } from '@/types/test-management'
import TestManagementPage from './TestManagementPage'

const service = vi.mocked(testManagementService)
const PLAN: TestPlan = {
  id: PLAN_ID, project_id: 'project-1', name: 'Release regression', status: 'active', ai_generated: false,
  total_cases: 1, executed_cases: 0, passed_cases: 0, failed_cases: 0, blocked_cases: 0,
  created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z',
}
const ITEM: TestPlanItem = {
  id: 'i-1', plan_id: PLAN_ID, test_case_id: 'case-1', order_index: 0, execution_status: 'not_run', test_case_title: 'Pay by card',
  created_at: '2026-10-01T00:00:00Z',
}
const runs = (items = [planRun()]) => ({ ...listOf(items), older_results: false })
const project = (id: string) => ({ activeProjectId: id, activeProject: { id, name: id } as never })
const Address = () => <output data-testid="address">{useLocation().search}</output>
const address = () => screen.getByTestId('address').textContent

function show(path = '/test-management?tab=plans') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={[path]}><TestManagementPage /><Address /></MemoryRouter>
    </SWRConfig>,
  )
}
async function openPlan() {
  show()
  fireEvent.click(await screen.findByRole('heading', { name: PLAN.name }))
  await screen.findByText('Pay by card')
}
const row = () => screen.getByText('Pay by card').closest('tr') as HTMLElement

beforeEach(() => {
  vi.resetAllMocks()
  flags.on = true
  act(() => {
    useAuthStore.setState({ user: { id: 'u-1', role: 'TESTER' } as never })
    useProjectStore.setState(project('project-1'))
  })
  service.listPlans.mockResolvedValue({ items: [PLAN], total: 1, page: 1, size: 10, pages: 1 })
  service.getPlanItems.mockResolvedValue([ITEM])
  service.listPlanRuns.mockResolvedValue(runs())
  service.getPlanRun.mockResolvedValue(planRun({ project_id: 'project-1' }))
  service.listPlanRunItems.mockResolvedValue(listOf([runItem(1, 'Pay by card')]))
})

describe('an open plan with test plan runs on', () => {
  it('names the run its results belong to, and opens it under its own address', async () => {
    await openPlan()
    expect(await screen.findByText(/Open it to record results step by step/)).toHaveTextContent('Results of Run 2. Open it to record results step by step.')
    fireEvent.click(screen.getByRole('button', { name: 'Run 2' }))
    expect(await screen.findByText('The newest run of Release regression: the plan shows its results.')).toBeInTheDocument()
    expect(address()).toBe(`?tab=plans&planRun=${RUN_ID}`)
    expect(screen.queryByRole('heading', { name: PLAN.name })).toBeNull()
    // Back shows the plan's runs, where the run came from.
    fireEvent.click(screen.getByRole('button', { name: 'All plans' }))
    expect(await screen.findByText('shown in the plan')).toBeInTheDocument()
    expect(address()).toBe('?tab=plans')
  })

  it('a plan without a run says what the first result does', async () => {
    service.listPlanRuns.mockResolvedValue(runs([]))
    await openPlan()
    expect(await screen.findByText('No run yet. The first result you record starts one.')).toBeInTheDocument()
    expect(within(row()).getByRole('button', { name: 'Record result' })).toBeInTheDocument()
  })

  it('while the newest run is closed the plan takes no result and leads to a new run', async () => {
    service.listPlanRuns.mockResolvedValue(runs([planRun({ state: 'closed', closed_at: '2026-12-21T08:00:00Z' })]))
    await openPlan()
    fireEvent.click(await screen.findByRole('button', { name: 'start a new run' }))
    expect(await screen.findByRole('button', { name: 'Start a run' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Test cases' }))
    await screen.findByText('Pay by card')
    expect(within(row()).queryByRole('button', { name: 'Record result' })).toBeNull()
  })

  it('a run closed meanwhile: one toast with the server\'s sentence, and the buttons go', async () => {
    service.executeItem.mockRejectedValue(refused(409, '"Run 2" is closed, so its results cannot change. Start a new run, or ask a QA lead to reopen this one.'))
    await openPlan()
    await screen.findByText(/Results of/)
    service.listPlanRuns.mockResolvedValue(runs([planRun({ state: 'closed', closed_at: '2026-12-21T08:00:00Z' })]))
    fireEvent.click(within(row()).getByRole('button', { name: 'Record result' }))
    fireEvent.click(within(screen.getByRole('group', { name: /^Record a result for/ })).getByRole('button', { name: 'Passed' }))
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([['"Run 2" is closed, so its results cannot change. Start a new run, or ask a QA lead to reopen this one.']]))
    await waitFor(() => expect(within(row()).queryByRole('button', { name: 'Record result' })).toBeNull())
  })
})

describe('a test case that is assigned', () => {
  it('names its person, and takes no result from anyone else', async () => {
    const held = 'This test case is assigned to Tess Tester. Only Tess Tester, a QA engineer or a QA lead can record its result.'
    service.getPlanItems.mockResolvedValue([{ ...ITEM, assigned_to_id: 'u-9', assigned_to_name: 'Tess Tester', record_refusal: held }])
    await openPlan()
    await screen.findByText(/Results of/)
    expect(row()).toHaveTextContent('Assigned to Tess Tester')
    expect(within(row()).queryByRole('button', { name: 'Record result' })).toBeNull()
  })

  it('assigned while the plan was open: the sentence is the server\'s, and the buttons go', async () => {
    const held = 'This test case is assigned to Tess Tester. Only Tess Tester, a QA engineer or a QA lead can record its result.'
    service.executeItem.mockRejectedValue(refused(403, held))
    await openPlan()
    await screen.findByText(/Results of/)
    service.getPlanItems.mockResolvedValue([{ ...ITEM, assigned_to_id: 'u-9', assigned_to_name: 'Tess Tester', record_refusal: held }])
    fireEvent.click(within(row()).getByRole('button', { name: 'Record result' }))
    fireEvent.click(within(screen.getByRole('group', { name: /^Record a result for/ })).getByRole('button', { name: 'Passed' }))
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls).toEqual([[held]]))
    await waitFor(() => expect(within(row()).queryByRole('button', { name: 'Record result' })).toBeNull())
  })
})

describe('the environments of the project', () => {
  it('open above the plans, and close again', async () => {
    service.listTestEnvironments.mockResolvedValue({ items: [] })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Environments' }))
    expect(await screen.findByText('No environments yet.')).toBeInTheDocument()
    expect(service.listTestEnvironments).toHaveBeenCalledWith('project-1')
    fireEvent.click(screen.getByRole('button', { name: /close/i }))
    await waitFor(() => expect(screen.queryByText('No environments yet.')).toBeNull())
  })
})

describe('the address of a run', () => {
  it('of a project with runs off says so, and its plans are as before', async () => {
    flags.on = false
    service.getPlanRun.mockRejectedValue(refused(404, 'Test plan runs are off for this project.'))
    show(`/test-management?tab=plans&planRun=${RUN_ID}`)
    expect(await screen.findByText('Test plan runs are off for this project')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'All plans' }))
    fireEvent.click(await screen.findByRole('heading', { name: PLAN.name }))
    await screen.findByText('Pay by card')
    expect(screen.queryByRole('button', { name: 'Runs' })).toBeNull()
    expect(document.querySelector('[data-plan-current-run]')).toBeNull()
    expect(service.listPlanRuns).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Environments' })).toBeNull()
  })

  it('opens at the report it names, and loses that view with the run', async () => {
    service.getPlanRunReport.mockRejectedValue(refused(500, 'The report could not be read.'))
    show(`/test-management?tab=plans&planRun=${RUN_ID}&view=report`)
    expect(await screen.findByRole('button', { name: 'Report', pressed: true })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'All plans' }))
    await waitFor(() => expect(address()).toBe('?tab=plans'))
  })

  it('leaves with its project, together with a case the address still names', async () => {
    show(`/test-management?tab=plans&planRun=${RUN_ID}&case=6f000000-0000-4000-8000-000000000001`)
    await screen.findByRole('heading', { name: 'Run 2' })
    act(() => { useProjectStore.setState(project('project-2')) })
    await waitFor(() => expect(address()).toBe('?tab=plans'))
    expect(await screen.findByRole('heading', { name: PLAN.name })).toBeInTheDocument()
  })
})
