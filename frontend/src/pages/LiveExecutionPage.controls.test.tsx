/**
 * Live: what the controls do to the sessions table and the event feed, and the
 * "Connect a test runner" guide. The stream is given here; how it is kept up
 * is LiveExecutionPage.stream.test.tsx.
 */
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useLiveExecution, type LiveEvent } from '@/hooks/useLiveExecution'
import { useProjectStore } from '@/store/projectStore'
import type { LiveSessionState } from '@/types/live-stream'
import { copyTextToClipboard } from '@/utils/clipboard'
import LiveExecutionPage from './LiveExecutionPage'

vi.mock('@/hooks/useLiveExecution', async (original) => ({ ...(await original<object>()), useLiveExecution: vi.fn() }))
vi.mock('@/hooks/useEffectivePassRateBands', async () => {
  const { readinessBands } = await import('@/utils/passRateBands')
  return { useEffectivePassRateBands: () => readinessBands(null) }
})
vi.mock('@/hooks/useSuiteOptions', () => ({ useSuiteOptions: () => ({ options: ['Cart & Pay', 'Search'], isLoading: false }) }))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const NOW = new Date('2026-12-24T12:00:00Z').getTime()
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString()
const session = (build_number: string, over: Partial<LiveSessionState> = {}): LiveSessionState => ({
  run_id: `id-${build_number}`, project_id: 'p1', build_number, status: 'completed', total: 4, passed: 4, failed: 0, skipped: 0, broken: 0,
  pass_rate: 100, started_at: ago(7200), completed_at: ago(3600), last_event_at: ago(3600), ...over,
})
const initialProject = useProjectStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers({ now: NOW, toFake: ['Date', 'setTimeout', 'clearTimeout'] })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } as never })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  useProjectStore.setState(initialProject)
})

function show(sessions: LiveSessionState[], recentEvents: Partial<LiveEvent>[] = []) {
  vi.mocked(useLiveExecution).mockReturnValue({ sessions, recentEvents, wsStatus: 'open', isLoading: false } as never)
  render(<MemoryRouter><LiveExecutionPage /></MemoryRouter>)
}
/** The builds listed, in order. */
const builds = () => screen.getAllByRole('row').slice(1).map((row) => row.querySelector('td .font-mono')?.textContent ?? row.textContent)
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const feed = () => screen.getByRole('complementary', { name: 'Pipeline events' })

