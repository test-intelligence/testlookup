/**
 * The run-detail reads beside the run list: the enriched-test fallback, the
 * suite filter's wire shape, and the reads that must not fire.
 */
import type { ReactNode } from 'react'
import { renderHook, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/runsService', () => ({
  runsService: { list: vi.fn(), listTests: vi.fn(), getEnrichedTest: vi.fn(), getTest: vi.fn(), attribution: vi.fn() },
}))

import { runsService } from '@/services/runsService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useMostRecentRun, useRunAttribution, useRuns, useTestCase, useTestCases } from './useRuns'

const service = vi.mocked(runsService)
const cache = new Map()
const wrapper = ({ children }: { children: ReactNode }) => (
  <SWRConfig value={{ provider: () => cache, dedupingInterval: 0, shouldRetryOnError: false }}>{children}</SWRConfig>
)
const httpError = (status: number) => Object.assign(new Error(`HTTP ${status}`), { response: { status } })
const initialProject = useProjectStore.getState().activeProjectId

beforeEach(() => {
  vi.resetAllMocks()
  cache.clear()
  service.list.mockResolvedValue({ items: [], total: 0 } as never)
  useProjectStore.setState({ activeProjectId: 'project-1' })
  useReleaseStore.setState({ activeReleaseId: null, scopedProjectId: null })
})
afterEach(() => useProjectStore.setState({ activeProjectId: initialProject }))

describe('useTestCase', () => {
  it.each([404, 405])('a server without the enriched endpoint (%i) falls back to the plain test', async (status) => {
    service.getEnrichedTest.mockRejectedValue(httpError(status))
    service.getTest.mockResolvedValue({ id: 'plain' } as never)
    const { result } = renderHook(() => useTestCase('run-1', 'test-1'), { wrapper })
    await waitFor(() => expect(result.current.data).toEqual({ id: 'plain' }))
    expect(service.getTest).toHaveBeenCalledWith('run-1', 'test-1')
  })

  it.each([403, 500])('a real failure (%i) stays an error and is not papered over', async (status) => {
    service.getEnrichedTest.mockRejectedValue(httpError(status))
    const { result } = renderHook(() => useTestCase('run-1', 'test-1'), { wrapper })
    await waitFor(() => expect(result.current.error).toMatchObject({ response: { status } }))
    expect(service.getTest).not.toHaveBeenCalled()
    expect(result.current.data).toBeUndefined()
  })

  it('asks nothing until both ids are known', () => {
    renderHook(() => useTestCase('run-1', undefined), { wrapper })
    expect(service.getEnrichedTest).not.toHaveBeenCalled()
  })
})

describe('useRuns: the suite filter and its options', () => {
  const query = () => service.list.mock.calls.slice(-1)[0]?.[1]

  it.each([
    [['b', 'a'], { suite_name: ['a', 'b'] }],
    [['only'], { suite_name: 'only' }],
    [[], {}],
  ])('suites %j are sent as %j', async (suites, sent) => {
    renderHook(() => useRuns({ days: 7, suite_name: suites }), { wrapper })
    await waitFor(() => expect(service.list).toHaveBeenCalled())
    expect(query()).toEqual({ days: 7, ...sent })
  })

  it('the same suites in another order do not refetch', async () => {
    const { rerender } = renderHook(({ suites }) => useRuns({ suite_name: suites }), {
      wrapper, initialProps: { suites: ['a', 'b'] },
    })
    await waitFor(() => expect(service.list).toHaveBeenCalledTimes(1))
    rerender({ suites: ['b', 'a'] })
    rerender({ suites: ['a', 'c'] })
    await waitFor(() => expect(query()).toEqual({ suite_name: ['a', 'c'] }))
    expect(service.list).toHaveBeenCalledTimes(2)
  })

  it('disabled asks nothing; quiet suppresses the global toast', async () => {
    const { rerender } = renderHook(({ enabled }) => useRuns({}, { enabled, quiet: true }), {
      wrapper, initialProps: { enabled: false },
    })
    expect(service.list).not.toHaveBeenCalled()
    rerender({ enabled: true })
    await waitFor(() => expect(service.list).toHaveBeenCalledWith('project-1', {}, { suppressToast: true }))
  })
})

it('the runs of a named project are its own, whatever the top bar shows', async () => {
  service.list.mockImplementation(async (project) => ({ items: [{ id: `run-of-${project}` }] }) as never)
  const { result, rerender } = renderHook(({ projectId }) => useRuns(undefined, { projectId }), {
    wrapper, initialProps: { projectId: 'project-8' },
  })
  await waitFor(() => expect(result.current.data?.items[0].id).toBe('run-of-project-8'))
  rerender({ projectId: 'project-9' })
  await waitFor(() => expect(result.current.data?.items[0].id).toBe('run-of-project-9'))
})

describe('useMostRecentRun', () => {
  it('costs nothing until asked, then looks back a year for one run', async () => {
    const { rerender } = renderHook(({ on }) => useMostRecentRun(on), { wrapper, initialProps: { on: false } })
    expect(service.list).not.toHaveBeenCalled()
    rerender({ on: true })
    await waitFor(() => expect(service.list).toHaveBeenCalledWith('project-1', { page: 1, size: 1, days: 365 }))
  })

  it('All projects sends no project; no project at all sends nothing', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    const { unmount } = renderHook(() => useMostRecentRun(true), { wrapper })
    await waitFor(() => expect(service.list).toHaveBeenCalledTimes(1))
    expect(service.list.mock.calls[0][0]).toBeNull()
    unmount()
    useProjectStore.setState({ activeProjectId: null })
    renderHook(() => useMostRecentRun(true), { wrapper })
    expect(service.list).toHaveBeenCalledTimes(1)
  })
})

it('another filter on the same run is another read of its tests', async () => {
  service.listTests.mockImplementation(async (run, params) => ({ run, params }) as never)
  const { result, rerender } = renderHook(({ status }) => useTestCases('run-1', { status }), {
    wrapper, initialProps: { status: 'FAILED' },
  })
  await waitFor(() => expect(result.current.data).toEqual({ run: 'run-1', params: { status: 'FAILED' } }))
  rerender({ status: 'PASSED' })
  // The failed tests are never shown under the new filter, not even until the next poll.
  expect(result.current.data).toBeUndefined()
  await waitFor(() => expect(result.current.data).toEqual({ run: 'run-1', params: { status: 'PASSED' } }))
})

it('useRunAttribution reads the run it was given', async () => {
  service.attribution.mockImplementation(async (id) => ({ run: id }) as never)
  const { result, rerender } = renderHook(({ id }) => useRunAttribution(id), { wrapper, initialProps: { id: 'run-1' } })
  await waitFor(() => expect(result.current.data).toEqual({ run: 'run-1' }))
  rerender({ id: 'run-2' })
  await waitFor(() => expect(result.current.data).toEqual({ run: 'run-2' }))
})
