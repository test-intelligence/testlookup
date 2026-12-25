/**
 * Run Compare: choosing what to compare (latest of a suite, two runs, swapped),
 * what a refused comparison says, filtering the changed tests, and asking for
 * the report. The real compare hooks run over mocked services.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { runCompareService } from '@/services/runCompareService'
import { runListService } from '@/services/runListService'
import { runsService } from '@/services/runsService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import RunComparePage from './RunComparePage'

vi.mock('@/services/runCompareService', () => ({ runCompareService: { compare: vi.fn(), compareLatestSuite: vi.fn(), generateReport: vi.fn() } }))
vi.mock('@/services/runListService', () => ({ runListService: { searchRuns: vi.fn(), getRun: vi.fn() } }))
vi.mock('@/services/runsService', () => ({ runsService: { list: vi.fn() } }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: () => true }) }))
// Sections with their own tests; the flows are three buttons here.
vi.mock('@/components/ai/AIAnalysisCompareSection', () => ({ default: () => null }))
vi.mock('@/components/runs/RunAdvisoryPanel', () => ({ default: () => null }))
vi.mock('@/components/runs/StatusFlowSection', () => ({
  default: ({ onSelectClassification: select }: { onSelectClassification: (c: string | null) => void }) => (
    <>
      <button onClick={() => select('fixed')}>flow: fixed</button>
      <button onClick={() => select(null)}>flow: unchanged</button>
      <button onClick={() => select('coverage_change')}>flow: coverage</button>
    </>
  ),
}))

const service = vi.mocked(runCompareService)
const LEFT = '11111111-1111-4111-8111-111111111111'
const RIGHT = '22222222-2222-4222-8222-222222222222'
const side = (id: string, build_number: string, branch: string) => ({
  id, project_id: 'p1', build_number, branch, commit_hash: null, status: 'FAILED', total_tests: 10, passed_tests: 8, failed_tests: 2,
  broken_tests: 0, skipped_tests: 0, pass_rate: 80, duration_ms: 1000, start_time: null, end_time: null, primary_suite_name: 'Auth', suite_names: ['Auth'],
})
const delta = (test_name: string, classification: string, left_status: string | null, right_status: string | null) => ({
  test_fingerprint: `fp-${test_name}`, test_name, suite_name: 'Auth', left_status, right_status, left_duration_ms: 1, right_duration_ms: 1,
  delta_duration_ms: null, classification,
})
const comparison = (left: string, right: string, over: object = {}) => ({
  left: side(left, left === LEFT ? '238' : '240', 'main'), right: side(right, right === LEFT ? '238' : '240', 'main'), scope: 'suite', suite_name: 'Auth',
  selection: null, ai_report: null, delta_total: 0, delta_passed: 0, delta_failed: 0, delta_broken: 0, delta_skipped: 0, delta_pass_rate: 0,
  delta_duration_ms: 0, new_failures: 1, fixed: 1, still_failing: 0, regressed: 0, improved: 0, new_tests: 0, removed_tests: 0, duration_spikes: 0,
  renamed: 0, coverage_changes: 0, truncated: false,
  test_deltas: [delta('logs in', 'new_failure', 'PASSED', 'BROKEN'), delta('logs out', 'fixed', 'FAILED', 'PASSED')], ...over,
})
const initialProject = useProjectStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  Element.prototype.scrollIntoView = vi.fn()
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } as never })
  service.compare.mockImplementation(async (left, right) => comparison(left, right) as never)
  vi.mocked(runsService.list).mockResolvedValue({ items: [
    { id: 'a', primary_suite_name: ' web ', suite_names: ['Web', ''] }, { id: 'b', primary_suite_name: null, suite_names: ['Auth', 'web'] },
  ] } as never)
  vi.mocked(runListService.searchRuns).mockResolvedValue({ items: [], total: 0, page: 1, size: 20, pages: 0 } as never)
  vi.mocked(runListService.getRun).mockImplementation(async (id) => ({ id, build_number: id === LEFT ? 238 : 240, status: 'FAILED' }) as never)
})
afterEach(() => {
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
  useProjectStore.setState(initialProject)
})

function show(search = '') {
  const router = createMemoryRouter([{ path: '/runs/compare', element: <RunComparePage /> }], { initialEntries: [`/runs/compare${search}`] })
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <RouterProvider router={router} />
    </SWRConfig>,
  )
  return { at: () => router.state.location.search }
}
const MANUAL = `?mode=manual&left=${LEFT}&right=${RIGHT}`
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const pick = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const options = (label: string) => within(screen.getByLabelText(label)).getAllByRole('option').map((option) => option.textContent)
/** The changed tests listed, and what happened to each. */
const changes = () => screen.getAllByRole('row').slice(1).map((row) => [row.children[0].textContent, row.children[2].textContent, row.children[4].textContent])

