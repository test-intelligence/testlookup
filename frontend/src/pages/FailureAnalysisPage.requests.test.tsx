/**
 * What the Failures page asks of the server on the reader's behalf: tagging
 * every uncategorised failure, writing to the suite owner, muting a test. The
 * page runs with its real hooks and services; only the HTTP client is a
 * stand-in, so each test sees the request that would leave the browser.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { api } from '@/services/api'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import FailureAnalysisPage from './FailureAnalysisPage'

vi.mock('@/services/api', async (original) => ({ ...(await original<object>()), api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), loading: vi.fn(), dismiss: vi.fn() }) }))
// The lazily loaded chart sections have their own tests.
vi.mock('@/components/reports/catalogue/FailureGroupsSection', () => ({ default: () => null }))
vi.mock('@/config/refreshIntervals', () => ({ REFRESH_INTERVALS: { REALTIME: 0, ACTIVE: 0, POLLING: 0, BACKGROUND: 0 } }))

const get = vi.mocked(api.get)
const post = vi.mocked(api.post)
const say = vi.mocked(toast)
const initial = { project: useProjectStore.getState(), auth: useAuthStore.getState(), days: useTimeWindowStore.getState().days }

const top = (test_name: string, fail_count: number, suite_name: string | null = 'Checkout') =>
  ({ test_name, fail_count, suite_name, test_fingerprint: `fp-${test_name}`, last_failed_run_id: 'run-9' })
const day = (date: string, failed: number, passed = 10) => ({ date, passed, failed, skipped: 0, broken: 0, total: passed + failed, pass_rate: 90 })
/** What the server holds. */
let server: { top: unknown[]; categories: unknown[]; flaky: unknown[]; trend: unknown[] }

const reply = async (url: string): Promise<{ data: unknown }> => {
  if (url.endsWith('/analytics/top-failing')) return { data: { items: server.top } }
  if (url.endsWith('/analytics/failure-categories')) return { data: { items: server.categories } }
  if (url.endsWith('/analytics/flaky-tests')) return { data: { items: server.flaky } }
  if (url.endsWith('/metrics/trends')) return { data: { data: server.trend } }
  if (url.endsWith('/runs')) return { data: { items: [{ id: 'r1', primary_suite_name: 'Checkout', suite_names: ['Checkout'] }] } }
  return { data: undefined }
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  useAuthStore.setState({ user: { id: 'me', role: 'QA_LEAD' } as never })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } } as never)
  useTimeWindowStore.setState({ days: 7 })
  say.loading.mockReturnValue('sending')
  server = { top: [top('pay by card', 4)], categories: [{ category: 'UNKNOWN', count: 9 }, { category: 'FLAKY', count: 1 }], flaky: [], trend: [day('2026-08-03', 4), day('2026-08-04', 6)] }
  get.mockImplementation(reply)
})
afterEach(() => {
  resetAppMutate()
  useProjectStore.setState(initial.project, true)
  useAuthStore.setState(initial.auth, true)
  useTimeWindowStore.setState({ days: initial.days })
})

const mount = (search = '') => render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><SwrMutateBridge /><MemoryRouter initialEntries={[`/failures${search}`]}><FailureAnalysisPage /></MemoryRouter></SWRConfig>)
const show = async (search = '') => {
  mount(search)
  await screen.findByRole('link', { name: /Open triage queue/ })
}
/** The window a request asked for. */
const windowOf = (options: unknown) => (options as { params?: { days?: number } } | undefined)?.params?.days
/** The server answers everything except `path`. */
const unreadable = (path: string) => get.mockImplementation(async (url) => {
  if (url.endsWith(path)) throw { response: { status: 504, data: { detail: 'The read took too long.' } } }
  return reply(url)
})
/** The failing test's row is on the screen. */
const row = (name: string) => screen.findByRole('button', { name: `Mute test ${name}` })
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const menu = (item: string) => { click('More actions'); fireEvent.click(screen.getByRole('menuitem', { name: item })) }
const refused = (detail?: string) => (detail ? { response: { status: 409, data: { detail } } } : new Error('Network Error'))
const everyProject = () => useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null } as never)

