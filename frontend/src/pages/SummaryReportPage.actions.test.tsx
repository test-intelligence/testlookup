/**
 * Summary report: the HTML analysis report, an export that goes wrong, the
 * aggregation kept in a saved view and in the browser, trying a failed read
 * again, and how the per-suite table sorts. Real hooks over mocked services.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { createSavedView, listSavedViews } from '@/services/savedViewsService'
import { summaryReportService } from '@/services/summaryReportService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import SummaryReportPage from './SummaryReportPage'

vi.mock('@/services/summaryReportService', () => ({
  summaryReportService: { get: vi.fn(), requestExport: vi.fn(), downloadPdf: vi.fn(), downloadXlsx: vi.fn(), downloadAnalysisReport: vi.fn(), listExports: vi.fn() },
}))
const roleHere = vi.hoisted(() => vi.fn())
vi.mock('@/services/permissionsService', () => ({ permissionsService: { getMine: (id: string) => roleHere(id) } }))
vi.mock('@/services/savedViewsService', () => ({ listSavedViews: vi.fn(), createSavedView: vi.fn(), updateSavedView: vi.fn(), deleteSavedView: vi.fn() }))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [] } }) }))
// The charts have their own tests.
vi.mock('@/components/reports/catalogue/SummaryCatalogue', () => ({ default: () => null }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

const service = vi.mocked(summaryReportService)
const suite = (suite_name: string, last_run_at: string | null, over: object = {}) => ({
  suite_name, total: 10, passed: 9, failed: 1, skipped: 0, broken: 0, pass_rate_pct: 90, weighted_pass_rate_pct: 90, last_run_at, ...over,
})
const SUITES = [suite('cart', '2026-12-20T10:00:00Z'), suite('auth', null), suite('web', '2026-12-23T10:00:00Z')]
const report = (over: object = {}) => ({
  project_id: 'p1', project_name: 'Web Shop', mode: 'latest', window_days: 7, generated_at: '2026-12-24T12:00:00Z',
  totals: {
    total_test_cases: 30, passed: 27, failed: 3, skipped: 0, broken: 0, evaluated: 30,
    pass_rate_pct: 90, fail_rate_pct: 10, skip_rate_pct: 0, broken_rate_pct: 0, weighted_pass_rate_pct: 90,
  },
  run_count: 4, runs_per_day: null, avg_duration_ms: 1000, latest_run_at: '2026-12-23T10:00:00Z', flaky_test_count: 0, flaky_rate_pct: 0,
  suites: SUITES, top_failing_tests: [], ...over,
})
/** The files the browser was told to save. */
let saved: string[]
const initialProject = useProjectStore.getState()
const initialAuth = useAuthStore.getState()
const initialWindow = useTimeWindowStore.getState()
const initialRelease = useReleaseStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers({ now: new Date('2026-12-24T12:00:00Z'), toFake: ['Date'] })
  localStorage.clear()
  sessionStorage.clear()
  saved = []
  Object.assign(URL, { createObjectURL: () => 'blob:file', revokeObjectURL: vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { saved.push(this.download) })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Web  Shop' } as never })
  useAuthStore.setState({ user: { id: 'me', role: 'QA_LEAD' } as never })
  useTimeWindowStore.setState({ days: 7 })
  service.get.mockResolvedValue(report() as never)
  service.requestExport.mockResolvedValue({ delivery: 'download', dispatched: null, export: null } as never)
  service.listExports.mockResolvedValue([])
  vi.mocked(listSavedViews).mockResolvedValue([])
  roleHere.mockResolvedValue({ project_id: 'p1', project_role: 'QA_ENGINEER' })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  Reflect.deleteProperty(URL, 'createObjectURL')
  Reflect.deleteProperty(URL, 'revokeObjectURL')
  localStorage.clear()
  sessionStorage.clear()
  useProjectStore.setState(initialProject)
  useAuthStore.setState(initialAuth)
  useTimeWindowStore.setState(initialWindow)
  useReleaseStore.setState(initialRelease)
})

