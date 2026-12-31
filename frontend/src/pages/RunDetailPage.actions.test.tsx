/**
 * What the Run page's header does: the run's release, the ⋯ menu's actions, and
 * the address the test filters write. The real hooks run over mocked services,
 * so a change shows only when the page reads the run again.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import agentService from '@/services/agentService'
import { aiHistoryService } from '@/services/aiHistoryService'
import { downloadEvidenceBundle, downloadPdf } from '@/services/reportExportService'
import { runIntelligenceService } from '@/services/runIntelligenceService'
import { runsService } from '@/services/runsService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import RunDetailPage from './RunDetailPage'

// Polling is off: what changes on screen changed because the page read it again.
vi.mock('@/config/refreshIntervals', () => ({ REFRESH_INTERVALS: { REALTIME: 0, ACTIVE: 0, POLLING: 0, BACKGROUND: 0 } }))
vi.mock('@/services/runsService', () => ({ runsService: { get: vi.fn(), setRelease: vi.fn(), listTests: vi.fn(), attribution: vi.fn() } }))
vi.mock('@/services/aiHistoryService', () => ({ aiHistoryService: { getPreviousRun: vi.fn() } }))
vi.mock('@/services/runIntelligenceService', () => ({ runIntelligenceService: { get: vi.fn(), refreshIntelligence: vi.fn() } }))
vi.mock('@/services/reportExportService', () => ({ downloadPdf: vi.fn(), downloadEvidenceBundle: vi.fn() }))
vi.mock('@/services/agentService', () => ({ default: { listPipelines: vi.fn(), triggerPipeline: vi.fn(), triggerDeepPipeline: vi.fn() } }))
vi.mock('@/services/workflowService', () => ({ listWorkflows: async () => [], getWorkflowDefaults: async () => ({ defaults: {} }) }))
vi.mock('@/services/appSettingsService', () => ({
  appSettingsService: { getAIMode: async () => ({ analysis_mode: 'ml', ai_offline_mode: true, deep_investigation_enabled: true }) },
}))
vi.mock('@/services/featureFlagService', () => ({ featureFlagService: { status: async () => ({ enabled: false }) } }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
// The tabs' bodies have their own tests. These two print what their real hook holds, so a re-read is visible.
vi.mock('./RunIntelligencePage', async () => {
  const { useRunIntelligence } = await import('@/hooks/useRunIntelligence')
  return { RunIntelligenceBody: function Body({ runId }: { runId: string }) { return <p>{`Verdict: ${useRunIntelligence(runId).intelligence?.release_decision?.reasoning}`}</p> } }
})
vi.mock('./run/RunEvidenceTab', async () => {
  const { usePipelines } = await import('@/hooks/useAgentRuns')
  return { default: function Body({ runId }: { runId: string }) { return <p>{`Pipelines: ${usePipelines(runId).data?.length}`}</p> } }
})
vi.mock('./DeepInvestigationPage', () => ({ RunDeepClusters: () => null }))

const runs = vi.mocked(runsService)
/** The run, its analysis and its pipelines as the server holds them. */
let run: Record<string, unknown>
let verdict: string
let pipelines: { id: string }[]
const PREVIOUS = { baseline: { run_id: 'run-0', primary_suite_name: 'Checkout' }, message: null }
const initialAuth = useAuthStore.getState()
const initialProject = useProjectStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'QA_LEAD' } as never })
  run = {
    id: 'run-1', project_id: 'p1', build_number: '42', status: 'FAILED', created_at: '2026-03-31T10:00:00Z', release_name: null,
    total_tests: 60, passed_tests: 20, failed_tests: 40, skipped_tests: 0, primary_suite_name: 'Checkout',
  }
  verdict = 'first'
  pipelines = []
  runs.get.mockImplementation(async () => run as never)
  runs.setRelease.mockImplementation(async (_id, name) => { run = { ...run, release_name: name } })
  runs.listTests.mockResolvedValue({ items: [{ id: 't1', test_name: 'pays by card', status: 'FAILED' }], pages: 2, total: 40 } as never)
  runs.attribution.mockResolvedValue({ items: [], total: 0 } as never)
  vi.mocked(aiHistoryService.getPreviousRun).mockResolvedValue(PREVIOUS as never)
  vi.mocked(runIntelligenceService.get).mockImplementation(async () => ({ release_decision: { reasoning: verdict } }) as never)
  vi.mocked(runIntelligenceService.refreshIntelligence).mockImplementation(async () => { verdict = 'second'; return {} as never })
  vi.mocked(agentService.listPipelines).mockImplementation(async () => pipelines as never)
  vi.mocked(agentService.triggerPipeline).mockImplementation(async () => { pipelines = [{ id: 'pipe-1' }]; return {} as never })
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  useProjectStore.setState(initialProject)
  resetAppMutate()
})