describe('the sessions table', () => {
  it('Build sorts numbers as numbers; Suite keeps the unnamed rows last both ways', () => {
    show([session('main-10', { suite_name: 'api' }), session('main-9'), session('main-11', { suite_name: 'web' })])
    click('Build')
    expect(builds()).toEqual(['main-11', 'main-10', 'main-9'])
    click('Build')
    expect(builds()).toEqual(['main-9', 'main-10', 'main-11'])
    click('Suite')
    expect(builds()).toEqual(['main-11', 'main-10', 'main-9'])
    click('Suite')
    expect(builds()).toEqual(['main-10', 'main-11', 'main-9'])
  })

  it('Running lists the runs still reporting, Has failures the ones that failed, each with its count', () => {
    show([
      session('reporting', { status: 'running', completed_at: undefined, started_at: ago(300), last_event_at: ago(5) }),
      session('silent', { status: 'running', completed_at: undefined, started_at: ago(600), last_event_at: ago(120), failed: 1 }),
      session('done'),
    ])
    expect(screen.getByText('silent').closest('tr')).toHaveTextContent('idle')
    click('Running1')
    expect(builds()).toEqual(['reporting'])
    click('Has failures1')
    expect(builds()).toEqual(['silent'])
    click('All3')
    expect(builds()).toHaveLength(3)
  })

  it('Search finds a run by its id, its build or the test it is on, in any letter case', () => {
    show([session('main-9', { run_id: 'ci-abc' }), session('main-10', { run_id: 'ci-xyz', current_test: 'Pays by card' })])
    const search = (value: string) => fireEvent.change(screen.getByPlaceholderText('Search runs…'), { target: { value } })
    search('CI-AB')
    expect(builds()).toEqual(['main-9'])
    search('MAIN-10')
    expect(builds()).toEqual(['main-10'])
    search('by CARD')
    expect(builds()).toEqual(['main-10'])
    search('nothing like it')
    expect(builds()).toEqual(['No sessions match the current filter.'])
    search('  ')
    expect(builds()).toHaveLength(2)
  })

  it('a suite narrows the sessions and the events, keeping an event that only names its run', () => {
    show([session('main-9', { suite_name: 'cart & pay' }), session('main-10', { suite_name: 'Search' })], [
      { type: 'live_run_started', run_id: 'id-main-9', build_number: 'main-9', timestamp: NOW },
      { type: 'live_run_started', run_id: 'id-main-10', build_number: 'main-10', timestamp: NOW },
      { type: 'live_warning', suite_name: 'Cart & Pay', message: 'High failure rate', timestamp: NOW },
    ])
    expect(feed()).toHaveTextContent('3 buffered')
    fireEvent.change(screen.getByLabelText('Test suite'), { target: { value: 'Cart & Pay' } })
    expect(builds()).toEqual(['main-9'])
    expect(within(feed()).getAllByText(/^(Run started|Warning)$/).map((label) => label.textContent)).toEqual(['Run started', 'Warning'])
    expect(feed()).not.toHaveTextContent('main-10')
    // The read is narrowed too, and the row's suite opens that suite.
    expect(vi.mocked(useLiveExecution).mock.lastCall?.[1]).toBe('Cart & Pay')
    expect(screen.getByRole('link', { name: 'cart & pay' })).toHaveAttribute('href', '/test-management?tab=Test+Suites&suite=cart%20%26%20pay')
  })

  it('one run sent twice is one row, the newer one; the raw rows can be shown', () => {
    show([
      session('main-9', { test_run_id: 'same', last_event_at: ago(60), passed: 4 }),
      session('main-9', { test_run_id: 'same', last_event_at: ago(120), passed: 2 }),
    ])
    expect(screen.getAllByRole('row').slice(1).map((row) => row.children[4].textContent)).toEqual(['4'])
    expect(screen.getByText('1 session · 1 duplicate run_id row collapsed')).toBeInTheDocument()
    click('Show 2 raw rows')
    expect(builds()).toHaveLength(2)
    click('Hide raw rows')
    expect(builds()).toHaveLength(1)
  })

  it('pages by 25, and a filter picked on page 2 starts at its first page', () => {
    show(Array.from({ length: 52 }, (_, i) => session(`b-${i + 1}`, { failed: i < 26 ? 1 : 0, started_at: ago(7200 + i) })))
    click('Next page')
    click('Next page')
    expect(builds()).toEqual(['b-51', 'b-52'])
    click('Has failures26')
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(builds()).toHaveLength(25)
    expect(builds()[0]).toBe('b-1')
  })

  it.each([[4, 'just now'], [59, '59s ago'], [60, '1m ago'], [3599, '59m ago'], [3600, '1h ago'], [86_399, '23h ago'], [86_400, '1d ago']])(
    'a last run that ended %i s ago reads "%s"', (seconds, words) => {
      show([session('main-9', { completed_at: ago(seconds) })])
      expect(screen.getByText(`Last completed ${words}`)).toBeInTheDocument()
    })
})

