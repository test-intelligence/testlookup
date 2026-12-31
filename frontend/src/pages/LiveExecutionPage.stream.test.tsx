/**
 * Live, kept up to date: the socket's life (sign-in frame, heartbeat, loss,
 * reconnect, token renewal, leaving) and the polling beside it, read off the
 * page. The real hook runs over a fake socket and a mocked service.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { APP_SWR_CONFIG } from '@/config/swrConfig'
import liveStreamService from '@/services/liveStreamService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { LiveSessionState } from '@/types/live-stream'
import LiveExecutionPage from './LiveExecutionPage'

vi.mock('@/services/liveStreamService', () => ({ default: { getActiveSessions: vi.fn() } }))
vi.mock('@/hooks/useSuiteOptions', () => ({ useSuiteOptions: () => ({ options: [], isLoading: false }) }))
vi.mock('@/hooks/useEffectivePassRateBands', async () => {
  const { readinessBands } = await import('@/utils/passRateBands')
  return { useEffectivePassRateBands: () => readinessBands(null) }
})

class FakeSocket {
  static readonly OPEN = 1
  static all: FakeSocket[] = []
  readyState = 0
  sent: Record<string, unknown>[] = []
  onopen?: () => void
  onmessage?: (event: { data: string }) => void
  onerror?: () => void
  onclose?: () => void
  constructor(readonly url: string) { FakeSocket.all.push(this) }
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.readyState = 3 }
}
const socket = () => FakeSocket.all[FakeSocket.all.length - 1]
const open = () => act(() => { socket().readyState = FakeSocket.OPEN; socket().onopen?.() })
const lose = () => act(() => { socket().readyState = 3; socket().onerror?.(); socket().onclose?.() })
const deliver = (frame: object | string) =>
  act(() => { socket().onmessage?.({ data: typeof frame === 'string' ? frame : JSON.stringify(frame) }) })
const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

const reads = vi.mocked(liveStreamService.getActiveSessions)
/** The sessions the server lists, by project. */
let stored: Record<string, LiveSessionState[]>
const session = (build_number: string, over: Partial<LiveSessionState> = {}): LiveSessionState => ({
  run_id: `id-${build_number}`, test_run_id: `run-${build_number}`, project_id: 'p1', build_number, status: 'completed', total: 4, passed: 4, failed: 0, skipped: 0, broken: 0,
  pass_rate: 100, started_at: new Date(Date.now() - 60_000).toISOString(), completed_at: new Date(Date.now() - 10_000).toISOString(), ...over,
})
const started = (build: string, sequence_id: string) => ({ type: 'live_run_started', run_id: `id-${build}`, build_number: build, sequence_id })
const project = (id: string, name: string) => act(() => useProjectStore.setState({ activeProjectId: id, activeProject: { id, name } as never }))
const initialProject = useProjectStore.getState()
const initialAuth = useAuthStore.getState()
const initialWindow = useTimeWindowStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers({ shouldAdvanceTime: true, now: new Date('2026-12-24T12:00:00Z') })
  FakeSocket.all = []
  vi.stubGlobal('WebSocket', FakeSocket)
  stored = { p1: [session('main-9')], p2: [] }
  reads.mockImplementation(async (id) => { const sessions = stored[id ?? 'p1']; return { sessions, count: sessions.length } })
  useAuthStore.setState({ token: 'zz-first' })
  useTimeWindowStore.setState({ days: 7 })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } as never })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  useProjectStore.setState(initialProject)
  useAuthStore.setState(initialAuth)
  useTimeWindowStore.setState(initialWindow)
})

/** With the app's own SWR settings: a failed read is tried again 5 to 10 s later. */
const show = () => render(
  <SWRConfig value={{ ...APP_SWR_CONFIG, provider: () => new Map(), dedupingInterval: 0 }}>
    <MemoryRouter><LiveExecutionPage /></MemoryRouter>
  </SWRConfig>,
)
const loaded = () => screen.findByRole('heading', { level: 1, name: 'Live' })
const feed = () => screen.getByRole('complementary', { name: 'Pipeline events' })

