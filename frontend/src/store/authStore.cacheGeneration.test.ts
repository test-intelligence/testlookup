/**
 * `cacheGeneration` keys the app's data cache (`main.tsx` remounts the app when it
 * changes). It moves when the signed-in account changes and stays put when one
 * account's token is replaced: turning on two-factor replaces the session while
 * the one-time recovery codes are on screen, and a remount there lost them.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../services/api', () => ({ api: { get: vi.fn(), post: vi.fn(async () => ({})) } }))

const { useAuthStore } = await import('./authStore')

const USER = {
  id: 'u1',
  email: 'lead@testlookup.dev',
  username: 'qa_lead',
  full_name: 'QA Lead',
  role: 'QA_LEAD',
  is_active: true,
  must_change_password: false,
  avatar_color: null,
}

const cache = () => useAuthStore.getState().cacheGeneration
const session = () => useAuthStore.getState().sessionGeneration

describe('authStore.cacheGeneration', () => {
  beforeEach(() => {
    localStorage.clear()
    useAuthStore.getState().logout()
  })

  it('moves on sign-in and on sign-out', () => {
    const signedOut = cache()
    useAuthStore.getState().setAuth('acc', 'ref', USER)
    const signedIn = cache()
    expect(signedIn).toBe(signedOut + 1)
    useAuthStore.getState().logout()
    expect(cache()).toBe(signedIn + 1)
  })

  it('stays put when the same account replaces its token or re-stores its profile', () => {
    useAuthStore.getState().setAuth('acc', 'ref', USER)
    const before = { cache: cache(), session: session() }

    useAuthStore.getState().setAuth('acc-after-mfa', 'ref-after-mfa', USER)
    useAuthStore.getState().setAuth('acc-after-mfa', 'ref-after-mfa', { ...USER, full_name: 'Renamed' })

    expect(cache()).toBe(before.cache)
    expect(useAuthStore.getState().token).toBe('acc-after-mfa')
    // The session guard still counts every replacement: an in-flight refresh for the old token is discarded.
    expect(session()).toBe(before.session + 2)
  })

  it('moves when a different account signs in over a stored one', () => {
    useAuthStore.getState().setAuth('acc', 'ref', USER)
    const before = cache()
    useAuthStore.getState().setAuth('acc-2', 'ref-2', { ...USER, id: 'u2', username: 'other' })
    expect(cache()).toBe(before + 1)
  })
})