const PREVIEW = '/api/v1/analytics/classify-uncategorized/preview'
const WRITE = '/api/v1/analytics/classify-uncategorized'
/** The server's count of what the write would tag, then the write's own answer. */
const classifyServer = (count: number | Error, write: () => Promise<unknown>) => post.mockImplementation(async (url) => {
  if (url === PREVIEW) { if (count instanceof Error) throw count; return { data: { would_update: count } } }
  return write()
})
const writes = () => post.mock.calls.filter(([url]) => url === WRITE)
/** Issue 981: the question a category button opens; only its confirm button writes. */
const question = () => screen.findByTestId('classify-confirm')
const confirmClassify = async (label: RegExp) => {
  const strip = await question()
  await waitFor(() => expect(within(strip).getByRole('button', { name: label })).toBeEnabled())
  fireEvent.click(within(strip).getByRole('button', { name: label }))
}

describe('Classify uncategorised failures', () => {
  const open = async () => { await show(); await row('pay by card'); menu('Classify uncategorised failures') }

  it('one click on a category writes nothing: it asks, with the count the server would tag', async () => {
    classifyServer(37, async () => ({ data: { updated: 37, category: 'INFRASTRUCTURE' } }))
    await open()
    click(/^Infrastructure/)
    const strip = await question()
    await waitFor(() => expect(strip).toHaveTextContent('Tag 37 uncategorised failures in the last 7 days as Infrastructure?'))
    // Issue 981: the question says what can be taken back, now that the page offers Undo.
    expect(strip).toHaveTextContent('The tags also teach the classifier. This page offers Undo for an hour afterwards; after that, each test would have to be corrected by hand.')
    expect(post).toHaveBeenCalledExactlyOnceWith(PREVIEW, { project_id: 'p1', category: 'INFRASTRUCTURE', days: 7 }, { suppressToast: true })
    expect(writes()).toEqual([])
    fireEvent.click(within(strip).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByTestId('classify-confirm')).toBeNull()
    expect(writes()).toEqual([])
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('a count that cannot be read still asks before writing; nothing uncategorised writes nothing', async () => {
    classifyServer(new Error('Network Error'), async () => ({ data: { updated: 3, category: 'FLAKY' } }))
    await open()
    click(/^Flaky/)
    await waitFor(async () => expect(await question()).toHaveTextContent('Tag every uncategorised failure in the last 7 days as Flaky?'))
    expect(writes()).toEqual([])

    classifyServer(0, async () => ({ data: { updated: 0, category: 'TEST_DATA' } }))
    click(/^Test Data/i)
    await waitFor(async () => expect(await question()).toHaveTextContent('No failure in the last 7 days is uncategorised, so there is nothing to tag.'))
    await confirmClassify(/^OK$/)
    expect(screen.queryByTestId('classify-confirm')).toBeNull()
    expect(writes()).toEqual([])
  })

  it.each<[number, string]>([
    [12, 'Tagged 12 failures as product bug.'],
    [1, 'Tagged 1 failure as product bug.'],
    [0, 'No uncategorised failures in this window.'],
  ])('confirmed, it tags the window’s failures in this project; %i changed is said', async (updated, words) => {
    // The count is read before the write, so the two can differ (a run arrived in between).
    classifyServer(12, async () => ({ data: { updated, category: 'PRODUCT_BUG' } }))
    await open()
    click(/^Product Bug/i)
    await confirmClassify(/^Tag as Product Bug$/)
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(words))
    expect(writes()).toEqual([[WRITE, { project_id: 'p1', category: 'PRODUCT_BUG', days: 7 }, undefined]])
    expect(screen.queryByText(/has no category yet will be tagged/)).not.toBeInTheDocument()
  })

  it('touches only the suite on the screen, and names it before anything is sent', async () => {
    classifyServer(2, async () => ({ data: { updated: 2, category: 'FLAKY' } }))
    await show()
    fireEvent.change(await screen.findByLabelText('Test suite'), { target: { value: 'Checkout' } })
    await row('pay by card')
    menu('Classify uncategorised failures')
    expect(screen.getByText(/Every failing test in the last/)).toHaveTextContent('Every failing test in the last 7 days in Checkout that has no category yet will be tagged')
    click(/^Flaky/)
    await waitFor(async () => expect(await question()).toHaveTextContent('Tag 2 uncategorised failures in the last 7 days in Checkout as Flaky?'))
    await confirmClassify(/^Tag as Flaky$/)
    await waitFor(() => expect(writes()).toHaveLength(1))
    expect(post.mock.calls.map(([, body]) => body)).toEqual([
      { project_id: 'p1', category: 'FLAKY', days: 7, suite_name: 'Checkout' },
      { project_id: 'p1', category: 'FLAKY', days: 7, suite_name: 'Checkout' },
    ])
  })

  it.each([['You do not have access to this project', 'You do not have access to this project'], [undefined, 'Network Error']])('refused (%s) says so and stays open for another try', async (detail, words) => {
    classifyServer(4, async () => { throw refused(detail) })
    await open()
    click(/^Infrastructure/)
    await confirmClassify(/^Tag as Infrastructure$/)
    expect(screen.getByRole('button', { name: /^Test Data/i })).toBeDisabled()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(words))
    await waitFor(() => expect(screen.getByRole('button', { name: /^Test Data/i })).toBeEnabled())
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('across all projects asks for one project instead', async () => {
    everyProject()
    await open()
    click(/^Flaky/)
    expect(toast.error).toHaveBeenCalledWith('Pick a specific project to classify failures.')
    expect(post).not.toHaveBeenCalled()
  })

  describe('Undo (issue 981)', () => {
    const UNDO = '/api/v1/analytics/classify-uncategorized/undo'
    /** The preview, the write (answering with the server's undo token), then whatever the undo answers. */
    const undoServer = (tagged: Record<string, unknown>, undo: () => Promise<unknown>) => post.mockImplementation(async (url) => {
      if (url === PREVIEW) return { data: { would_update: 12 } }
      if (url === UNDO) return undo()
      return { data: { category: 'PRODUCT_BUG', ...tagged } }
    })
    const tag = async () => {
      await open()
      click(/^Product Bug/i)
      await confirmClassify(/^Tag as Product Bug$/)
      return screen.findByTestId('classify-undo')
    }
    const categoryReads = () => get.mock.calls.filter(([url]) => url.endsWith('/analytics/failure-categories')).length

    it('offers Undo in the page after tagging; Undo sends the server’s token, says how many returned and reads the categories again', async () => {
      undoServer({ updated: 12, undo_token: 'token-from-the-server', undo_expires_in_seconds: 3600 }, async () => ({ data: { reverted: 11, left_unchanged: 1 } }))
      const notice = await tag()
      expect(notice).toHaveTextContent('Tagged 12 failures as Product Bug. You can undo this for the next 60 minutes, while you stay on this page.')
      expect(post.mock.calls.filter(([url]) => url === UNDO)).toEqual([])
      const readsBefore = categoryReads()

      fireEvent.click(within(notice).getByRole('button', { name: 'Undo' }))

      await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith('Returned 11 failures to uncategorised. 1 was changed again since and left as it is.'))
      // The body names the project and the token, and no test: the server holds what the click tagged.
      expect(post.mock.calls.filter(([url]) => url === UNDO)).toEqual([[UNDO, { project_id: 'p1', undo_token: 'token-from-the-server' }, { suppressToast: true }]])
      expect(screen.queryByTestId('classify-undo')).toBeNull()
      await waitFor(() => expect(categoryReads()).toBeGreaterThan(readsBefore))
    })

    it('says one failure in the singular, and that nothing returned when every tag was changed since', async () => {
      undoServer({ updated: 1, undo_token: 'token-from-the-server', undo_expires_in_seconds: 3600 }, async () => ({ data: { reverted: 1, left_unchanged: 0 } }))
      const notice = await tag()
      expect(notice).toHaveTextContent('Tagged 1 failure as Product Bug.')
      fireEvent.click(within(notice).getByRole('button', { name: 'Undo' }))
      await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith('Returned 1 failure to uncategorised.'))

      undoServer({ updated: 3, undo_token: 'another-server-token', undo_expires_in_seconds: 3600 }, async () => ({ data: { reverted: 0, left_unchanged: 3 } }))
      menu('Classify uncategorised failures')
      click(/^Product Bug/i)
      await confirmClassify(/^Tag as Product Bug$/)
      fireEvent.click(within(await screen.findByTestId('classify-undo')).getByRole('button', { name: 'Undo' }))
      await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith('Nothing was returned to uncategorised. 3 were changed again since and left as they are.'))
    })

    it('offers no Undo button when the server kept no record, and nothing at all when nothing was tagged; Dismiss removes the notice', async () => {
      undoServer({ updated: 4 }, async () => { throw new Error('never asked') })
      const notice = await tag()
      expect(notice).toHaveTextContent('Tagged 4 failures as Product Bug. Undo is not available for this one: to change a tag, correct that test by hand.')
      expect(within(notice).queryByRole('button', { name: 'Undo' })).toBeNull()
      fireEvent.click(within(notice).getByRole('button', { name: 'Dismiss' }))
      expect(screen.queryByTestId('classify-undo')).toBeNull()

      undoServer({ updated: 0 }, async () => { throw new Error('never asked') })
      menu('Classify uncategorised failures')
      click(/^Product Bug/i)
      await confirmClassify(/^Tag as Product Bug$/)
      await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith('No uncategorised failures in this window.'))
      expect(screen.queryByTestId('classify-undo')).toBeNull()
      expect(post.mock.calls.filter(([url]) => url === UNDO)).toEqual([])
    })

    it('an undo the server no longer holds says so and is withdrawn; one that failed for another reason can be tried again', async () => {
      let answer: () => Promise<unknown> = async () => { throw { response: { status: 503, data: { detail: 'Undo is not available right now. Try again in a moment.' } } } }
      undoServer({ updated: 12, undo_token: 'token-from-the-server', undo_expires_in_seconds: 3600 }, () => answer())
      const notice = await tag()

      fireEvent.click(within(notice).getByRole('button', { name: 'Undo' }))
      await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith('Undo is not available right now. Try again in a moment.'))
      await waitFor(() => expect(within(screen.getByTestId('classify-undo')).getByRole('button', { name: 'Undo' })).toBeEnabled())

      answer = async () => { throw { response: { status: 404, data: { detail: 'This classification can no longer be undone.' } } } }
      fireEvent.click(within(screen.getByTestId('classify-undo')).getByRole('button', { name: 'Undo' }))
      await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith('This classification can no longer be undone.'))
      await waitFor(() => expect(screen.queryByTestId('classify-undo')).toBeNull())
      expect(toast.success).toHaveBeenCalledTimes(1) // the tagging; no undo was reported as done
    })

    it('is withdrawn when the time the server keeps it for has passed', async () => {
      undoServer({ updated: 12, undo_token: 'token-from-the-server', undo_expires_in_seconds: 1 }, async () => { throw new Error('never asked') })
      const notice = await tag()
      expect(notice).toHaveTextContent('You can undo this for the next 1 minute, while you stay on this page.')
      await waitFor(() => expect(screen.queryByTestId('classify-undo')).toBeNull(), { timeout: 3000 })
      expect(post.mock.calls.filter(([url]) => url === UNDO)).toEqual([])
    })

    it('is offered only in the project it was made in', async () => {
      undoServer({ updated: 12, undo_token: 'token-from-the-server', undo_expires_in_seconds: 3600 }, async () => ({ data: { reverted: 12, left_unchanged: 0 } }))
      await tag()
      const askedFor = (projectId: string) => get.mock.calls.some(([url, options]) =>
        url.endsWith('/analytics/top-failing') && (options as { params?: { project_id?: string } } | undefined)?.params?.project_id === projectId)
      expect(askedFor('p2')).toBe(false)

      useProjectStore.setState({ activeProjectId: 'p2', activeProject: { id: 'p2', name: 'Bank' } } as never)
      // The other project's page has loaded (not merely the spinner between the two).
      await waitFor(() => expect(askedFor('p2')).toBe(true))
      await row('pay by card')
      expect(screen.queryByTestId('classify-undo')).toBeNull()

      // Back in the project it was made in, it is still on offer.
      useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } } as never)
      expect(await screen.findByTestId('classify-undo')).toHaveTextContent('Tagged 12 failures as Product Bug.')
    })
  })

  it('shows the new categories once the failures are tagged', async () => {
    classifyServer(9, async () => { server.categories = [{ category: 'FLAKY', count: 10 }]; return { data: { updated: 9, category: 'FLAKY' } } })
    await show('?tab=categories')
    fireEvent.click(await screen.findByRole('button', { name: /Classify them so owners can be auto-routed/ }))
    click(/^Flaky/)
    await confirmClassify(/^Tag as Flaky$/)
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByRole('button', { name: /Classify them so owners can be auto-routed/ })).not.toBeInTheDocument(), { timeout: 1000 })
  })
})