async function show() {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={['/reports/summary']}><SummaryReportPage /></MemoryRouter>
    </SWRConfig>,
  )
  await screen.findByText('Total tests')
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const item = (name: string) => screen.getByRole('menuitem', { name })
const pick = (name: string) => {
  click('More actions')
  fireEvent.click(item(name))
}
const asked = () => service.get.mock.lastCall?.[0]
/** What axios throws for a refused request: a message of its own, and the server's reason in the answer. */
const refused = (detail: string) => Object.assign(new Error('Request failed with status code 409'), { response: { status: 409, data: { detail } } })

describe('the analysis report', () => {
  it.each([
    ['1d', 'testlookup-report-web-shop-20261224.html'],
    ['7d', 'testlookup-report-web-shop-20261224-weekly.html'],
  ] as const)('(%s) is one download at a time, saved as %s', async (window, file) => {
    let answer!: (blob: Blob) => void
    service.downloadAnalysisReport.mockImplementation(() => new Promise((resolve) => { answer = resolve }))
    await show()
    pick(`Analysis report (${window})`)
    click('More actions')
    expect(item(`Generating analysis report (${window})…`)).toBeDisabled()
    expect(item(`Analysis report (${window === '1d' ? '7d' : '1d'})`)).toBeDisabled()
    answer(new Blob(['<html>']))
    await waitFor(() => expect(saved).toEqual([file]))
    expect(service.downloadAnalysisReport.mock.calls).toEqual([[{ project_id: 'p1', window }]])
    expect(toast.success).toHaveBeenCalledWith('Analysis report downloaded')
    await waitFor(() => expect(item(`Analysis report (${window})`)).toBeEnabled())
  })

  it.each([
    ['QA_LEAD', 'TESTER', false],
    ['QA_LEAD', 'QA_ENGINEER', true],
    ['TESTER', 'QA_LEAD', false], // the lower of the two roles decides
  ])('an account %s who is %s in the project is offered it: %s', async (account, here, offered) => {
    useAuthStore.setState({ user: { id: 'me', role: account } as never })
    roleHere.mockResolvedValue({ project_id: 'p1', project_role: here })
    await show()
    if (account !== 'TESTER') await waitFor(() => expect(roleHere).toHaveBeenCalledWith('p1'))
    click('More actions')
    expect(item('Export PDF')).toBeEnabled()
    if (offered) expect(await screen.findByRole('menuitem', { name: 'Analysis report (1d)' })).toBeEnabled()
    else expect(screen.queryByRole('menuitem', { name: /Analysis report/ })).toBeNull()
  })

  it('a refusal says why and can be tried again', async () => {
    service.downloadAnalysisReport.mockRejectedValueOnce(refused('The report is still being built')).mockRejectedValueOnce(new Error('Network Error'))
    await show()
    pick('Analysis report (1d)')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('The report is still being built'))
    pick('Analysis report (1d)')
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith('Failed to download analysis report'))
    expect(saved).toEqual([])
    expect(toast.success).not.toHaveBeenCalled()
  })
})

