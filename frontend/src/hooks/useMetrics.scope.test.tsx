/** Metrics hooks: every defect is loaded page by page, and scope reaches both the request and the cache key. */
import type { ReactNode } from 'react'
import { renderHook, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/analyticsService', () => ({
  analyticsService: { getFlakyTests: vi.fn(), getFailureCategories: vi.fn(), getTopFailing: vi.fn(), getCoverage: vi.fn(),
    getDefects: vi.fn(), getSuiteDetail: vi.fn(), getKindEvidence: vi.fn() },
}))

import { analyticsService } from '@/services/analyticsService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import type { DefectScopeQuery } from '@/types/analytics'
import {
  DEFECTS_CAP, useCoverage, useDefects, useFailureCategories, useFlakyTests, useKindEvidence, useSuiteDetail, useTopFailing,
} from './useMetrics'

const service = vi.mocked(analyticsService)
const cache = new Map()
const wrapper = ({ children }: { children: ReactNode }) => (
  <SWRConfig value={{ provider: () => cache, dedupingInterval: 0, shouldRetryOnError: false }}>{children}</SWRConfig>
)
const initialProject = useProjectStore.getState().activeProjectId

/** `total` defects behind a server that pages them by 100. */
function serveDefects(total: number, failingPage?: number) {
  service.getDefects.mockImplementation(async (_project, params) => {
    const page = Number(params?.page)
    if (page === failingPage) throw new Error('503')
    const start = (page - 1) * 100
    const items = Array.from({ length: Math.max(0, Math.min(100, total - start)) }, (_, i) => ({ id: `d${start + i}` }))
    return { items, total, page, size: 100, pages: Math.ceil(total / 100) } as never
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  cache.clear()
  useProjectStore.setState({ activeProjectId: 'project-1' })
  useReleaseStore.setState({ activeReleaseId: null, scopedProjectId: null })
})
afterEach(() => {
  useProjectStore.setState({ activeProjectId: initialProject })
  useReleaseStore.setState({ activeReleaseId: null, scopedProjectId: null })
})

describe('useDefects', () => {
  it('returns every defect across the pages, in order, with the server total', async () => {
    serveDefects(250)
    const { result } = renderHook(() => useDefects('OPEN'), { wrapper })
    await waitFor(() => expect(result.current.data).toBeDefined())
    expect(result.current.data?.items.map((d) => d.id)).toEqual(Array.from({ length: 250 }, (_, i) => `d${i}`))
    expect(result.current.data).toMatchObject({ total: 250, page: 1, pages: 1, size: 250 })
    expect(service.getDefects).toHaveBeenCalledTimes(3)
    expect(service.getDefects.mock.calls[0]).toEqual(['project-1', { size: 100, resolution_status: 'OPEN', page: 1 }])
  })

  it('stops at the cap and keeps the real total, so the page can say it was cut', async () => {
    serveDefects(DEFECTS_CAP + 1)
    const { result } = renderHook(() => useDefects(), { wrapper })
    await waitFor(() => expect(result.current.data).toBeDefined())
    expect(result.current.data?.items).toHaveLength(DEFECTS_CAP)
    expect(result.current.data?.total).toBe(DEFECTS_CAP + 1)
  })

  it('a page that fails is an error, never a partial list', async () => {
    serveDefects(150, 2)
    const { result } = renderHook(() => useDefects(), { wrapper })
    await waitFor(() => expect(result.current.error).toBeDefined())
    expect(result.current.data).toBeUndefined()
  })

  it('sends release, match and suite when scoped; a match with no release is dropped', async () => {
    serveDefects(1)
    const { rerender } = renderHook(({ scope }) => useDefects(undefined, scope), {
      wrapper,
      initialProps: { scope: { releaseIds: ['r2', 'r1'], releaseMatch: 'affects', suiteName: 'Login' } as DefectScopeQuery },
    })
    await waitFor(() => expect(service.getDefects).toHaveBeenCalledTimes(1))
    expect(service.getDefects.mock.calls[0][1]).toEqual({
      size: 100, page: 1, resolution_status: undefined, release_id: ['r1', 'r2'], release_match: 'affects', suite_name: 'Login',
    })
    rerender({ scope: { releaseIds: [], releaseMatch: 'affects' } as DefectScopeQuery })
    await waitFor(() => expect(service.getDefects).toHaveBeenCalledTimes(2))
    expect(service.getDefects.mock.calls[1][1]).toEqual({ size: 100, page: 1, resolution_status: undefined })
  })
})

it('the four analytics reads never share an answer, and all carry the release', async () => {
  useReleaseStore.setState({ activeReleaseId: 'rel-1', scopedProjectId: 'project-1' })
  service.getFlakyTests.mockResolvedValue('flaky' as never)
  service.getFailureCategories.mockResolvedValue('categories' as never)
  service.getTopFailing.mockResolvedValue('failing' as never)
  service.getCoverage.mockResolvedValue('coverage' as never)
  const { result } = renderHook(
    () => [useFlakyTests(7, 'Login'), useFailureCategories(7, 'Login'), useTopFailing(7, 'Login'), useCoverage(7, 'Login')].map((read) => read.data),
    { wrapper },
  )
  await waitFor(() => expect(result.current).toEqual(['flaky', 'categories', 'failing', 'coverage']))
  for (const read of [service.getFlakyTests, service.getFailureCategories, service.getTopFailing, service.getCoverage]) {
    expect(read).toHaveBeenCalledWith('project-1', 7, 'Login', 'rel-1')
  }
})

describe('useSuiteDetail', () => {
  beforeEach(() => {
    service.getSuiteDetail.mockResolvedValue({} as never)
    useReleaseStore.setState({ activeReleaseId: 'rel-1', scopedProjectId: 'project-1' })
  })

  it('follows the release picker unless the caller opts out', async () => {
    const { rerender } = renderHook(({ options }) => useSuiteDetail('Login', 7, options), {
      wrapper, initialProps: { options: undefined as { releaseScoped?: boolean } | undefined },
    })
    await waitFor(() => expect(service.getSuiteDetail).toHaveBeenLastCalledWith('project-1', 'Login', 7, 'rel-1'))
    rerender({ options: { releaseScoped: false } })
    await waitFor(() => expect(service.getSuiteDetail).toHaveBeenLastCalledWith('project-1', 'Login', 7, null))
  })

  it('needs a suite', () => {
    renderHook(() => useSuiteDetail(null), { wrapper })
    expect(service.getSuiteDetail).not.toHaveBeenCalled()
  })
})

describe('useKindEvidence', () => {
  beforeEach(() => { service.getKindEvidence.mockResolvedValue({} as never) })

  it('a fingerprint is looked up only inside one project; a test case in any', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    const { rerender } = renderHook((props: { testFingerprint?: string; testCaseId?: string }) => useKindEvidence(props, true), {
      wrapper, initialProps: { testFingerprint: 'fp' } as { testFingerprint?: string; testCaseId?: string },
    })
    expect(service.getKindEvidence).not.toHaveBeenCalled()
    rerender({ testCaseId: 'case-1' })
    await waitFor(() => expect(service.getKindEvidence).toHaveBeenCalledWith({
      projectId: null, testFingerprint: undefined, testCaseId: 'case-1',
    }))
  })

  it('waits for the popover to open', async () => {
    const { rerender } = renderHook(({ open }) => useKindEvidence({ testFingerprint: 'fp' }, open), {
      wrapper, initialProps: { open: false },
    })
    expect(service.getKindEvidence).not.toHaveBeenCalled()
    rerender({ open: true })
    await waitFor(() => expect(service.getKindEvidence).toHaveBeenCalledWith(
      expect.objectContaining({ projectId: 'project-1', testFingerprint: 'fp' })))
  })
})
