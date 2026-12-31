/**
 * The Runs page's own actions: queueing an analysis for one run, for the ticked
 * ones, for every failed or matching one, and turning the table's pages. The
 * page runs with its real hooks and services; only the HTTP client is a
 * stand-in, so each test sees the request that would leave the browser.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { Link, MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/services/api'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { TestRun } from '@/types/runs'
import RunsPage from './RunsPage'

vi.mock('@/services/api', async (original) => ({ ...(await original<object>()), api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/hooks/useFeatureFlags', async (original) => ({ ...(await original<object>()), useFeatureEnabled: () => true }))
// The upload form has its own tests: here only what the page does once a file is in.
vi.mock('@/components/runs/UploadReportModal', () => ({ default: ({ onSuccess }: { onSuccess: (id: string) => void }) => <button onClick={() => onSuccess('run-77')}>Finish upload</button> }))
vi.mock('@/config/refreshIntervals', () => ({ REFRESH_INTERVALS: { REALTIME: 0, ACTIVE: 0, POLLING: 0, BACKGROUND: 0 } }))

const get = vi.mocked(api.get)
const post = vi.mocked(api.post)
const initial = { project: useProjectStore.getState(), release: useReleaseStore.getState(), auth: useAuthStore.getState(), days: useTimeWindowStore.getState().days }
const JOB = 'b0000000-0000-4000-8000-000000000001'
const TRIGGER = '/api/v1/agents/pipelines/bulk-trigger'
const TOKEN = expect.stringMatching(/^[0-9a-f]{32}$/)

/** Run n of `count`: the higher the number, the newer. */
const run = (n: number, over: Partial<TestRun> = {}): TestRun => ({
  id: `run-${n}`, build_number: `main-${n}`, status: 'FAILED', passed_tests: 8, failed_tests: 2, skipped_tests: 0, total_tests: 10,
  pass_rate: 80, created_at: new Date(Date.now() - (100 - n) * 3_600_000).toISOString(), ...over,
}) as TestRun
const runs = (count: number, from = 1) => Array.from({ length: count }, (_unused, i) => run(from + i)).reverse()
/** What the server holds; a release's own runs under `project/release`. */
let server: { runs: Record<string, TestRun[]>; job: string; signatures: () => Promise<unknown> }

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  useAuthStore.setState({ user: { id: 'me', role: 'QA_ENGINEER' } as never })
  open('p1')
  useTimeWindowStore.setState({ days: 30 })
  server = { runs: { p1: runs(3), p2: [] }, job: 'active', signatures: async () => ({ items: [], unavailable: [], max_ids: 50, rows_per_run_cap: 500 }) }
  get.mockImplementation(async (url: string, config) => {
    if (url === '/api/v1/runs') {
      const { project_id, release_id } = config?.params as { project_id: string; release_id?: string }
      const items = server.runs[release_id ? `${project_id}/${release_id}` : project_id] ?? []
      return { data: { items, total: items.length, page: 1, size: 500, pages: 1 } }
    }
    if (url.endsWith('/runs/failure-signatures')) return { data: await server.signatures() }
    if (url.endsWith('/runs/ai-verdicts')) return { data: { items: [], unavailable: [], max_ids: 25 } }
    if (url.endsWith('/runs/branches')) return { data: { items: [], total: 0 } }
    if (url.includes('/bulk-jobs/')) return { data: job() }
    return { data: undefined }
  })
})
afterEach(() => {
  useProjectStore.setState(initial.project, true)
  useReleaseStore.setState(initial.release, true)
  useAuthStore.setState(initial.auth, true)
  useTimeWindowStore.setState({ days: initial.days })
})

const open = (project: string | null) => useProjectStore.setState({ activeProjectId: project, activeProject: project ? { id: project, name: project } : null } as never)
const job = () => ({
  bulk_job_id: JOB, workflow_type: 'offline', source: 'selection', state: server.job, counters_source: 'redis', requested: 2, queued: 2, skipped_in_progress: 0,
  not_found: 0, matched: null, truncated: false, progress: { started: 0, in_progress: 0, completed: 0, passed: 0, failed: 0, not_started: 2 }, note: null,
})
/** A server of before the tracked jobs: it only says how many it queued. */
const queued = (n: number) => ({ data: { queued: n, not_found: 0 } })
const refused = (status: number, detail?: string) => Object.assign(new Error('refused'), { response: { status, data: { detail } } })