describe('the connection', () => {
  it('signs in with the token, shows each state, and comes back after 5 s asking for what it missed', async () => {
    show()
    await loaded()
    expect(socket().url).toMatch(/\/ws\/live\/p1$/)
    expect(screen.getByText('Connecting…')).toBeInTheDocument()
    open()
    expect(screen.getByText('Connected')).toBeInTheDocument()
    expect(socket().sent).toEqual([{ type: 'auth', token: 'zz-first', last_event_id: null, protocol: 2 }])
    deliver(started('main-10', '1730460000100-0'))

    act(() => socket().onerror?.())
    expect(screen.getByText('Error')).toBeInTheDocument()
    lose()
    expect(screen.getByText('Reconnecting…')).toBeInTheDocument()
    // The session renewed its token while the connection was down.
    act(() => useAuthStore.setState({ token: 'zz-second' }))
    await pass(4900)
    expect(FakeSocket.all).toHaveLength(1)
    await pass(200)
    expect(FakeSocket.all).toHaveLength(2)
    open()
    expect(socket().sent).toEqual([{ type: 'auth', token: 'zz-second', last_event_id: '1730460000100-0', protocol: 2 }])
    expect(screen.getByText('Connected')).toBeInTheDocument()
  })

  it('answers the heartbeat; control and broken frames add no event, and the next good one does', async () => {
    stored.p1 = []
    show()
    await loaded()
    open()
    deliver({ type: 'ping' })
    expect(socket().sent.slice(-1)).toEqual([{ type: 'pong' }])
    for (const frame of [{ type: 'connected' }, { type: 'refreshed' }, { type: 'pong' }, '{not json']) deliver(frame)
    expect(feed()).toHaveTextContent('0 buffered')
    deliver(started('main-10', '1730460000100-0'))
    expect(feed()).toHaveTextContent('1 buffered')
  })

  it('a renewed token goes over the open connection, which stays', async () => {
    show()
    await loaded()
    open()
    act(() => useAuthStore.setState({ token: 'zz-second' }))
    expect(socket().sent.slice(-1)).toEqual([{ type: 'refresh', token: 'zz-second' }])
    expect(FakeSocket.all).toHaveLength(1)
  })

  it('leaving the page closes it and nothing reconnects', async () => {
    const page = show()
    await loaded()
    open()
    const left = socket()
    page.unmount()
    expect(left.readyState).toBe(3)
    left.onclose?.()
    await pass(6000)
    expect(FakeSocket.all).toHaveLength(1)
  })

  it('leaving while it waits to reconnect cancels that too', async () => {
    const page = show()
    await loaded()
    open()
    lose()
    page.unmount()
    await pass(6000)
    expect(FakeSocket.all).toHaveLength(1)
  })

  it.each([
    ['All projects', () => useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null }), undefined],
    ['no token', () => useAuthStore.setState({ token: null }), 'p1'],
  ])('%s opens none; the sessions are still read', async (_label, given, asked) => {
    given()
    show()
    expect(await screen.findByRole('link', { name: 'main-9' })).toBeInTheDocument()
    expect(FakeSocket.all).toEqual([])
    expect(reads).toHaveBeenCalledWith(asked, null, 7)
  })
})