/** Issue 981: the menu item asks, naming the test; "Send email" sends. */
const sendNotify = () => fireEvent.click(within(screen.getByTestId('notify-owner-confirm')).getByRole('button', { name: 'Send email' }))

describe('Notify suite owner', () => {
  it('one click sends nothing: it asks, naming the test the email is about', async () => {
    server.top = [top('pay by card', 4), top('login', 2)]
    await show()
    await row('pay by card')
    menu('Notify suite owner')
    const strip = screen.getByTestId('notify-owner-confirm')
    expect(strip).toHaveTextContent('Email the suite owner about pay by card? It failed 4 times in the last 7 days, more than any other test.')
    expect(post).not.toHaveBeenCalled()
    expect(toast.loading).not.toHaveBeenCalled()
    fireEvent.click(within(strip).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByTestId('notify-owner-confirm')).toBeNull()
    expect(post).not.toHaveBeenCalled()
  })

  it.each<[string, object, string]>([
    ['the owner by name', { queued: true, sent_to: 'ana@example.com', owner_name: 'Ana', is_fallback_owner: false }, 'Notified Ana'],
    ['the project manager when the suite has no owner', { queued: true, sent_to: 'pm@example.com', owner_name: null, is_fallback_owner: true }, 'Notified pm@example.com (project manager — no explicit suite owner)'],
  ])('writes to %s about the test that fails most', async (_who, answer, words) => {
    server.top = [top('pay by card', 4), top('login', 2)]
    post.mockResolvedValue({ data: answer })
    await show()
    await row('pay by card')
    menu('Notify suite owner')
    sendNotify()
    expect(toast.loading).toHaveBeenCalledWith('Notifying suite owner for "pay by card"…')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(words, expect.anything()))
    expect(post).toHaveBeenCalledExactlyOnceWith('/api/v1/analytics/notify-owner', { project_id: 'p1', test_name: 'pay by card', days: 7, fail_count: 4 }, undefined)
    expect(toast.dismiss).toHaveBeenCalledWith('sending')
  })

  it.each<[string | null, string]>([['Email is not set up', 'Email is not set up'], [null, 'Could not notify the owner.']])('not sent (%s) is not called sent', async (reason, words) => {
    post.mockResolvedValue({ data: { queued: false, reason } })
    await show()
    await row('pay by card')
    menu('Notify suite owner')
    sendNotify()
    await waitFor(() => expect(toast).toHaveBeenCalledWith(words, expect.anything()))
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('cannot be asked twice at once; refused, it says why and can be asked again', async () => {
    let refuse: (why: unknown) => void = () => {}
    post.mockReturnValue(new Promise((_resolve, reject) => { refuse = reject }))
    await show()
    await row('pay by card')
    menu('Notify suite owner')
    sendNotify()
    click('More actions')
    expect(screen.getByRole('menuitem', { name: 'Notify suite owner' })).toBeDisabled()
    refuse(refused('Too many messages'))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Too many messages'))
    expect(toast.dismiss).toHaveBeenCalledWith('sending')
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Notify suite owner' })).toBeEnabled())
  })

  it('across all projects asks for one project instead', async () => {
    everyProject()
    await show()
    await row('pay by card')
    menu('Notify suite owner')
    expect(toast.error).toHaveBeenCalledWith('Pick a specific project to notify the owner.')
    expect(post).not.toHaveBeenCalled()
  })
})

describe('Correct the classification', () => {
  const press = async () => fireEvent.click(await screen.findByRole('button', { name: /Correct the classification/ }))

  it('shows the new categories once the correction is recorded', async () => {
    get.mockImplementation(async (url) => (url.includes('/lookup') ? { data: { analysis_id: 'an-1', failure_category: 'UNKNOWN' } } : reply(url)))
    post.mockImplementation(async () => { server.categories = [{ category: 'FLAKY', count: 10 }]; return { data: {} } })
    await show('?tab=categories')
    await row('pay by card')
    expect(screen.getByRole('button', { name: /Classify them so owners can be auto-routed/ })).toBeInTheDocument()
    await press()
    fireEvent.click(await screen.findByRole('radio', { name: /^Flaky/ }))
    click('Record correction')
    await waitFor(() => expect(screen.queryByRole('button', { name: /Classify them so owners can be auto-routed/ })).not.toBeInTheDocument())
  })

  it('across all projects asks for one project instead', async () => {
    everyProject()
    await show('?tab=categories')
    await press()
    expect(toast.error).toHaveBeenCalledWith('Pick a specific project to correct a classification.')
  })

  it('of a test that has no identity yet says why it cannot', async () => {
    server.top = [{ ...top('pay by card', 4), test_fingerprint: null }]
    await show('?tab=categories')
    await row('pay by card')
    await press()
    expect(toast).toHaveBeenCalledWith('No per-test identity available yet — corrections need a failing test with a fingerprint.', expect.anything())
  })
})

it('a refused Mute gives the server’s words and keeps the typed reason', async () => {
  post.mockRejectedValue(refused('Already proposed'))
  await show()
  fireEvent.click(await screen.findByRole('button', { name: 'Mute test pay by card' }))
  const reason = screen.getByPlaceholderText(/Why should this test stop gating runs/)
  fireEvent.change(reason, { target: { value: 'flaky gateway' } })
  click('Propose quarantine')
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Already proposed'))
  expect(reason).toHaveValue('flaky gateway')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Propose quarantine' })).toBeEnabled())
})

it('Export with nothing to export says so and downloads nothing', async () => {
  server.top = []
  server.categories = []
  URL.createObjectURL = vi.fn()
  await show()
  menu('Export CSV')
  expect(toast).toHaveBeenCalledWith('No failure data to export in this window', expect.anything())
  expect(URL.createObjectURL).not.toHaveBeenCalled()
  Reflect.deleteProperty(URL, 'createObjectURL')
})

describe('the failing tests', () => {
  it('shows 25, then all of them, then 25 again', async () => {
    server.top = Array.from({ length: 27 }, (_unused, i) => top(`test ${i + 1}`, 40 - i))
    await show()
    await row('test 25')
    const shown = () => screen.getAllByRole('button', { name: /^Mute test/ })
    expect(shown()).toHaveLength(25)
    click('Show all 27')
    expect(shown()).toHaveLength(27)
    click('Show the first 25')
    expect(shown()).toHaveLength(25)
  })

  it('are read just the same from a server that answers with plain lists', async () => {
    get.mockImplementation(async (url) => {
      const { data } = (await reply(url)) as { data?: { items?: unknown } }
      return { data: data?.items ?? data }
    })
    await show()
    expect(await row('pay by card')).toBeInTheDocument()
  })

  it('are added up by suite, the worst first and the small ones together', async () => {
    server.top = [top('a', 1, 'Search'), top('b', 9, 'Cart'), top('c', 2, 'Login'), top('d', 5, 'Login'), top('e', 3, null), top('f', 1, 'Profile'), top('g', 1, 'Export')]
    await show()
    await row('a')
    click(/How this score is computed/)
    const list = screen.getByText('Suites with failures').closest('.rounded-sm') as HTMLElement
    expect(within(list).getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Cart1 test9', 'Login2 tests7', 'Unknown Suite1 test3', 'Search1 test1', '+2 more2 tests2',
    ])
  })
})

