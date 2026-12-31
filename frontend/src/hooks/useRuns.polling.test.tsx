/** Issue 1015: the run page read a finished run and its tests again every 5 seconds. */
import type { ReactNode } from 'react'
import { act, renderHook } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/runsService', () => ({ runsService: { get: vi.fn(), listTests: vi.fn() } }))

import { runsService } from '@/services/runsService'
import { useRun, useTestCases } from './useRuns'

const service = vi.mocked(runsService)
const NOW = new Date('2026-12-31T12:00:00Z')
const ago = (seconds: number) => new Date(NOW.getTime() - seconds * 1000).toISOString()
const LONG_AGO = { id: 'r1', status: 'FAILED', created_at: ago(86_400), end_time: ago(86_000) }

beforeEach(() => {
  vi.useFakeTimers({ now: NOW })
  service.listTests.mockResolvedValue({ items: [], total: 0 } as never)
})
afterEach(() => { vi.useRealTimers(); vi.resetAllMocks() })

/** The reads of the run and of its tests in the 42 seconds the issue measured. */
async function readsIn42s(run: Record<string, unknown>) {
  service.get.mockResolvedValue(run as never)
  const cache = new Map()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <SWRConfig value={{ provider: () => cache, dedupingInterval: 0 }}>{children}</SWRConfig>
  )
  const { unmount } = renderHook(() => {
    const { data } = useRun('r1')
    useTestCases('r1', { page: 1 }, data)
  }, { wrapper })
  await act(async () => { await vi.advanceTimersByTimeAsync(42_000) })
  unmount()
  return [service.get.mock.calls.length, service.listTests.mock.calls.length]
}

describe('how often an open run page reads its run', () => {
  it('a run that finished long ago is not polled', async () => {
    // The second read is the one planned before the first answer said that the run is over.
    const [runs, tests] = await readsIn42s(LONG_AGO)
    expect(runs).toBeLessThanOrEqual(2)
    expect(tests).toBeLessThanOrEqual(2)
  })

  it.each([
    ['is in progress', { ...LONG_AGO, status: 'IN_PROGRESS', end_time: null }],
    ['ended a minute ago', { ...LONG_AGO, end_time: ago(60) }],
    ['was uploaded a minute ago', { ...LONG_AGO, created_at: ago(60) }],
  ])('a run that %s is read every 5 seconds', async (_when, run) => {
    const [runs, tests] = await readsIn42s(run)
    expect(runs).toBeGreaterThanOrEqual(8)
    expect(tests).toBeGreaterThanOrEqual(8)
  })
})
