/**
 * The cross-tab refresh lock. A rotated refresh token may be spent once, so the
 * promises are: one caller per credential at a time, a waiter that gives up
 * rather than double-spends, and a claim kept when the outcome is unknown.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { withOriginRefreshLock, type RefreshLockBackend } from './refreshCoordinator'

const originalLocks = Object.getOwnPropertyDescriptor(navigator, 'locks')
const originalIdb = Object.getOwnPropertyDescriptor(globalThis, 'indexedDB')
const setLocks = (value: unknown) => Object.defineProperty(navigator, 'locks', { configurable: true, value })
const setIdb = (value: unknown) => Object.defineProperty(globalThis, 'indexedDB', { configurable: true, value })
const restore = (target: object, key: string, original?: PropertyDescriptor) => {
  if (original) Object.defineProperty(target, key, original)
  else Reflect.deleteProperty(target, key)
}

beforeEach(() => setLocks(undefined))
afterEach(() => {
  vi.useRealTimers()
  restore(navigator, 'locks', originalLocks)
  restore(globalThis, 'indexedDB', originalIdb)
})

function memoryBackend() {
  const owners = new Map<string, string>()
  const backend: RefreshLockBackend = {
    claim: async (credential, owner) => {
      if (owners.has(credential)) return 'held'
      owners.set(credential, owner)
      return 'claimed'
    },
    release: async (credential, owner) => {
      if (owners.get(credential) === owner) owners.delete(credential)
    },
  }
  return { owners, backend }
}

describe('withOriginRefreshLock with a storage lock', () => {
  it('no credential: blocked, and the refresh never runs', async () => {
    const refresh = vi.fn(async () => 'token')
    expect(await withOriginRefreshLock(null, refresh, 'blocked')).toBe('blocked')
    expect(refresh).not.toHaveBeenCalled()
  })

  it('claims, refreshes and frees the credential for the next caller', async () => {
    const { owners, backend } = memoryBackend()
    expect(await withOriginRefreshLock('cred', async () => 'a', 'blocked', { backend })).toBe('a')
    expect(owners.size).toBe(0)
    expect(await withOriginRefreshLock('cred', async () => 'b', 'blocked', { backend })).toBe('b')
  })

  it('a failed refresh keeps the claim: its outcome is unknown, so nobody may resubmit it', async () => {
    const { owners, backend } = memoryBackend()
    const boom = async (): Promise<string> => { throw new Error('connection reset') }
    await expect(withOriginRefreshLock('cred', boom, 'blocked', { backend })).rejects.toThrow('connection reset')
    expect(owners.has('cred')).toBe(true)

    const second = vi.fn(async () => 'token')
    expect(await withOriginRefreshLock('cred', second, 'blocked', { backend, timeoutMs: 0 })).toBe('blocked')
    expect(second).not.toHaveBeenCalled()
  })

  it('a release that fails does not lose the refreshed token', async () => {
    const { backend } = memoryBackend()
    backend.release = async () => { throw new Error('storage gone') }
    expect(await withOriginRefreshLock('cred', async () => 'token', 'blocked', { backend })).toBe('token')
  })

  it('a waiter runs once the holder lets go', async () => {
    const { owners, backend } = memoryBackend()
    owners.set('cred', 'other-tab')
    const wait = async () => { owners.delete('cred') }
    expect(await withOriginRefreshLock('cred', async () => 'token', 'blocked', { backend, wait })).toBe('token')
  })

  it('a waiter gives up at the deadline, and never waits past it', async () => {
    const { owners, backend } = memoryBackend()
    owners.set('cred', 'other-tab')
    let clock = 0
    const waits: number[] = []
    const refresh = vi.fn(async () => 'token')
    const result = await withOriginRefreshLock('cred', refresh, 'blocked', {
      backend, timeoutMs: 120, now: () => clock, wait: async (ms) => { waits.push(ms); clock += ms },
    })
    expect(result).toBe('blocked')
    expect(waits).toEqual([50, 50, 20])
    expect(refresh).not.toHaveBeenCalled()
  })

  it('unavailable storage blocks instead of refreshing without a lock', async () => {
    const refresh = vi.fn(async () => 'token')
    const backend: RefreshLockBackend = { claim: async () => 'unavailable', release: async () => {} }
    expect(await withOriginRefreshLock('cred', refresh, 'blocked', { backend })).toBe('blocked')
    expect(refresh).not.toHaveBeenCalled()
  })
})

describe('withOriginRefreshLock with the Web Locks API', () => {
  it('a refresh that fails inside the browser lock is not submitted again through storage', async () => {
    setLocks({ request: async (_name: string, callback: () => Promise<unknown>) => callback() })
    const { backend } = memoryBackend()
    const refresh = vi.fn(async (): Promise<string> => { throw new Error('ambiguous') })
    await expect(withOriginRefreshLock('cred', refresh, 'blocked', { backend })).rejects.toThrow('ambiguous')
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it('a browser lock that refuses before starting falls back to storage', async () => {
    setLocks({ request: async () => { throw new Error('SecurityError') } })
    const { backend } = memoryBackend()
    const refresh = vi.fn(async () => 'token')
    expect(await withOriginRefreshLock('cred', refresh, 'blocked', { backend })).toBe('token')
    expect(refresh).toHaveBeenCalledTimes(1)
  })
})

/** The slice of IndexedDB the lock uses: one keyed store, events after the current task. */
function fakeIndexedDb() {
  const rows = new Map<string, { key: string; owner: string }>()
  let created = false
  const later = (fn: () => void) => { queueMicrotask(fn) }
  const store = {
    get: (key: string) => {
      const request: { result?: unknown; onsuccess?: () => void } = {}
      later(() => { request.result = rows.get(key); request.onsuccess?.() })
      return request
    },
    put: (record: { key: string; owner: string }) => { rows.set(record.key, record) },
    delete: (key: string) => { rows.delete(key) },
  }
  const database = {
    objectStoreNames: { contains: () => created },
    createObjectStore: () => { created = true },
    close: vi.fn(),
    transaction: () => {
      if (!created) throw new Error('NotFoundError')
      const tx: { objectStore: () => typeof store; abort: () => void; oncomplete?: () => void } = {
        objectStore: () => store, abort: () => {},
      }
      later(() => later(() => tx.oncomplete?.()))
      return tx
    },
  }
  const factory = {
    open: () => {
      const request: { result: typeof database; onupgradeneeded?: () => void; onsuccess?: () => void } = { result: database }
      later(() => { request.onupgradeneeded?.(); request.onsuccess?.() })
      return request
    },
  }
  return { rows, database, factory }
}