it.each<[string, string, string, string | RegExp]>([
  ['Create Jira issue for pay by card', '', 'Create Jira issue', 'Cancel'],
  ['Classification hints', '?tab=categories', 'Classification hints', /^Close/],
])('“%s” opens in the page and can be put away again, with nothing sent', async (button, address, name, away) => {
  await show(address)
  fireEvent.click(await screen.findByRole('button', { name: button }))
  const section = await screen.findByRole('region', { name })
  fireEvent.click(within(section).getByRole('button', { name: away }))
  expect(screen.queryByRole('region', { name })).not.toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

describe('a read that failed is not "none"', () => {
  it.each(['/analytics/top-failing', '/metrics/trends'])('%s: the page says why; the window can be changed, and Retry reads it', async (path) => {
    server = { ...server, top: [], trend: [] }
    unreadable(path)
    mount()
    const panel = await screen.findByTestId('failures-data-unavailable')
    expect(panel).toHaveTextContent('HTTP 504')
    expect(screen.queryByText(/every recent run passed/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: '30d' }))
    await waitFor(() => expect(get.mock.calls.some(([url, options]) => url.endsWith(path) && windowOf(options) === 30)).toBe(true))
    get.mockImplementation(reply)
    fireEvent.click(within(await screen.findByTestId('failures-data-unavailable')).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText(/every recent run passed/)).toBeInTheDocument()
  })

  it.each([
    ['/analytics/top-failing', () => row('pay by card')],
    ['/analytics/failure-categories', () => screen.findByText('Failure category distribution')],
  ])('%s failing later keeps what is on the screen', async (path, there) => {
    post.mockResolvedValue({ data: { updated: 9, category: 'FLAKY' } })
    await show('?tab=categories')
    await there()
    const before = get.mock.calls.length
    unreadable(path)
    menu('Classify uncategorised failures')
    click(/^Flaky/)
    await confirmClassify(/^Tag as Flaky$/)
    await waitFor(() => expect(get.mock.calls.slice(before).some(([url]) => url.endsWith(path))).toBe(true))
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    await there()
    expect(screen.queryByText('HTTP 504')).not.toBeInTheDocument()
  })

  it('the flaky count is unknown, not 0', async () => {
    unreadable('/analytics/flaky-tests')
    await show()
    await row('pay by card')
    const tile = () => within(screen.getByRole('region', { name: 'Failure metrics' })).getByText('Flaky tests').closest('.card') as HTMLElement
    expect(tile()).toHaveTextContent('Flaky tests—')
  })

  it('the categories say why, and Retry reads them', async () => {
    unreadable('/analytics/failure-categories')
    await show('?tab=categories')
    const panel = await screen.findByTestId('categories-unavailable')
    expect(screen.queryByText('Failure category distribution')).not.toBeInTheDocument()
    get.mockImplementation(reply)
    fireEvent.click(within(panel).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Failure category distribution')).toBeInTheDocument()
  })
})

describe('Compare to previous window', () => {
  const failures = () => screen.getByText('Compare to previous window', { selector: 'h3, h2, span' }).closest('section, [data-panel], .card, div.border') as HTMLElement

  it('says there is too little to compare when only one day ran', async () => {
    server.trend = [day('2026-08-04', 6)]
    await show()
    click(/Compare to previous window/)
    expect(await screen.findByText('Not enough trend data to compare against the prior window yet.')).toBeInTheDocument()
  })

  it('counts every failure of this window as this window’s', async () => {
    vi.useFakeTimers({ now: new Date('2026-08-04T17:00:00Z'), toFake: ['Date'] })
    try {
      server.trend = [day('2026-08-01', 1), day('2026-08-02', 2), day('2026-08-03', 4), day('2026-08-04', 8)]
      await show()
      click(/Compare to previous window/)
      await screen.findByText(/immediately before this window/)
      expect(failures()).toHaveTextContent(/Failures\D*15/)
      expect(failures()).toHaveTextContent('Prior window = the 7 days immediately before this window.')
      // Nothing ran before: no pass rate to compare with, not 0%.
      expect(failures()).toHaveTextContent(/Pass rate72\.7%vs prior —$/)
    } finally {
      vi.useRealTimers()
    }
  })

  it('compares one suite with the same days before', async () => {
    vi.useFakeTimers({ now: new Date('2026-08-04T17:00:00Z'), toFake: ['Date'] })
    try {
      server.trend = [day('2026-08-01', 1), day('2026-08-04', 2)]
      await show()
      fireEvent.change(await screen.findByLabelText('Test suite'), { target: { value: 'Checkout' } })
      fireEvent.click(await screen.findByRole('button', { name: /Compare to previous window/ }))
      await screen.findByText(/immediately before this window/)
      expect(failures()).toHaveTextContent('Filtered to suite Checkout. Aggregated from daily trends; prior window = the 7 days immediately before this window.')
    } finally {
      vi.useRealTimers()
    }
  })

  it('parts the two windows at the calendar day, however few days had runs', async () => {
    vi.useFakeTimers({ now: new Date('2026-08-04T17:00:00Z'), toFake: ['Date'] })
    try {
      server.trend = [day('2026-07-21', 9), day('2026-07-22', 2, 2), day('2026-07-28', 3, 3), day('2026-07-29', 1), day('2026-08-04', 2)]
      await show()
      click(/Compare to previous window/)
      expect(await screen.findByText('last 2d (of 7d) vs prior 2d')).toBeInTheDocument()
      expect(failures()).toHaveTextContent('Failures3↓ 2 vs prior 5')
      expect(failures()).toHaveTextContent('Pass rate87.0%↑ 37.0% vs prior 50.0%')
    } finally {
      vi.useRealTimers()
    }
  })

  it('that cannot be read says so and can be asked again, not "not enough data"', async () => {
    await show()
    await row('pay by card')
    get.mockImplementation(async (url, options) => {
      if (url.endsWith('/metrics/trends') && windowOf(options) === 14) throw { response: { status: 504, data: { detail: 'The read took too long.' } } }
      return reply(url)
    })
    click(/Compare to previous window/)
    expect(await screen.findByText('The read took too long.')).toBeInTheDocument()
    expect(screen.queryByText(/^Not enough trend data/)).not.toBeInTheDocument()
    get.mockImplementation(reply)
    click('Retry')
    expect(await screen.findByText(/immediately before this window/)).toBeInTheDocument()
  })
})

it('without a project it asks for one', () => {
  useProjectStore.setState({ activeProjectId: null, activeProject: null } as never)
  render(<SWRConfig value={{ provider: () => new Map() }}><MemoryRouter><FailureAnalysisPage /></MemoryRouter></SWRConfig>)
  expect(screen.getByText('No project selected')).toBeInTheDocument()
  expect(get).not.toHaveBeenCalledWith('/api/v1/analytics/top-failing', expect.anything())
})