/** The address, and two ways the reader changes it outside the page's own controls. */
function Browser() {
  const { pathname, search } = useLocation()
  const navigate = useNavigate()
  return <><output>{pathname + search}</output><Link to="/runs?q=main">Main builds</Link><button onClick={() => void navigate(-1)}>Back</button></>
}
const show = async (address = '/runs') => {
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter initialEntries={[address]}><Browser /><RunsPage /></MemoryRouter></SWRConfig>)
  await screen.findByRole('table')
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
/** Issue 981: the question every bulk trigger asks first; only its confirm button sends. */
const confirmBulk = () => fireEvent.click(within(screen.getByTestId('runs-bulk-confirm')).getByRole('button', { name: /^Start/ }))
const menu = (item: string | RegExp) => { click('More actions'); fireEvent.click(screen.getByRole('menuitem', { name: item })) }
/** A bulk trigger from ⋯ or the table header, confirmed. */
const menuBulk = (item: string) => { menu(item); confirmBulk() }
const clickBulk = (button: string) => { click(button); confirmBulk() }
const tick = (label: string) => fireEvent.click(screen.getByRole('checkbox', { name: label }))
const ticked = () => screen.getByText(/^\d+ selected$/).textContent
/** The builds in the table, top to bottom. */
const builds = () => [...document.querySelectorAll('[data-run-build-label]')].map((link) => link.textContent)
const row = (n: number) => within(document.getElementById(`run-row-run-${n}`) as HTMLElement)

describe('one run', () => {
  it.each<[string, string, object, string, string]>([
    ['Re-trigger standard pipeline', '/api/v1/agents/pipelines/trigger', { test_run_id: 'run-2' }, 'Pipeline queued', 'Trigger failed'],
    ['Trigger deep investigation', '/api/v1/deep-investigate/run-2', { mode: 'deep' }, 'Deep investigation queued', 'Deep trigger failed'],
  ])('“%s” queues that run alone; refused, it is not called queued', async (title, url, body, done, failed) => {
    post.mockResolvedValueOnce({ data: {} }).mockRejectedValueOnce(refused(503))
    await show()
    fireEvent.click(row(2).getByTitle(title))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(done))
    expect(post).toHaveBeenCalledExactlyOnceWith(url, body, undefined)
    fireEvent.click(row(2).getByTitle(title))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(failed))
    expect(toast.success).toHaveBeenCalledTimes(1)
  })
})

describe('the ticked runs', () => {
  it('“Select all” takes the runs on this page; sent, they are unticked', async () => {
    server.runs.p1 = runs(30)
    post.mockResolvedValue(queued(25))
    await show()
    tick('Select all visible runs')
    expect(ticked()).toBe('25 selected')
    clickBulk('Bulk trigger')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Bulk-triggered 25 pipelines'))
    expect(post).toHaveBeenCalledExactlyOnceWith(TRIGGER, { run_ids: runs(25, 6).map((r) => r.id), workflow_type: 'offline', client_token: TOKEN }, { suppressToast: true })
    expect(ticked()).toBe('0 selected')
  })

  it('a run can be unticked, and “Select all” again clears them all', async () => {
    await show()
    tick('Select #main-3')
    tick('Select #main-2')
    tick('Select #main-3')
    expect(ticked()).toBe('1 selected')
    expect(screen.getByRole('checkbox', { name: 'Select all visible runs' })).toBePartiallyChecked()
    tick('Select all visible runs')
    expect(ticked()).toBe('3 selected')
    tick('Select all visible runs')
    expect(ticked()).toBe('0 selected')
    expect(screen.getByRole('button', { name: 'Bulk trigger' })).toBeDisabled()
  })

  it.each([['Bulk trigger', 'offline', 'Bulk trigger failed'], ['Bulk deep', 'deep', 'Bulk deep failed']])('a failed “%s” keeps them ticked for another try', async (button, kind, words) => {
    post.mockRejectedValueOnce(refused(503)).mockRejectedValueOnce(refused(422, 'None of these runs has results yet.')).mockResolvedValueOnce(queued(1))
    await show()
    tick('Select #main-3')
    clickBulk(button)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(words))
    expect(ticked()).toBe('1 selected')
    clickBulk(button)
    expect(await screen.findByText('None of these runs has results yet.')).toHaveAttribute('role', 'note')
    expect(post).toHaveBeenLastCalledWith(TRIGGER, { run_ids: ['run-3'], workflow_type: kind, client_token: TOKEN }, { suppressToast: true })
    expect(toast.error).toHaveBeenCalledTimes(1)
    expect(ticked()).toBe('1 selected')
    clickBulk(button)
    await waitFor(() => expect(ticked()).toBe('0 selected'))
    expect(screen.queryByText('None of these runs has results yet.')).not.toBeInTheDocument()
  })

  it('“Bulk deep” says how many it queued', async () => {
    post.mockResolvedValue(queued(1))
    await show()
    tick('Select #main-3')
    clickBulk('Bulk deep')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Bulk-queued deep investigation for 1 run'))
    expect(ticked()).toBe('0 selected')
  })

  it.each<[string, () => void]>([
    ['project is opened', () => open('p2')],
    ['release is picked', () => useReleaseStore.setState({ activeReleaseId: 'r9', scopedProjectId: 'p1' })],
  ])('are dropped when another %s', async (_what, change) => {
    server.runs = { ...server.runs, p2: runs(2, 50), 'p1/r9': runs(2, 50) }
    await show()
    tick('Select #main-3')
    tick('Select #main-2')
    act(change)
    await waitFor(() => expect(builds()).toEqual(['main-51', 'main-50']))
    expect(ticked()).toBe('0 selected')
  })

  it.each(['Bulk trigger', 'Bulk deep'])('“%s” answered after the switch leaves the new project’s ticks', async (button) => {
    server.runs.p2 = runs(2, 50)
    let answer: (value: unknown) => void = () => {}
    post.mockReturnValue(new Promise((resolve) => { answer = resolve }))
    await show()
    tick('Select #main-3')
    clickBulk(button)
    act(() => open('p2'))
    await waitFor(() => expect(builds()).toEqual(['main-51', 'main-50']))
    tick('Select #main-51')
    await act(async () => answer(queued(1)))
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    expect(ticked()).toBe('1 selected')
  })
})