describe('the polling beside it', () => {
  it('reads every 5 s without a connection and every 10 s with one', async () => {
    show()
    await loaded()
    reads.mockClear()
    await pass(5100)
    expect(reads).toHaveBeenCalledTimes(1)
    open()
    reads.mockClear()
    await pass(9000)
    expect(reads).not.toHaveBeenCalled()
    await pass(1500)
    expect(reads).toHaveBeenCalledTimes(1)
  })

  it('the first read fills the event feed, unless a live event came before it', async () => {
    let answer!: (value: never) => void
    reads.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve }))
    show()
    open()
    deliver(started('main-10', '1730460000100-0'))
    await act(async () => answer({ sessions: stored.p1, count: 1 } as never))
    expect(feed()).toHaveTextContent('main-10')
    expect(feed()).not.toHaveTextContent('main-9')
  })

  it('a failed first read ends the wait, and the next one that answers fills the table', async () => {
    reads.mockRejectedValueOnce(new Error('503'))
    show()
    await loaded()
    expect(screen.queryByRole('link', { name: 'main-9' })).toBeNull()
    await pass(10_100)
    expect(screen.getByRole('link', { name: 'main-9' })).toBeInTheDocument()
  })

  it('a failed read is not called "no sessions"', async () => {
    reads.mockRejectedValue(new Error('503'))
    show()
    await loaded()
    expect(screen.queryByText(/^No sessions in the last 7 days/)).toBeNull()
  })

  it('it says why instead of any count; Retry and another window read again', async () => {
    reads.mockRejectedValue({ response: { status: 504, data: { detail: 'The read took too long.' } } })
    show()
    const panel = await screen.findByTestId('live-unavailable')
    expect(panel).toHaveTextContent('The read took too long.')
    expect(screen.queryByText('No active runs')).toBeNull()
    expect(screen.queryByText(/session/)).toBeNull()

    reads.mockClear()
    fireEvent.click(within(panel).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(reads).toHaveBeenCalledWith('p1', null, 7))
    expect(screen.getByTestId('live-unavailable')).toBeInTheDocument()

    reads.mockImplementation(async () => ({ sessions: stored.p1, count: 1 }))
    fireEvent.click(screen.getByRole('radio', { name: '24h' }))
    expect(await screen.findByRole('link', { name: 'main-9' })).toBeInTheDocument()
    expect(reads).toHaveBeenLastCalledWith('p1', null, 1)
    expect(screen.queryByTestId('live-unavailable')).toBeNull()
  })

  it('a later read that fails leaves the sessions shown', async () => {
    show()
    await loaded()
    reads.mockClear()
    reads.mockRejectedValue(new Error('503'))
    await pass(5100)
    expect(reads).toHaveBeenCalled()
    expect(screen.getByRole('link', { name: 'main-9' })).toBeInTheDocument()
    expect(screen.queryByTestId('live-unavailable')).toBeNull()
  })
})

describe('what the page is about', () => {
  it('a run that has just started is active, not idle', async () => {
    show()
    await loaded()
    open()
    deliver(started('main-10', '1730460000100-0'))
    expect(screen.getByText('main-10', { selector: 'td *' }).closest('tr')).toBeInTheDocument()
    expect(screen.getByText('1 active run')).toBeInTheDocument()
  })

  it('a silent run is active again with its next result', async () => {
    const silent = new Date(Date.now() - 120_000).toISOString()
    stored.p1 = [session('main-9', { status: 'running', completed_at: undefined, started_at: silent, last_event_at: silent })]
    show()
    await loaded()
    open()
    expect(screen.getByText('idle')).toBeInTheDocument()
    deliver({ type: 'live_test_result', run_id: 'id-main-9', passed: 5, total: 5, sequence_id: '1730460000100-0' })
    expect(screen.queryByText('idle')).toBeNull()
    expect(screen.getByText('1 active run')).toBeInTheDocument()
  })

  it('after a switch to another project nothing of the first is left', async () => {
    show()
    await loaded()
    expect(feed()).toHaveTextContent('main-9')
    project('p2', 'Search')
    await waitFor(() => expect(reads).toHaveBeenCalledWith('p2', null, 7))
    await pass(1000)
    expect(screen.getByText(/^Real-time test execution stream — Search$/)).toBeInTheDocument()
    expect(screen.queryAllByText('main-9')).toEqual([])
  })

  it('what still arrives for the project left is ignored: its sessions, and the end of its connection', async () => {
    let answer!: (value: never) => void
    reads.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve }))
    show()
    open()
    const left = socket()
    project('p2', 'Search')
    await loaded()
    open()
    await act(async () => answer({ sessions: stored.p1, count: 1 } as never))
    act(() => left.onclose?.())
    expect(screen.queryAllByText('main-9')).toEqual([])
    expect(screen.getByText('Connected')).toBeInTheDocument()
    await pass(6000)
    expect(FakeSocket.all).toHaveLength(2)
  })

  it('a project opened again at once is read again, not left waiting', async () => {
    render(
      <SWRConfig value={{ ...APP_SWR_CONFIG, provider: () => new Map() }}>
        <MemoryRouter><LiveExecutionPage /></MemoryRouter>
      </SWRConfig>,
    )
    await loaded()
    project('p2', 'Search')
    await loaded()
    project('p1', 'Checkout')
    await pass(100)
    expect(screen.getByRole('link', { name: 'main-9' })).toBeInTheDocument()
    expect(feed()).toHaveTextContent('main-9')
  })
})
