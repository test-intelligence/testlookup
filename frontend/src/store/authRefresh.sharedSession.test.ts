/**
 * Renewing the session. The refresh token is spent once per browser: a tab
 * takes what another tab already renewed, never sends a token that belongs to
 * another account, and after a "try later" answer waits, a little longer each
 * time, until it gives up and leaves it to the person.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/services/api'
import { AUTH_STORAGE_KEY, sessionHooks, useAuthStore } from './authStore'

vi.mock('../services/api', () => ({ api: { get: vi.fn(), post: vi.fn() } }))

const post = vi.mocked(api.post)
const initial = useAuthStore.getState()
const realLocks = Object.getOwnPropertyDescriptor(navigator, 'locks')
const NOW = new Date('2026-08-04T12:00:00Z').getTime()
const ANA = { id: 'ana', username: 'ana', role: 'QA_LEAD' }
const reload = vi.fn()

/** The session as this browser holds it for all its tabs. */
const kept = () => JSON.parse(localStorage.getItem(AUTH_STORAGE_KEY) ?? '{}') as { state: object }
/** What another tab of this browser has stored. */
const otherTab = (session: object) => {
  const stored = kept()
  localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify({ ...stored, state: { ...stored.state, ...session } }))
}
/** The browser-wide lock, given at once; `whileWaiting` is what happens in other tabs before it is given. */
const lock = (whileWaiting: () => void = () => {}) => Object.defineProperty(navigator, 'locks', {
  configurable: true, value: { request: async (_name: string, run: () => Promise<unknown>) => { whileWaiting(); return run() } },
})
const later = (headers: Record<string, string> = {}, status = 429) => ({ response: { status, headers } })
const renew = () => useAuthStore.getState().refreshAccessToken()
const state = () => useAuthStore.getState()

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ['Date'] })
  vi.resetAllMocks()
  localStorage.clear()
  sessionHooks.superseded = reload
  lock()
  useAuthStore.setState({
    token: 'old', refreshToken: 'spend-once', user: ANA as never, isAuthenticated: true,
    refreshRetryAt: null, refreshFailureCount: 0, refreshError: null, refreshRequiresReauth: false, refreshRetryExhausted: false,
  })
  post.mockResolvedValue({ data: { access_token: 'new', refresh_token: 'next' } })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  sessionHooks.superseded = undefined
  localStorage.clear()
  useAuthStore.setState(initial, true)
  if (realLocks) Object.defineProperty(navigator, 'locks', realLocks)
  else Reflect.deleteProperty(navigator, 'locks')
})

it('spends the refresh token once and keeps the new pair for every tab', async () => {
  expect(await renew()).toBe('new')
  expect(post).toHaveBeenCalledExactlyOnceWith('/api/v1/auth/refresh', { refresh_token: 'spend-once' })
  expect(state()).toMatchObject({ token: 'new', refreshToken: 'next' })
  expect(kept().state).toMatchObject({ token: 'new', refreshToken: 'next' })
})

describe('another tab', () => {
  it('has already renewed: its pair is taken and nothing is sent', async () => {
    otherTab({ token: 'theirs', refreshToken: 'their-next' })
    expect(await renew()).toBe('theirs')
    expect(state()).toMatchObject({ token: 'theirs', refreshToken: 'their-next' })
    expect(post).not.toHaveBeenCalled()
    expect(reload).not.toHaveBeenCalled()
  })

  it('is noticed also where tabs cannot take turns (plain http, no shared database); alone there, this tab does not risk the token', async () => {
    Reflect.deleteProperty(navigator, 'locks')
    expect(await renew()).toBeNull()
    expect(state()).toMatchObject({ isAuthenticated: true, refreshToken: 'spend-once' })
    otherTab({ token: 'theirs', refreshToken: 'their-next' })
    expect(await renew()).toBe('theirs')
    expect(post).not.toHaveBeenCalled()
  })

  const BEN = { user: { id: 'ben' }, token: 'ben-token', refreshToken: 'ben-refresh' }
  /** Ben signs in between this tab's first look at the stored session and its next one. */
  const benAfterReads = (reads: number) => {
    const read = Storage.prototype.getItem
    let seen = 0
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function (this: Storage, key: string) {
      if (key === AUTH_STORAGE_KEY && seen++ === reads) otherTabRaw(BEN, read.call(this, key) ?? '{}')
      return read.call(this, key)
    })
  }
  const otherTabRaw = (session: object, raw: string) => {
    const stored = JSON.parse(raw)
    localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify({ ...stored, state: { ...stored.state, ...session } }))
  }

  it.each<[string, () => void]>([
    ['before this one asks', () => otherTab(BEN)],
    ['while this one waits its turn', () => lock(() => otherTab(BEN))],
    ['just after this one looked at the stored session', () => { otherTab({ refreshToken: 'their-next' }); benAfterReads(1) }],
    ['just after this one got its turn', () => benAfterReads(2)],
  ])('signs in as someone else %s: this tab reloads and sends no token', async (_when, signIn) => {
    signIn()
    expect(await renew()).toBeNull()
    expect(reload).toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
  })
})