describe('every failed run', () => {
  it.each([
    ['Trigger all failed (2)', 'offline', 'Triggered 2 failed runs', 'Trigger-all failed'],
    ['Deep all failed (2)', 'deep', 'Deep investigation queued for 2 runs', 'Deep-all failed'],
  ])('“%s” sends the failed ones and not the green one; a failure is said', async (item, kind, done, failed) => {
    server.runs.p1 = [run(3), run(2, { status: 'PASSED', failed_tests: 0 }), run(1)]
    post.mockResolvedValueOnce(queued(2)).mockRejectedValueOnce(refused(500)).mockRejectedValueOnce(refused(422, 'Too soon.')).mockResolvedValueOnce(queued(2))
    await show()
    menuBulk(item)
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(done))
    expect(post).toHaveBeenCalledExactlyOnceWith(TRIGGER, { run_ids: ['run-3', 'run-1'], workflow_type: kind, client_token: TOKEN }, { suppressToast: true })
    menuBulk(item)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(failed))
    expect(toast.success).toHaveBeenCalledTimes(1)
    menuBulk(item)
    expect(await screen.findByText('Too soon.')).toHaveAttribute('role', 'note')
    menuBulk(item)
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(2))
    expect(screen.queryByText('Too soon.')).not.toBeInTheDocument()
  })
})

describe('a bulk trigger asks first (issue 981)', () => {
  const question = () => screen.queryByTestId('runs-bulk-confirm')

  it.each([
    ['Bulk trigger', 'Start the analysis again for 2 selected runs? One pipeline is queued for each run.', 'Start analysis'],
    ['Bulk deep', 'Start deep investigation on 2 selected runs? Each one takes longer and costs more than a standard analysis.', 'Start deep investigation'],
  ])('one click on “%s” sends nothing: it names the count, and Cancel leaves the ticks', async (button, sentence, confirm) => {
    await show()
    tick('Select #main-3')
    tick('Select #main-2')
    click(button)
    expect(post).not.toHaveBeenCalled()
    expect(question()).toHaveTextContent(sentence)
    expect(within(question() as HTMLElement).getByRole('button', { name: confirm })).toBeEnabled()
    fireEvent.click(within(question() as HTMLElement).getByRole('button', { name: 'Cancel' }))
    expect(question()).toBeNull()
    expect(post).not.toHaveBeenCalled()
    expect(ticked()).toBe('2 selected')
  })

  it.each([
    ['Trigger all failed (2)', 'Start the analysis again for 2 failed runs?'],
    ['Deep all failed (2)', 'Start deep investigation on 2 failed runs?'],
  ])('one click on “%s” sends nothing until the question is confirmed', async (item, sentence) => {
    server.runs.p1 = [run(3), run(2, { status: 'PASSED', failed_tests: 0 }), run(1)]
    post.mockResolvedValue(queued(2))
    await show()
    menu(item)
    expect(post).not.toHaveBeenCalled()
    expect(question()).toHaveTextContent(sentence)
    confirmBulk()
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(question()).toBeNull())
  })

  it('the count asked is the count sent, even if a run is ticked while the question is open', async () => {
    post.mockResolvedValue(queued(1))
    await show()
    tick('Select #main-3')
    click('Bulk trigger')
    tick('Select #main-2')
    expect(question()).toHaveTextContent('1 selected run?')
    confirmBulk()
    await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith(TRIGGER, { run_ids: ['run-3'], workflow_type: 'offline', client_token: TOKEN }, { suppressToast: true }))
    // Only what was sent is unticked.
    await waitFor(() => expect(ticked()).toBe('1 selected'))
  })
})