describe('Connect a test runner', () => {
  const step = (n: number) => screen.getByText(new RegExp(`^${n}\\. `)).parentElement as HTMLElement
  const copyButton = () => within(step(1)).getByTitle('Copy to clipboard')
  const ticked = () => copyButton().querySelector('.lucide-check') !== null

  it('each language has its own steps, with this project’s id; a runner choice is kept to its language', () => {
    show([])
    expect(step(2)).toHaveTextContent('2. Run pytest with the plugin')
    expect(step(2)).toHaveTextContent('--testlookup-project p1')
    click('Robot Framework')
    expect(step(2)).toHaveTextContent('2. Run robot with the listener')
    expect(step(2)).toHaveTextContent('robot --listener')

    click('JavaScript')
    expect(step(2)).toHaveTextContent('2. Use the Jest or Mocha reporter')
    expect(step(3)).toHaveTextContent('3. Or use the JavaScript API directly')
    expect(screen.queryByRole('button', { name: 'Robot Framework' })).toBeNull()
    click('Python')
    expect(screen.getByRole('button', { name: 'pytest' })).toHaveAttribute('aria-pressed', 'true')

    click('Java')
    expect(step(3)).toHaveTextContent('3. Or use the Java API directly')
    expect(screen.queryByRole('group', { name: 'Test runner' })).toBeNull()
    click('Go')
    expect(step(2)).toHaveTextContent('2. Use the testing helper')
  })

  it.each([
    ['Python (.zip)', 'python'], ['Java (.jar)', 'java'], ['JavaScript/TS (.zip)', 'js'], ['Go (.zip)', 'go'],
  ])('All client SDKs › %s downloads it from the server and closes the list', (label, path) => {
    const location = { origin: 'http://localhost:3000', href: '' }
    vi.stubGlobal('location', location)
    show([])
    click('All client SDKs')
    click(label)
    expect(location.href).toMatch(new RegExp(`^http.*/api/v1/sdk/${path}$`))
    expect(screen.queryByRole('button', { name: label })).toBeNull()
  })

  it('copies the step shown and ticks for two seconds', async () => {
    vi.mocked(copyTextToClipboard).mockResolvedValue(true)
    show([])
    await act(async () => { fireEvent.click(copyButton()) })
    expect(copyTextToClipboard).toHaveBeenCalledWith(expect.stringContaining('pip install ".[yaml]"'))
    expect(ticked()).toBe(true)
    act(() => { vi.advanceTimersByTime(2000) })
    expect(ticked()).toBe(false)
  })

  it('a copy the browser refused is not ticked', async () => {
    vi.mocked(copyTextToClipboard).mockResolvedValue(false)
    show([])
    await act(async () => { fireEvent.click(copyButton()) })
    expect(copyTextToClipboard).toHaveBeenCalledTimes(1)
    expect(ticked()).toBe(false)
    expect(toast.error).toHaveBeenCalledWith('Clipboard access denied — copy manually')
  })
})

/**
 * Issue 987: the empty table said "Start a test run with the client SDK." while
 * the guide that tells how sat collapsed at the bottom of the same page.
 */
describe('the empty table opens Connect a test runner', () => {
  const guide = () => document.getElementById('connect-a-test-runner') as HTMLElement
  const details = () => guide().querySelector('details') as HTMLDetailsElement

  function watchScroll() {
    const scrolled: string[] = []
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = function scrollIntoView(this: Element) { scrolled.push(this.id) }
    const frame = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((run) => { run(0); return 0 })
    return { scrolled, restore: () => { Element.prototype.scrollIntoView = original; frame.mockRestore() } }
  }

  it('with no session: a button that opens the guide and scrolls to it, and the key the reporter needs', () => {
    const scroll = watchScroll()
    try {
      show([])
      const empty = screen.getByTestId('live-empty')
      expect(empty).toHaveTextContent(/^No sessions in the last \d+ (days|hours)\. A run appears here while a test runner sends it\./)
      expect(empty).toHaveTextContent(
        "The runner's reporter needs a project key. An administrator creates one under Admin → Project → Streaming API keys.",
      )
      expect(screen.queryByText(/Start a test run with the client SDK/)).toBeNull()
      expect(details().open).toBe(false)

      fireEvent.click(within(empty).getByRole('button', { name: 'Connect a test runner' }))

      expect(details().open).toBe(true)
      expect(scroll.scrolled).toEqual(['connect-a-test-runner'])
      expect(within(guide()).getByTestId('live-guide-key')).toHaveTextContent('The reporter needs a project key, not a personal key.')
    } finally {
      scroll.restore()
    }
  })

  it('/live#connect-a-test-runner arrives with the guide open and in view (Getting started links there)', () => {
    const scroll = watchScroll()
    try {
      vi.mocked(useLiveExecution).mockReturnValue({ sessions: [], recentEvents: [], wsStatus: 'open', isLoading: false } as never)
      render(<MemoryRouter initialEntries={['/live#connect-a-test-runner']}><LiveExecutionPage /></MemoryRouter>)
      expect(details().open).toBe(true)
      expect(scroll.scrolled).toEqual(['connect-a-test-runner'])
    } finally {
      scroll.restore()
    }
  })

  it('with sessions the table has no empty line, and the guide stays closed until opened', () => {
    show([session('main-9')])
    expect(screen.queryByTestId('live-empty')).toBeNull()
    expect(details().open).toBe(false)
  })
})