describe('withOriginRefreshLock over IndexedDB (plain HTTP origins)', () => {
  it('holds one row while refreshing, never the raw credential, and removes it after', async () => {
    const idb = fakeIndexedDb()
    setIdb(idb.factory)
    let during: string[] = []
    const result = await withOriginRefreshLock('refresh-credential', async () => {
      during = [...idb.rows.keys()]
      return 'token'
    }, 'blocked')
    expect(result).toBe('token')
    expect(during).toHaveLength(1)
    expect(during[0]).toMatch(/^[0-9a-f]{16}$/)
    expect(JSON.stringify(during)).not.toContain('refresh-credential')
    expect(idb.rows.size).toBe(0)
    expect(idb.database.close).toHaveBeenCalledTimes(2)
  })

  it('two callers with one credential never overlap; another credential does not wait', async () => {
    const idb = fakeIndexedDb()
    setIdb(idb.factory)
    let finishFirst!: () => void
    const first = withOriginRefreshLock('cred-a', () => new Promise<string>((r) => { finishFirst = () => r('first') }), 'blocked')
    await vi.waitFor(() => expect(finishFirst).toBeDefined())
    const second = vi.fn(async () => 'second')
    expect(await withOriginRefreshLock('cred-a', second, 'blocked', { timeoutMs: 0 })).toBe('blocked')
    expect(second).not.toHaveBeenCalled()
    expect(await withOriginRefreshLock('cred-b', async () => 'other', 'blocked', { timeoutMs: 0 })).toBe('other')
    finishFirst()
    expect(await first).toBe('first')
  })

  it('a release leaves another owner’s row alone', async () => {
    const idb = fakeIndexedDb()
    setIdb(idb.factory)
    await withOriginRefreshLock('cred', async () => {
      const [key] = [...idb.rows.keys()]
      idb.rows.set(key, { key, owner: 'other-tab' })
      return 'token'
    }, 'blocked', { owner: 'me' })
    expect([...idb.rows.values()].map((r) => r.owner)).toEqual(['other-tab'])
  })

  it.each([
    ['is missing', () => undefined],
    ['throws on open', () => ({ open: () => { throw new Error('denied') } })],
    ['errors on open', () => ({
      open: () => {
        const request: { onerror?: () => void } = {}
        queueMicrotask(() => request.onerror?.())
        return request
      },
    })],
  ])('blocks when IndexedDB %s', async (_label, factory) => {
    setIdb(factory())
    const refresh = vi.fn(async () => 'token')
    expect(await withOriginRefreshLock('cred', refresh, 'blocked')).toBe('blocked')
    expect(refresh).not.toHaveBeenCalled()
  })

  it('blocks after a second when IndexedDB never answers', async () => {
    vi.useFakeTimers()
    setIdb({ open: () => ({}) })
    const refresh = vi.fn(async () => 'token')
    const pending = withOriginRefreshLock('cred', refresh, 'blocked')
    await vi.advanceTimersByTimeAsync(1_000)
    expect(await pending).toBe('blocked')
    expect(refresh).not.toHaveBeenCalled()
  })
})
