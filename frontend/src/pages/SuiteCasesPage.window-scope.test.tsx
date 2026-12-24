/**
 * SuiteCasesPage: whose runs its numbers come from (project, release, window)
 * and what it says when they cannot be read, over the real analytics hooks and
 * a small fake server that answers per project
 * (`SuiteCasesPage.test.tsx` covers what the numbers look like).
 */
import { act, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { analyticsService } from '@/services/analyticsService'
import { executionMetricsService } from '@/services/executionMetricsService'
import { suitesService } from '@/services/suitesService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { SuiteDetailResponse } from '@/types/analytics'
import type { TestSuite } from '@/types/suites'
import SuiteCasesPage from './SuiteCasesPage'

vi.mock('@/services/suitesService', () => ({ suitesService: { get: vi.fn(), list: vi.fn(), listSuiteCases: vi.fn() } }))
vi.mock('@/services/analyticsService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/analyticsService')>()
  return { ...real, analyticsService: { ...real.analyticsService, getSuiteDetail: vi.fn() } }
})
vi.mock('@/services/executionMetricsService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/executionMetricsService')>()
  return { ...real, executionMetricsService: { ...real.executionMetricsService, suiteHistory: vi.fn() } }
})
vi.mock('./SuiteDetailPage', () => ({ SuiteChartsPanel: () => null }))
const readDetail = vi.mocked(analyticsService.getSuiteDetail)
const readHistory = vi.mocked(executionMetricsService.suiteHistory)

/** Two projects, each with its own "Smoke" suite and its own runs of it. */
const RUNS: Record<string, string[]> = { 'project-1': ['web-1'], 'project-2': ['app-1', 'app-2'] }
const smoke = (id: string, projectId: string): TestSuite => ({
  id, name: 'Smoke', project_id: projectId, description: null, is_default: false, tags: null, test_case_count: null,
  created_at: '2026-10-01T09:00:00Z', updated_at: null,
})
const SUITES = [smoke('smoke-web', 'project-1'), smoke('smoke-app', 'project-2')]
/** Ten executions of the suite in each run. */
const detailOf = (runs: string[]): SuiteDetailResponse => ({
  summary: { unique_tests: runs.length ? 10 : 0, total_executions: runs.length * 10, passed: runs.length * 10, failed: 0, pass_rate: 100, avg_duration_ms: 1000 },
  test_cases: [],
  recent_runs: runs.map((id) => ({ test_run_id: id, build_number: id, run_date: '2026-10-05T12:00:00Z', passed: 10, failed: 0, skipped: 0, pass_rate: 100 })),
})

/** A tab of the web shop's Smoke suite. */
async function openTab(name: 'Tests' | 'Runs') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={[`/suites/smoke-web?tab=${name.toLowerCase()}`]}>
        <Routes><Route path="/suites/:suiteId" element={<SuiteCasesPage />} /></Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
  return screen.findByRole('tabpanel', { name })
}
async function openRuns() {
  const panel = await openTab('Runs')
  // "Recent Runs (n)", or what stands in their place.
  await within(panel).findByRole('heading')
  return panel
}
const runsOf = (panel: HTMLElement) => within(panel).getAllByRole('link', { name: /View run/ }).map((link) => link.getAttribute('href'))
const executions = () => document.querySelectorAll('[data-metric-card]')[1]?.textContent
const select = (projectId: string, releaseId: string | null = null) => act(() => {
  useProjectStore.setState({ activeProjectId: projectId, activeProject: projectId === ALL_PROJECTS_ID ? null : ({ id: projectId, name: projectId } as never) })
  useReleaseStore.getState().setActiveRelease(releaseId, projectId)
})