describe('Re-trigger all matching', () => {
  const ask = async () => { await show(); menu('Re-trigger all matching (3)'); return within(screen.getByTestId('runs-retrigger-confirm')) }
  const sent = () => post.mock.calls.map(([, body]) => (body as { client_token: string }).client_token)

  it('a lost answer keeps the question open, and asking again cannot queue the batch twice', async () => {
    post.mockRejectedValueOnce(new Error('Network Error')).mockResolvedValueOnce(queued(3))
    const question = await ask()
    fireEvent.click(question.getByRole('button', { name: 'Re-trigger' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Re-trigger failed'))
    await waitFor(() => expect(question.getByRole('button', { name: 'Re-trigger' })).toBeEnabled())
    fireEvent.click(question.getByRole('button', { name: 'Re-trigger' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Re-triggered 3 matching runs'))
    expect(sent()).toEqual([TOKEN, sent()[0]])
    expect(screen.queryByTestId('runs-retrigger-confirm')).not.toBeInTheDocument()
  })

  it('a filter the server refuses closes the question with its words, which go when it is asked again', async () => {
    post.mockRejectedValueOnce(refused(422, 'days must be 0 to 365')).mockResolvedValueOnce(queued(3))
    const question = await ask()
    fireEvent.click(question.getByRole('button', { name: 'Re-trigger' }))
    expect(await screen.findByText('days must be 0 to 365')).toHaveAttribute('role', 'note')
    expect(screen.queryByTestId('runs-retrigger-confirm')).not.toBeInTheDocument()
    expect(toast.error).not.toHaveBeenCalled()
    menu('Re-trigger all matching (3)')
    fireEvent.click(within(screen.getByTestId('runs-retrigger-confirm')).getByRole('button', { name: 'Re-trigger' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Re-triggered 3 matching runs'))
    expect(screen.queryByText('days must be 0 to 365')).not.toBeInTheDocument()
  })

  // The server answers a token it has seen with the first batch, and queues nothing.
  it('a question left open is not carried into another project, nor is its token', async () => {
    server.runs.p2 = runs(2, 50)
    post.mockRejectedValueOnce(new Error('Network Error')).mockResolvedValueOnce(queued(2))
    fireEvent.click((await ask()).getByRole('button', { name: 'Re-trigger' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Re-trigger failed'))
    act(() => open('p2'))
    await waitFor(() => expect(builds()).toEqual(['main-51', 'main-50']))
    expect(screen.queryByTestId('runs-retrigger-confirm')).not.toBeInTheDocument()
    menu('Re-trigger all matching (2)')
    fireEvent.click(within(screen.getByTestId('runs-retrigger-confirm')).getByRole('button', { name: 'Re-trigger' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Re-triggered 2 matching runs'))
    expect(post).toHaveBeenLastCalledWith(TRIGGER, { run_filter: { project_id: 'p2', days: 30 }, workflow_type: 'offline', client_token: TOKEN }, { suppressToast: true })
    expect(sent()[1]).not.toBe(sent()[0])
  })

  it('what the server said about one project’s runs is not shown over another’s', async () => {
    server.runs.p2 = runs(2, 50)
    post.mockRejectedValueOnce(refused(422, 'days must be 0 to 365'))
    fireEvent.click((await ask()).getByRole('button', { name: 'Re-trigger' }))
    expect(await screen.findByText('days must be 0 to 365')).toBeInTheDocument()
    act(() => open('p2'))
    await waitFor(() => expect(builds()).toEqual(['main-51', 'main-50']))
    expect(screen.queryByText('days must be 0 to 365')).not.toBeInTheDocument()
  })
})

it('a cancelled bulk job brings the list up to date', async () => {
  post.mockImplementation(async () => { server.job = 'cancelled'; server.runs.p1 = [run(4), ...server.runs.p1]; return { data: job() } })
  await show(`/runs?bulk_job=${JOB}`)
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
  click('Cancel job')
  await waitFor(() => expect(builds()).toEqual(['main-4', 'main-3', 'main-2', 'main-1']))
  expect(post).toHaveBeenCalledExactlyOnceWith(`/api/v1/agents/pipelines/bulk-jobs/${JOB}/cancel`, undefined, { suppressToast: true })
})

it('an uploaded report opens its run', async () => {
  await show('/runs?upload=1')
  click('Finish upload')
  await waitFor(() => expect(document.querySelector('output')).toHaveTextContent('/runs/run-77'))
})

describe('the table’s pages', () => {
  it('“Timing” turns the order round and goes back to the first page', async () => {
    server.runs.p1 = runs(30)
    await show()
    click('Next page')
    expect(builds()).toEqual(['main-5', 'main-4', 'main-3', 'main-2', 'main-1'])
    click(/Timing/)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(builds()[0]).toBe('main-1')
    expect(builds()).toHaveLength(25)
  })

  it('start again at the first when another project is opened', async () => {
    server.runs = { p1: runs(30), p2: runs(2, 50) }
    await show()
    click('Next page')
    act(() => open('p2'))
    await waitFor(() => expect(screen.getByRole('main')).toHaveTextContent('Runs 2 in window'))
    expect(screen.getByRole('table')).toHaveTextContent('main-51')
  })

  it('start again at the first of a project that has several pages too', async () => {
    server.runs = { p1: runs(30), p2: runs(30, 50) }
    await show()
    click('Next page')
    act(() => open('p2'))
    await waitFor(() => expect(screen.getByRole('table')).toHaveTextContent('main-79'))
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
  })

  it('go back to the last one there is when runs left the window meanwhile', async () => {
    server.runs.p1 = runs(60)
    post.mockImplementation(async () => { server.job = 'cancelled'; server.runs.p1 = runs(27); return { data: job() } })
    await show(`/runs?bulk_job=${JOB}`)
    click('Next page')
    click('Next page')
    expect(screen.getByText('Page 3 of 3')).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    click('Cancel job')
    await waitFor(() => expect(screen.getByRole('main')).toHaveTextContent('Runs 27 in window'))
    expect(builds()).toEqual(['main-2', 'main-1'])
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
  })
})

describe('the failure signatures', () => {
  const grouped = async () => ({
    items: server.runs.p1.map((r) => ({ run_id: r.id, failing_tests: 2, read: 2, capped: false, dominant: 'boom', signatures: [{ signature: 'boom', label: 'Boom', count: 2, tests: ['a'] }] })),
    unavailable: [], max_ids: 50, rows_per_run_cap: 500,
  })
  const section = () => screen.getByRole('complementary', { name: 'Failure signatures' })
  const press = async () => fireEvent.click(await screen.findByRole('button', { name: /^Failure signatures/ }))

  it('already open, are brought back into view instead of opened twice', async () => {
    server.signatures = grouped
    await show()
    await press()
    const opened = section()
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll // jsdom has none
    await press()
    Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
    expect(scroll.mock.contexts).toEqual([opened])
    expect(section()).toBe(opened)
  })

  it('left open over another project, wait for that project’s own errors', async () => {
    server.signatures = grouped
    server.runs.p2 = runs(2, 50)
    await show()
    await press()
    expect(within(section()).getByText('1 signature across 3 failed builds')).toBeInTheDocument()
    server.signatures = () => new Promise(() => {})
    act(() => open('p2'))
    await waitFor(() => expect(section()).toHaveTextContent('Grouping the failed builds by their error…'))
    expect(section()).not.toHaveTextContent('Boom')
  })
})

it('“Build history” names no last green build when none was green', async () => {
  await show()
  click(/^Build history/)
  expect(screen.getByRole('region', { name: 'Average pass rate' })).toHaveTextContent('80.0%')
  expect(screen.queryByText('Last green build')).not.toBeInTheDocument()
})

it('the search box follows the address when the reader goes back', async () => {
  await show('/runs?q=nightly')
  expect(screen.getByRole('searchbox', { name: 'Search runs' })).toHaveValue('nightly')
  fireEvent.click(screen.getByRole('link', { name: 'Main builds' }))
  await waitFor(() => expect(screen.getByRole('searchbox', { name: 'Search runs' })).toHaveValue('main'))
  click('Back')
  await waitFor(() => expect(screen.getByRole('searchbox', { name: 'Search runs' })).toHaveValue('nightly'))
})

it('without a project it asks for one, and requests no runs', () => {
  open(null)
  render(<SWRConfig value={{ provider: () => new Map() }}><MemoryRouter><RunsPage /></MemoryRouter></SWRConfig>)
  expect(screen.getByText('No project selected')).toBeInTheDocument()
  expect(get).not.toHaveBeenCalledWith('/api/v1/runs', expect.anything())
})