it.each<[string, () => void]>([
  ['', () => {}],
  [' any more once it is this tab’s turn', () => lock(() => refuseStorage())],
])('a browser that does not let the session be read%s: nothing is sent and nobody is signed out', async (when, meanwhile) => {
  if (when) meanwhile()
  else refuseStorage()
  expect(await renew()).toBeNull()
  expect(post).not.toHaveBeenCalled()
  expect(state()).toMatchObject({ isAuthenticated: true, token: 'old' })
})
function refuseStorage() {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
}

it('a session with no refresh token ends when its access runs out', async () => {
  useAuthStore.setState({ refreshToken: null })
  expect(await renew()).toBeNull()
  expect(state()).toMatchObject({ isAuthenticated: false, token: null, user: null })
  expect(post).not.toHaveBeenCalled()
})

describe('a server that says “later”', () => {
  it.each<[string, object, number]>([
    ['with no time given, one second', later(), 1],
    ['with a time, that long', later({ 'retry-after': '20' }), 20],
    ['with a time over a minute, a minute', later({ 'retry-after': '900' }), 60],
    ['with a time under a second, a second', later({ 'retry-after': '0.2' }), 1],
    ['with a date instead of seconds, one second', later({ 'retry-after': 'Tue, 04 Aug 2026 12:10:00 GMT' }), 1],
    ['with a 503 marked safe to repeat, that long', later({ 'retry-after': '7', 'x-refresh-retry-safe': '1' }, 503), 7],
  ])('%s', async (_what, refusal, seconds) => {
    post.mockRejectedValueOnce(refusal)
    expect(await renew()).toBeNull()
    expect(state()).toMatchObject({ isAuthenticated: true, refreshRetryExhausted: false, refreshError: 'Session refresh is temporarily unavailable. Retry after the cooldown.' })
    vi.setSystemTime(NOW + seconds * 1000 - 1)
    expect(await renew()).toBeNull()
    expect(post).toHaveBeenCalledTimes(1)
    vi.setSystemTime(NOW + seconds * 1000)
    expect(await renew()).toBe('new')
    expect(state()).toMatchObject({ refreshError: null, refreshFailureCount: 0 })
  })

  it('is asked again after 1, 2, 4, 8 and 16 seconds, then only when the person says so', async () => {
    post.mockRejectedValue(later())
    const waits: number[] = []
    for (let failure = 1; failure <= 5; failure += 1) {
      await renew()
      const next = state().refreshRetryAt ?? 0
      waits.push((next - Date.now()) / 1000)
      vi.setSystemTime(next)
    }
    expect(waits).toEqual([1, 2, 4, 8, 16])
    await renew()
    expect(state()).toMatchObject({ isAuthenticated: true, refreshRetryExhausted: true, refreshError: 'Session refresh is still unavailable. Try again when the service recovers.' })

    vi.setSystemTime(NOW + 3_600_000)
    await renew()
    expect(post).toHaveBeenCalledTimes(6)
    post.mockResolvedValue({ data: { access_token: 'new', refresh_token: 'next' } })
    expect(await state().retryRefresh()).toBe('new')
    expect(state()).toMatchObject({ refreshRetryExhausted: false, refreshError: null, refreshFailureCount: 0 })
  })

  it('and refuses again after Retry: the count starts over, so the waits are short again', async () => {
    useAuthStore.setState({ refreshFailureCount: 6, refreshRetryAt: Number.POSITIVE_INFINITY, refreshRetryExhausted: true, refreshError: 'still unavailable' })
    post.mockRejectedValue(later())
    await state().retryRefresh()
    expect(state()).toMatchObject({ refreshRetryExhausted: false, refreshFailureCount: 1, refreshRetryAt: NOW + 1000 })
  })
})