describe('choosing what to compare', () => {
  it('Compare latest compares a suite’s last two runs in the project, and says why those two', async () => {
    service.compareLatestSuite.mockResolvedValue(comparison(LEFT, RIGHT, {
      right: side(RIGHT, '240', 'release/2'),
      selection: { mode: 'latest_vs_previous', selection_reason: 'No earlier run on release/2; compared with main.' },
    }) as never)
    const { at } = show()
    // Each suite once, whatever its case or spaces, in order.
    await waitFor(() => expect(options('Suite name')).toEqual(['Select suite', 'Auth', 'web']))
    expect(screen.getByRole('button', { name: 'Compare latest' })).toBeDisabled()
    pick('Suite name', 'Auth')
    click('Compare latest')
    expect(at()).toBe('?mode=latest&suite=Auth')
    expect(await screen.findByText('Latest vs previous suite run')).toBeInTheDocument()
    expect(service.compareLatestSuite.mock.calls).toEqual([['Auth', 'p1']])
    expect(screen.getByText('No earlier run on release/2; compared with main.')).toBeInTheDocument()
    expect(screen.getByText('branch differs')).toBeInTheDocument()
  })

  it('two runs of one branch are said to be so', async () => {
    service.compare.mockResolvedValue(comparison(LEFT, RIGHT, { selection: { mode: 'explicit', selection_reason: 'Picked by hand.' } }) as never)
    show(MANUAL)
    expect(await screen.findByText('Manual comparison')).toBeInTheDocument()
    expect(screen.getByText('same branch')).toBeInTheDocument()
  })

  it('All projects cannot compare a suite’s latest runs, and says what to do', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
    show()
    await waitFor(() => expect(options('Suite name')).toContain('Auth'))
    pick('Suite name', 'Auth')
    expect(screen.getByRole('button', { name: 'Compare latest' })).toBeDisabled()
    expect(screen.getByText('Select a single project in the top project selector to compare latest suite runs.')).toBeInTheDocument()
  })

  it('Swap compares the same two the other way round', async () => {
    const { at } = show(`${MANUAL}&suite=Auth`)
    await screen.findByText('logs in')
    fireEvent.click(screen.getByTitle('Swap left and right'))
    expect(at()).toBe(`?mode=manual&left=${RIGHT}&right=${LEFT}&suite=Auth`)
    await waitFor(() => expect(service.compare).toHaveBeenLastCalledWith(RIGHT, LEFT, 'Auth'))
    await waitFor(() => expect(screen.getByText('Left (baseline)').parentElement).toHaveTextContent('240'))
    expect(screen.getByTestId('compare-left-picker')).toHaveTextContent('Build 240')
  })

  it('another suite scope drops the two runs picked under the old one', async () => {
    const { at } = show(MANUAL)
    await waitFor(() => expect(options('Suite scope')).toContain('Auth'))
    pick('Suite scope', 'Auth')
    click(/^Compare$/)
    expect(at()).toBe('?mode=manual&suite=Auth')
    expect(screen.getByText('Pick two runs to compare')).toBeInTheDocument()
  })

  // The options are the suites of the newest 100 runs.
  it('a linked suite no recent run has is still the one the page says it is using', async () => {
    show(`${MANUAL}&suite=Legacy`)
    await screen.findByText('logs in')
    expect(service.compare).toHaveBeenCalledWith(LEFT, RIGHT, 'Legacy')
    expect(screen.getByLabelText('Suite scope')).toHaveDisplayValue('Legacy')
    expect(screen.getByLabelText('Suite name')).toHaveDisplayValue('Legacy')
    // It is one of the choices, not a list of its own.
    await waitFor(() => expect(options('Suite scope')).toEqual(['All suites', 'Legacy', 'Auth', 'web']))
    pick('Suite scope', 'Auth')
    expect(options('Suite scope')).toEqual(['All suites', 'Auth', 'web'])
  })

  it('suites that cannot be read are said to be so, and can be asked for again', async () => {
    vi.mocked(runsService.list).mockRejectedValueOnce({ response: { status: 503, data: { detail: 'The run list is being rebuilt' } } })
    show()
    const reason = await screen.findByRole('alert')
    expect(reason).toHaveTextContent('The list of suites could not be read. The run list is being rebuilt')
    fireEvent.click(within(reason).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(options('Suite name')).toEqual(['Select suite', 'Auth', 'web']))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a failed read of a suite’s runs is not called "No runs found"', async () => {
    vi.mocked(runListService.searchRuns).mockRejectedValue(new Error('503'))
    show()
    await waitFor(() => expect(options('Suite name')).toContain('Auth'))
    pick('Suite name', 'Auth')
    await waitFor(() => expect(screen.queryByText('Loading runs…')).toBeNull())
    expect(screen.queryByText('No runs found for this suite')).toBeNull()
    vi.mocked(runListService.searchRuns).mockResolvedValue({ items: [], total: 0, page: 1, size: 20, pages: 0 } as never)
    fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No runs found for this suite')).toBeInTheDocument()
  })
})