async function show(entry = '/runs/run-1') {
  const router = createMemoryRouter(
    [
      { path: '/runs/compare', element: <p>the compare page</p> },
      { path: '/runs/:runId', element: <RunDetailPage /> },
      { path: '*', element: <p>elsewhere</p> },
    ],
    { initialEntries: [entry] },
  )
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <RouterProvider router={router} />
    </SWRConfig>,
  )
  await screen.findByRole('heading', { level: 1, name: 'Build 42' })
  return { at: () => `${router.state.location.pathname}${router.state.location.search}` }
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
// Issue 995: the run's actions are in two named menus (they were one ⋯ menu, "More actions").
const EXPORT_ITEMS = ['Export PDF', 'Download evidence bundle', 'Export analysis history']
const menuOf = (item: string) => (EXPORT_ITEMS.includes(item) ? 'Export' : 'Analyse')
const pick = (item: string) => {
  click(menuOf(item))
  fireEvent.click(within(screen.getByRole('menu', { name: menuOf(item) })).getByRole('menuitem', { name: item }))
}

it('the page stays when the run’s own project is picked; another project leaves it for the list', async () => {
  const { at } = await show()
  act(() => useProjectStore.setState({ activeProjectId: 'p1' }))
  expect(at()).toBe('/runs/run-1')
  act(() => useProjectStore.setState({ activeProjectId: 'p2' }))
  await waitFor(() => expect(at()).toBe('/runs'))
})

describe('the run’s release', () => {
  const field = () => screen.getByPlaceholderText(/^Release name/)

  it('Enter saves the name, without the spaces around it, and the header shows it', async () => {
    await show()
    click('Set release (Unattributed)')
    fireEvent.change(field(), { target: { value: '  v2.5.0 ' } })
    fireEvent.keyDown(field(), { key: 'Enter' })
    expect(await screen.findByRole('button', { name: 'v2.5.0' })).toBeInTheDocument()
    expect(runs.setRelease.mock.calls).toEqual([['run-1', 'v2.5.0']])
    expect(screen.queryByPlaceholderText(/^Release name/)).toBeNull()
  })

  it('a named release can be changed, and its chip opens Releases', async () => {
    run = { ...run, release_name: 'v1' }
    const { at } = await show()
    click('Change release')
    fireEvent.change(field(), { target: { value: 'v2' } })
    click('Save release')
    fireEvent.click(await screen.findByRole('button', { name: 'v2' }))
    expect(at()).toBe('/releases')
  })

  it('a blank name is not sent; Escape and Cancel put the header back', async () => {
    await show()
    click('Set release (Unattributed)')
    fireEvent.change(field(), { target: { value: '   ' } })
    click('Save release')
    expect(field()).toBeInTheDocument()
    fireEvent.keyDown(field(), { key: 'Escape' })
    expect(screen.queryByPlaceholderText(/^Release name/)).toBeNull()
    click('Set release (Unattributed)')
    click('Cancel')
    expect(screen.queryByPlaceholderText(/^Release name/)).toBeNull()
    expect(runs.setRelease).not.toHaveBeenCalled()
  })
})