describe('Export', () => {
  it.each([
    ['Export PDF', service.downloadPdf, 'summary-web_shop-30d-window.pdf', 'Summary PDF downloaded'],
    ['Export Excel', service.downloadXlsx, 'summary-web_shop-30d-window.xlsx', 'Summary Excel workbook downloaded'],
  ])('%s names its file after the project, the window and the aggregation', async (name, download, file, message) => {
    vi.mocked(download).mockResolvedValue(new Blob(['x']))
    useTimeWindowStore.setState({ days: 30 })
    await show()
    fireEvent.click(screen.getByRole('radio', { name: 'All runs in window' }))
    await waitFor(() => expect(asked()).toEqual({ project_id: 'p1', days: 30, mode: 'window' }))
    await screen.findByText('Total tests')
    pick(name)
    await waitFor(() => expect(saved).toEqual([file]))
    expect(toast.success).toHaveBeenCalledWith(message)
  })

  it('a failed export says why and can be tried again', async () => {
    service.requestExport.mockRejectedValueOnce(refused('Too many exports')).mockRejectedValueOnce(new Error('Network Error'))
    await show()
    pick('Export PDF')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Too many exports'))
    pick('Export Excel')
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith('Failed to download the Excel workbook'))
    expect(saved).toEqual([])
  })

  it('a queued export no worker picked up says so, and is listed at once', async () => {
    service.requestExport.mockResolvedValue({ delivery: 'background', dispatched: false, export: null } as never)
    await show()
    await waitFor(() => expect(service.listExports).toHaveBeenCalled())
    const before = service.listExports.mock.calls.length
    pick('Export PDF in background')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      'The export is queued, but the worker could not be reached. Retry it from Background exports.'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(saved).toEqual([])
    await waitFor(() => expect(service.listExports.mock.calls.length).toBeGreaterThan(before))
  })
})

describe('the aggregation', () => {
  const chosen = () => screen.getAllByRole('radio', { checked: true }).map((radio) => radio.textContent)
  const view = (name: string, filters: object) => ({
    id: name, user_id: 'me', project_id: 'p1', name, description: null, page: 'summary_report', is_shared: false, is_default: false,
    created_at: '2026-12-01T00:00:00Z', updated_at: null, filters: { kind: 'report_view', page: 'summary_report', ...filters },
  })

  it('a saved view brings its own, with its window; one without keeps the current', async () => {
    vi.mocked(listSavedViews).mockResolvedValue([view('Volume', { window: 30, summary: { mode: 'window' } }), view('Old', { window: 14, summary: { mode: 'other' } })] as never)
    await show()
    click('Views')
    fireEvent.click(await screen.findByRole('button', { name: 'Volume' }))
    await waitFor(() => expect(asked()).toEqual({ project_id: 'p1', days: 30, mode: 'window' }))
    expect(chosen()).toEqual(expect.arrayContaining(['All runs in window']))
    click('Views')
    fireEvent.click(await screen.findByRole('button', { name: 'Old' }))
    await waitFor(() => expect(asked()).toEqual({ project_id: 'p1', days: 14, mode: 'window' }))
  })

  it('is saved with a view', async () => {
    vi.mocked(createSavedView).mockResolvedValue({} as never)
    await show()
    fireEvent.click(screen.getByRole('radio', { name: 'All runs in window' }))
    await screen.findByText('Total tests')
    click('Views')
    fireEvent.change(screen.getByRole('textbox', { name: 'Save current view' }), { target: { value: 'Volume' } })
    fireEvent.submit(screen.getByRole('form', { name: 'Save current view' }))
    await waitFor(() => expect(createSavedView).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Volume', filters: { kind: 'report_view', page: 'summary_report', window: 7, summary: { mode: 'window' } },
    })))
  })

  it.each([['window', 'window'], ['latest', 'latest'], ['junk', 'latest']])('a browser that kept "%s" opens on %s', async (kept, mode) => {
    localStorage.setItem('summary-report.mode', kept)
    await show()
    expect(asked()).toEqual({ project_id: 'p1', days: 7, mode })
  })
})

it('a browser that blocks its storage still opens the report', async () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new DOMException('denied', 'SecurityError') })
  await show()
  expect(asked()).toEqual({ project_id: 'p1', days: 7, mode: 'latest' })
})

it('a failed read is not an empty report: Retry reads it again', async () => {
  service.get.mockRejectedValueOnce(Object.assign(new Error('500'), { response: { status: 500 } }))
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter><SummaryReportPage /></MemoryRouter>
    </SWRConfig>,
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 500')
  expect(screen.queryByText('No executions in this window')).toBeNull()
  click('Retry')
  expect(await screen.findByText('Total tests')).toBeInTheDocument()
})