beforeEach(() => {
  vi.resetAllMocks()
  act(() => {
    useAuthStore.setState({ user: { id: 'eng', role: 'QA_ENGINEER' } as never })
    useTimeWindowStore.setState({ days: 7 })
  })
  vi.mocked(suitesService.get).mockImplementation(async (id) => SUITES.find((s) => s.id === id) ?? Promise.reject(new Error('404')))
  vi.mocked(suitesService.list).mockImplementation(async (projectId) => {
    const items = SUITES.filter((s) => !projectId || s.project_id === projectId)
    return { items, total: items.length }
  })
  vi.mocked(suitesService.listSuiteCases).mockResolvedValue({ items: [{ id: 'c-1', test_name: 'test_login', test_fingerprint: 'fp-1' } as never], total: 1 })
  // No project: the server adds up the suites of that name in every project the reader can open.
  readDetail.mockImplementation(async (projectId) => detailOf(projectId ? RUNS[projectId] : Object.values(RUNS).flat()))
  readHistory.mockResolvedValue({ points: [] } as never)
})
afterEach(() => {
  select(ALL_PROJECTS_ID)
  act(() => {
    useAuthStore.setState({ user: null })
    useTimeWindowStore.setState({ days: 30 })
  })
})

describe('SuiteCasesPage: whose runs the numbers come from', () => {
  it('for a suite of the selected project: that project, the window and the selected release, in both reads', async () => {
    select('project-1', 'rel-7')
    const panel = await openRuns()
    expect(runsOf(panel)).toEqual(['/runs/web-1'])
    expect(executions()).toBe('Executions10')
    expect(readDetail.mock.calls).toEqual([['project-1', 'Smoke', 7, 'rel-7']])
    await waitFor(() => expect(readHistory).toHaveBeenCalled())
    expect(readHistory.mock.lastCall).toEqual([{ projectId: 'project-1', suiteName: 'Smoke', days: 7, branch: undefined, releaseIds: ['rel-7'], limit: 500 }])
  })

  it('for a suite of another project, its wall clocks are read in its own project and without the selected project\'s release', async () => {
    select('project-2', 'rel-9')
    await openRuns()
    await waitFor(() => expect(readHistory).toHaveBeenCalled())
    for (const [asked] of readHistory.mock.calls) expect(asked).toMatchObject({ projectId: 'project-1', suiteName: 'Smoke', releaseIds: undefined })
  })

  it.each([
    { bar: 'All Projects', projectId: ALL_PROJECTS_ID },
    { bar: 'another project', projectId: 'project-2' },
  ])('with $bar selected the suite still shows its own project\'s runs only', async ({ projectId }) => {
    select(projectId, 'rel-9')
    const panel = await openRuns()
    expect(runsOf(panel)).toEqual(['/runs/web-1'])
    expect(executions()).toBe('Executions10')
    // The selected release is not this project's.
    expect(readDetail.mock.calls).toEqual([['project-1', 'Smoke', 7, null]])
  })

  it.each([
    { bar: 'All Projects', projectId: ALL_PROJECTS_ID },
    { bar: 'another project', projectId: 'project-2' },
  ])('with $bar selected, runs of another project\'s "Smoke" do not make an empty suite miss its rows', async ({ projectId }) => {
    select(projectId)
    vi.mocked(suitesService.listSuiteCases).mockResolvedValue({ items: [], total: 0 })
    readDetail.mockImplementation(async (asked) => detailOf(asked === 'project-1' ? [] : ['app-1']))
    await openTab('Tests')
    expect(await screen.findByText('No test cases in this suite')).toBeInTheDocument()
    await waitFor(() => expect(readDetail).toHaveBeenCalledWith('project-1', 'Smoke', 30, null))
    expect(screen.queryByText(/per-test rows are missing/)).toBeNull()
  })
})

describe('SuiteCasesPage: runs that could not be read', () => {
  it('are reported as such, not as "no runs in this window", and no tile reads 0', async () => {
    select('project-1')
    readDetail.mockRejectedValue(new Error('500'))
    const panel = await openRuns()
    expect(within(panel).getByRole('heading')).toHaveTextContent("Could not load the suite's runs")
    expect(within(panel).queryByText(/No runs in this window/)).toBeNull()
    expect(document.querySelector('[data-metric-card]')).toBeNull()
  })

  it('a window without runs says so, with its length', async () => {
    select('project-1')
    readDetail.mockResolvedValue(detailOf([]))
    const panel = await openRuns()
    expect(within(panel).getByRole('heading')).toHaveTextContent('No runs in this window')
    expect(within(panel).getByText('No run of this suite in the last 7 days.')).toBeInTheDocument()
  })
})