describe('the Analyse and Export menus (the ⋯ menu until issue 995)', () => {
  it('Compare looks the previous run up again when it had not loaded', async () => {
    vi.mocked(aiHistoryService.getPreviousRun).mockRejectedValueOnce(new Error('503'))
    const { at } = await show()
    await waitFor(() => expect(aiHistoryService.getPreviousRun).toHaveBeenCalledTimes(1))
    pick('Compare to previous run')
    await screen.findByText('the compare page')
    expect(at()).toBe('/runs/compare?mode=manual&left=run-0&right=run-1&suite=Checkout')
  })

  it('Compare says it could not look the run up, and does not call that "no earlier run"', async () => {
    vi.mocked(aiHistoryService.getPreviousRun).mockRejectedValue(new Error('503'))
    const { at } = await show()
    pick('Compare to previous run')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not look up the previous run — try again in a moment.'))
    expect(toast).not.toHaveBeenCalled()
    expect(at()).toBe('/runs/run-1')
  })

  it('Refresh analysis asks for a new one, and the open Analysis tab shows it', async () => {
    await show('/runs/run-1?tab=analysis')
    expect(await screen.findByText('Verdict: first')).toBeInTheDocument()
    pick('Refresh analysis')
    expect(await screen.findByText('Verdict: second')).toBeInTheDocument()
    expect(runIntelligenceService.refreshIntelligence).toHaveBeenCalledWith('run-1')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Analysis refreshed'))
  })

  it('a refused refresh says so, keeps the analysis, and can be tried again', async () => {
    vi.mocked(runIntelligenceService.refreshIntelligence).mockRejectedValue(new Error('503'))
    await show('/runs/run-1?tab=analysis')
    await screen.findByText('Verdict: first')
    pick('Refresh analysis')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to refresh the analysis'))
    expect(screen.getByText('Verdict: first')).toBeInTheDocument()
    click('Analyse')
    expect(screen.getByRole('menuitem', { name: 'Refresh analysis' })).toBeEnabled()
  })

  it.each([
    ['Export PDF', downloadPdf, ['run-1', 'executive'], 'PDF export failed'],
    ['Download evidence bundle', downloadEvidenceBundle, ['run-1'], 'Bundle export failed'],
  ] as const)('%s asks for this run’s file, and says when it fails', async (item, download, args, message) => {
    vi.mocked(download).mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('500'))
    await show()
    pick(item)
    await waitFor(() => expect(download).toHaveBeenCalledWith(...args))
    expect(toast.error).not.toHaveBeenCalled()
    pick(item)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
  })

  it('Trigger pipeline queues it from a form in the page, and Evidence lists it', async () => {
    await show('/runs/run-1?tab=evidence')
    expect(await screen.findByText('Pipelines: 0')).toBeInTheDocument()
    pick('Trigger pipeline')
    const picker = document.querySelector('[data-workflow-picker]') as HTMLElement
    fireEvent.click(within(picker).getByRole('button', { name: 'Queue pipeline' }))
    expect(await screen.findByText('Pipelines: 1')).toBeInTheDocument()
    expect(agentService.triggerPipeline).toHaveBeenCalledWith('run-1')
    expect(toast.success).toHaveBeenCalledWith('Pipeline queued — its report appears under Evidence.')
    expect(document.querySelector('[data-workflow-picker]')).toBeNull()
  })

  it('Trigger pipeline can be cancelled', async () => {
    await show()
    pick('Trigger pipeline')
    click('Cancel')
    expect(document.querySelector('[data-workflow-picker]')).toBeNull()
    expect(agentService.triggerPipeline).not.toHaveBeenCalled()
  })

  it.each([
    ['the server’s reason', { response: { data: { detail: 'The analysis queue is unavailable.' } } }, 'The analysis queue is unavailable.'],
    ['the error’s own words', new Error('Network Error'), 'Network Error'],
  ])('a refused deep investigation says why (%s) and stays on Tests', async (_label, error, message) => {
    vi.mocked(agentService.triggerDeepPipeline).mockRejectedValue(error)
    const { at } = await show()
    pick('Deep investigation')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
    expect(at()).toBe('/runs/run-1')
    expect(toast.success).not.toHaveBeenCalled()
  })
})

describe('the test filters', () => {
  const asked = () => runs.listTests.mock.lastCall

  it('a suite typed while on page 2 is asked for from page 1, and is in the address; Clear filters takes it out', async () => {
    const { at } = await show('/runs/run-1?page=2')
    await screen.findByText('pays by card')
    expect(asked()).toEqual(['run-1', { page: 2, size: 25 }])
    runs.listTests.mockResolvedValue({ items: [], pages: 0, total: 0 } as never)
    fireEvent.change(screen.getByLabelText('Filter by suite'), { target: { value: 'Cart' } })
    await waitFor(() => expect(asked()).toEqual(['run-1', { page: 1, size: 25, suite: 'Cart' }]))
    expect(await screen.findByText('No test cases match the current filters (suite: Cart).')).toBeInTheDocument()
    expect(at()).toBe('/runs/run-1?suite=Cart')

    click('Clear filters')
    await waitFor(() => expect(asked()).toEqual(['run-1', { page: 1, size: 25 }]))
    expect(at()).toBe('/runs/run-1')
  })
})