it('a release the server could not filter by is said, with the server’s own reason', async () => {
  useReleaseStore.setState({ activeReleaseId: 'rel-1', scopedProjectId: 'p1' })
  service.get.mockResolvedValue(report({ meta: {
    schema_version: 2, scope: { projects: [{ id: 'p1', name: 'Web Shop' }], releases: [], suites: [], window: { from: '2026-12-17', to: '2026-12-24', days: 7, timezone: 'UTC' } },
    totals: { matched_runs: 4, total_runs: 4, matched_executions: 30, total_executions: 30 }, pass_rate_basis: 'unique_tests',
    ignored_filters: [{ dimension: 'suite', reason: 'No such suite.' }, { dimension: 'release', reason: 'These runs name no release.' }],
    truncated: false, truncated_total: null, measured: true, reason: null, includes_in_progress: 0, partial_day: null, generated_at: '2026-12-24T12:00:00Z', as_of: '2026-12-24T12:00:00Z',
  } }) as never)
  await show()
  expect(screen.getByText('All releases')).toHaveAttribute('title', expect.stringMatching(/across all releases\. These runs name no release\.$/))
})

it('a figure the server left out reads “—”, never 0', async () => {
  service.get.mockResolvedValue(report({ suites: [suite('cart', null, { failed: null, pass_rate_pct: null })] }) as never)
  await show()
  const cells = within(screen.getByRole('row', { name: /cart/ })).getAllByRole('cell').map((cell) => cell.textContent)
  // Suite, total, passed, failed, skipped, broken, pass %, last run.
  expect(cells).toEqual(['cart', '10', '9', '—', '0', '0', '—', '—'])
})

describe('the per-suite table', () => {
  const table = () => screen.getByRole('region', { name: 'Per-suite breakdown table' })
  const names = () => within(table()).getAllByRole('link').map((link) => link.textContent)
  const header = (name: RegExp) => within(table()).getByRole('columnheader', { name })

  it('starts with the suite that ran last; a suite that never ran is at the end; each header turns its own order round', async () => {
    await show()
    expect(names()).toEqual(['web', 'cart', 'auth'])
    expect(header(/^Last run/)).toHaveAttribute('aria-sort', 'descending')
    fireEvent.click(header(/^Last run/))
    expect(names()).toEqual(['auth', 'cart', 'web'])
    fireEvent.click(header(/^Suite/))
    expect(names()).toEqual(['auth', 'cart', 'web'])
    expect(header(/^Suite/)).toHaveAttribute('aria-sort', 'ascending')
    fireEvent.click(header(/^Suite/))
    expect(names()).toEqual(['web', 'cart', 'auth'])
    // Back to the dates: newest first again.
    fireEvent.click(header(/^Last run/))
    expect(header(/^Last run/)).toHaveAttribute('aria-sort', 'descending')
    expect(header(/^Suite/)).not.toHaveAttribute('aria-sort')
  })

  it('has a Step % column only when a suite reported steps', async () => {
    service.get.mockResolvedValue(report({ suites: [suite('web', null, { step_success_rate: 87.5, passed_steps: 7, total_steps: 8 }), suite('cart', null)] }) as never)
    await show()
    expect(header(/^Step %/)).toBeInTheDocument()
    expect(screen.getByTitle('7 / 8 steps passed')).toHaveTextContent('87.5%')
    expect(screen.getByRole('link', { name: 'cart' }).closest('tr')?.children[7]).toHaveTextContent('—')
  })

  it('without steps has no such column, and a report with no suites says so', async () => {
    await show()
    expect(within(table()).queryByRole('columnheader', { name: /^Step %/ })).toBeNull()
    service.get.mockResolvedValue(report({ suites: [] }) as never)
    fireEvent.click(screen.getByRole('radio', { name: 'All runs in window' }))
    expect(await screen.findByText('No suites with executions in this window.')).toBeInTheDocument()
  })
})
