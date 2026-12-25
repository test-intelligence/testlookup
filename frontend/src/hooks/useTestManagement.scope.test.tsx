/**
 * Test-management hooks: which project or record each read is for. A hook
 * asks nothing without its id or project, sends no project for All Projects,
 * and never answers one record or project with another's rows.
 */
import type { ReactNode } from 'react'
import { act, renderHook, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService, usersService } from '@/services/testManagementService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import {
  useAllowedTestCaseTransitions, useAuditLog, useDuplicateCandidates, usePlan, usePlanItems, useStrategies,
  useStrategy, useTestCase, useTestCaseComments, useTestCaseEvidenceGaps, useTestCaseHistory, useTestCaseReviews, useTestCases,
  useTestPlans, useUsers,
} from './useTestManagement'

vi.mock('@/services/testManagementService', () => ({
  testManagementService: {
    listCases: vi.fn(), getCase: vi.fn(), getCaseHistory: vi.fn(), getCaseReviews: vi.fn(), getCaseComments: vi.fn(),
    getAllowedTransitions: vi.fn(), getEvidenceGaps: vi.fn(), listPlans: vi.fn(), getPlan: vi.fn(), getPlanItems: vi.fn(),
    listStrategies: vi.fn(), getStrategy: vi.fn(), getDuplicateCandidates: vi.fn(), getAuditLog: vi.fn(),
  },
  usersService: { listUsers: vi.fn() },
}))
const service = vi.mocked(testManagementService)

const cache = new Map()
const wrapper = ({ children }: { children: ReactNode }) => (
  <SWRConfig value={{ provider: () => cache, dedupingInterval: 0, shouldRetryOnError: false }}>{children}</SWRConfig>
)
const chooseProject = (id: string | null) => act(() => useProjectStore.setState({ activeProjectId: id }))

beforeEach(() => {
  vi.resetAllMocks()
  cache.clear()
  chooseProject('project-1')
})
afterEach(() => chooseProject(ALL_PROJECTS_ID))

describe('a hook for one record', () => {
  it.each([
    ['useTestCase', useTestCase, 'getCase'],
    ['useTestCaseHistory', useTestCaseHistory, 'getCaseHistory'],
    ['useTestCaseReviews', useTestCaseReviews, 'getCaseReviews'],
    ['useTestCaseComments', useTestCaseComments, 'getCaseComments'],
    ['useAllowedTestCaseTransitions', useAllowedTestCaseTransitions, 'getAllowedTransitions'],
    ['usePlan', usePlan, 'getPlan'],
    ['usePlanItems', usePlanItems, 'getPlanItems'],
    ['useStrategy', useStrategy, 'getStrategy'],
    ['useDuplicateCandidates', useDuplicateCandidates, 'getDuplicateCandidates'],
  ] as const)('%s waits for an id, then reads that record and never shows another one', async (_name, hook, read) => {
    service[read].mockImplementation(((id: string) => (id === 'two' ? new Promise(() => undefined) : Promise.resolve(`record ${id}`))) as never)
    const { result, rerender } = renderHook(({ id }: { id?: string }) => (hook as (id?: string) => { data?: unknown })(id), { wrapper, initialProps: {} })
    await act(async () => undefined)
    expect(service[read]).not.toHaveBeenCalled()

    rerender({ id: 'one' })
    await waitFor(() => expect(result.current.data).toBe('record one'))
    rerender({ id: 'two' })
    await waitFor(() => expect(service[read]).toHaveBeenCalledTimes(2))
    expect(result.current.data).toBeUndefined()
    expect(service[read].mock.calls.map(([id]) => id)).toEqual(['one', 'two'])
  })
})

describe('a hook for the project in the top bar', () => {
  it.each([
    ['useTestCases', () => useTestCases({ page: 2 }), 'listCases', [{ page: 2 }]],
    ['useTestPlans', () => useTestPlans({ page: 3 }), 'listPlans', [{ page: 3 }]],
    ['useStrategies', () => useStrategies(), 'listStrategies', []],
    ['useTestCaseEvidenceGaps', () => useTestCaseEvidenceGaps('never_executed'), 'getEvidenceGaps', ['never_executed']],
    ['useAuditLog', () => useAuditLog({ action: 'created' }), 'getAuditLog', [{ action: 'created' }]],
  ] as const)('%s reads that project, all of them, or nothing', async (_name, hook, read, rest) => {
    service[read].mockImplementation(((project: string | null) =>
      (project === 'project-2' ? new Promise(() => undefined) : Promise.resolve(`rows of ${project}`))) as never)
    const { result } = renderHook(() => hook() as { data?: unknown }, { wrapper })
    await waitFor(() => expect(result.current.data).toBe('rows of project-1'))
    chooseProject('project-2')
    await waitFor(() => expect(service[read]).toHaveBeenCalledTimes(2))
    expect(result.current.data).toBeUndefined()
    chooseProject(ALL_PROJECTS_ID)
    await waitFor(() => expect(result.current.data).toBe('rows of null'))
    chooseProject(null)
    await act(async () => undefined)
    expect(result.current.data).toBeUndefined()
    // All Projects is "no project" on the wire, never the word the store keeps.
    expect(service[read].mock.calls).toEqual([['project-1', ...rest], ['project-2', ...rest], [null, ...rest]])
  })

  it('the duplicate queue is for one project and carries its filters', async () => {
    service.getDuplicateCandidates.mockResolvedValue([] as never)
    const { rerender } = renderHook(({ status }: { status: 'open' | 'dismissed' }) => useDuplicateCandidates('project-1', { status, page: 1 }), {
      wrapper, initialProps: { status: 'open' },
    })
    await waitFor(() => expect(service.getDuplicateCandidates).toHaveBeenCalledTimes(1))
    rerender({ status: 'dismissed' })
    await waitFor(() => expect(service.getDuplicateCandidates).toHaveBeenCalledTimes(2))
    expect(service.getDuplicateCandidates.mock.calls).toEqual([
      ['project-1', { status: 'open', page: 1 }], ['project-1', { status: 'dismissed', page: 1 }],
    ])
  })
})

describe('the people list', () => {
  it('is read once for every field that offers it', async () => {
    vi.mocked(usersService.listUsers).mockResolvedValue([{ id: 'u-1' }] as never)
    const { result } = renderHook(() => [useUsers(), useUsers()], { wrapper })
    await waitFor(() => expect(result.current[1].data).toEqual([{ id: 'u-1' }]))
    expect(result.current[0].data).toEqual([{ id: 'u-1' }])
    expect(usersService.listUsers).toHaveBeenCalledTimes(1)
  })
})