describe('a comparison that is refused', () => {
  it.each([
    ['At least two completed runs are required for suite Auth.', 'Not enough data to compare'],
    ['Suite Auth was not found in the left and right run.', 'Not enough data to compare'],
    ['You do not have access to this run.', 'Could not load compare'],
  ])('"%s" is shown under "%s"', async (detail, title) => {
    service.compare.mockRejectedValue({ response: { data: { detail } } })
    show(MANUAL)
    expect(await screen.findByText(detail)).toBeInTheDocument()
    expect(screen.getByText(title)).toBeInTheDocument()
  })
})

describe('the changed tests', () => {
  it('a chip shows its count and lists only its tests; none left says so', async () => {
    show(MANUAL)
    await screen.findByText('logs in')
    expect(changes()).toEqual([['logs in', 'PASSED', 'BROKEN'], ['logs out', 'FAILED', 'PASSED']])
    click('New failures (1)')
    expect(changes()).toEqual([['logs in', 'PASSED', 'BROKEN']])
    click('Renamed (0)')
    expect(screen.getByText('No matching deltas')).toBeInTheDocument()
    click('All (2)')
    expect(changes()).toHaveLength(2)
  })

  it('a status flow lists its tests and brings the table into view; unchanged tests list all', async () => {
    show(MANUAL)
    await screen.findByText('logs in')
    click('flow: fixed')
    expect(changes()).toEqual([['logs out', 'FAILED', 'PASSED']])
    expect(screen.getByRole('button', { name: 'Fixed (1)' })).toHaveAttribute('aria-pressed', 'true')
    expect(vi.mocked(Element.prototype.scrollIntoView).mock.contexts).toEqual([document.querySelector('[data-delta-table]')])
    click('flow: unchanged')
    expect(changes()).toHaveLength(2)
    click('flow: coverage')
    expect(screen.getByRole('button', { name: 'Coverage changes (0)' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('an older server without the coverage bucket lists every change for that flow', async () => {
    service.compare.mockResolvedValue(comparison(LEFT, RIGHT, { coverage_changes: undefined }) as never)
    show(MANUAL)
    await screen.findByText('logs in')
    click('flow: fixed')
    click('flow: coverage')
    expect(screen.queryByRole('button', { name: /^Coverage changes/ })).toBeNull()
    expect(changes()).toHaveLength(2)
  })
})

describe('the comparison report', () => {
  it('is asked for once at a time and shown when it is ready', async () => {
    let answer!: (value: never) => void
    service.generateReport.mockImplementation(() => new Promise((resolve) => { answer = resolve }))
    show(MANUAL)
    await screen.findByText('logs in')
    click('Generate comparison report')
    expect(screen.getByRole('button', { name: 'Requesting report…' })).toBeDisabled()
    service.compare.mockResolvedValue(comparison(LEFT, RIGHT, { ai_report: {
      status: 'ready', executive_summary: 'Two login tests changed.', risk_level: 'HIGH', key_differences: [], new_risks: [], recommended_actions: [], confidence: 70,
    } }) as never)
    answer({} as never)
    expect(await screen.findByText('Two login tests changed.')).toBeInTheDocument()
    expect(service.generateReport.mock.calls).toEqual([[LEFT, RIGHT, 'Auth']])
  })

  it('a refusal is shown, goes away on the next try, and the button comes back', async () => {
    service.generateReport.mockRejectedValueOnce({ response: { data: { detail: 'The analysis queue is unavailable.' } } })
    show(MANUAL)
    await screen.findByText('logs in')
    click('Generate comparison report')
    expect(await screen.findByRole('alert')).toHaveTextContent('The analysis queue is unavailable.')
    service.generateReport.mockResolvedValue({} as never)
    click('Generate comparison report')
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
    expect(await screen.findByRole('button', { name: 'Generate comparison report' })).toBeEnabled()
  })
})
