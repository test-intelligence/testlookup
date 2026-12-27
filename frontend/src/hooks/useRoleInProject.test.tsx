import type { ReactNode } from 'react'
import { act, renderHook, waitFor } from '@testing-library/react'
import { SWRConfig, useSWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import { useAuthStore } from '@/store/authStore'
import { useRoleInProject, useRoleInRunProject } from './useRoleInProject'

const getMine = vi.fn()
vi.mock('@/services/permissionsService', () => ({
  permissionsService: { getMine: (projectId?: string | null) => getMine(projectId) },
}))

const getRun = vi.fn()
vi.mock('@/services/runsService', () => ({ runsService: { get: (runId: string) => getRun(runId) } }))

const HOLDS = { holds: true, waiting: false, lowerHere: false }
const LOWER = { holds: false, waiting: false, lowerHere: true }
const WAITING = { holds: false, waiting: true, lowerHere: false }
const ownCache = ({ children }: { children: ReactNode }) => (
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{children}</SWRConfig>
)
const signInAs = (role: string) => useAuthStore.setState({ user: { id: 'u1', role } as never })
const roleHere = (project_role: string | null) => getMine.mockResolvedValue({ project_id: 'p1', project_role })

describe('useRoleInProject', () => {
  beforeEach(() => {
    getMine.mockReset()
    signInAs('QA_LEAD')
  })

  it.each([
    ['QA_LEAD', 'QA_LEAD', HOLDS],
    ['ADMIN', 'QA_LEAD', HOLDS],
    ['QA_ENGINEER', 'QA_LEAD', LOWER],
    ['VIEWER', 'QA_LEAD', LOWER],
    ['RELEASE_MANAGER', 'QA_LEAD', LOWER], // a job role ranks as a viewer
    [null, 'QA_LEAD', LOWER], // not a member
    ['QA_ENGINEER', 'QA_ENGINEER', HOLDS],
    ['TESTER', 'QA_ENGINEER', LOWER],
  ] as const)('a %s of the project, for a %s read', async (here, minRole, expected) => {
    roleHere(here)
    const { result } = renderHook(() => useRoleInProject(minRole, 'p1', true), { wrapper: ownCache })
    expect(result.current).toEqual(WAITING)
    await waitFor(() => expect(result.current).toEqual(expected))
    expect(getMine).toHaveBeenCalledExactlyOnceWith('p1')
  })

  it('knows nothing of the next project until that one has answered', async () => {
    getMine.mockImplementation(async (id: string) => ({ project_id: id, project_role: id === 'p1' ? 'QA_LEAD' : 'VIEWER' }))
    const { result, rerender } = renderHook(({ id }) => useRoleInProject('QA_LEAD', id, true), {
      initialProps: { id: 'p1' },
      wrapper: ownCache,
    })
    await waitFor(() => expect(result.current).toEqual(HOLDS))
    rerender({ id: 'p2' })
    expect(result.current).toEqual(WAITING)
    await waitFor(() => expect(result.current).toEqual(LOWER))
  })

  it.each([[ALL_PROJECTS_ID], [null], [undefined]])('asks nothing without one project (%s): the account role decides', (id) => {
    const { result } = renderHook(() => useRoleInProject('QA_LEAD', id, true), { wrapper: ownCache })
    expect(result.current).toEqual(HOLDS)
    expect(getMine).not.toHaveBeenCalled()
  })

  it('asks nothing for an administrator, who has every project', () => {
    signInAs('ADMIN')
    const { result } = renderHook(() => useRoleInProject('QA_LEAD', 'p1', true), { wrapper: ownCache })
    expect(result.current).toEqual(HOLDS)
    expect(getMine).not.toHaveBeenCalled()
  })

  it('asks nothing where the account role is already too low', () => {
    signInAs('VIEWER')
    const { result } = renderHook(() => useRoleInProject('QA_LEAD', 'p1', false), { wrapper: ownCache })
    expect(result.current).toEqual({ holds: false, waiting: false, lowerHere: false })
    expect(getMine).not.toHaveBeenCalled()
  })

  it('leaves it to the server when the role cannot be read', async () => {
    getMine.mockRejectedValue(new Error('Network Error'))
    const { result } = renderHook(() => useRoleInProject('QA_LEAD', 'p1', true), { wrapper: ownCache })
    await waitFor(() => expect(result.current).toEqual(HOLDS))
  })

  it('keeps the known role when a later refresh of it fails', async () => {
    roleHere('VIEWER')
    const { result } = renderHook(
      () => ({ role: useRoleInProject('QA_LEAD', 'p1', true), refresh: useSWRConfig().mutate }),
      { wrapper: ownCache },
    )
    await waitFor(() => expect(result.current.role).toEqual(LOWER))
    getMine.mockRejectedValue(new Error('Network Error'))
    await act(async () => { await result.current.refresh(() => true).catch(() => undefined) })
    expect(getMine).toHaveBeenCalledTimes(2)
    expect(result.current.role).toEqual(LOWER)
  })
})

describe('useRoleInRunProject', () => {
  beforeEach(() => {
    getMine.mockReset()
    getRun.mockReset().mockResolvedValue({ id: 'run-1', project_id: 'p1' })
    signInAs('QA_LEAD')
  })
  const inRun = (held = true) => renderHook(() => useRoleInRunProject('QA_ENGINEER', 'run-1', held), { wrapper: ownCache })

  it.each([['QA_ENGINEER', HOLDS], ['VIEWER', LOWER]] as const)("a %s of the run's project", async (here, expected) => {
    roleHere(here)
    const seen: unknown[] = []
    const { result } = renderHook(() => {
      const role = useRoleInRunProject('QA_ENGINEER', 'run-1', true)
      seen.push(role)
      return role
    }, { wrapper: ownCache })
    await waitFor(() => expect(result.current).toEqual(expected))
    expect(getRun).toHaveBeenCalledExactlyOnceWith('run-1')
    expect(getMine).toHaveBeenCalledExactlyOnceWith('p1')
    // Neither while the run is read nor while the role is: nothing is asked or said too early.
    expect(new Set(seen.map((role) => JSON.stringify(role)))).toEqual(new Set([WAITING, expected].map((r) => JSON.stringify(r))))
  })

  it.each([
    ['an administrator', 'ADMIN', true, HOLDS],
    ['an account whose own role is too low', 'VIEWER', false, { holds: false, waiting: false, lowerHere: false }],
  ] as const)('reads neither for %s', (_, role, held, expected) => {
    signInAs(role)
    expect(inRun(held).result.current).toEqual(expected)
    expect(getRun).not.toHaveBeenCalled()
    expect(getMine).not.toHaveBeenCalled()
  })

  it('leaves it to the server when the run cannot be read', async () => {
    getRun.mockRejectedValue(new Error('Network Error'))
    const { result } = inRun()
    expect(result.current).toEqual(WAITING)
    await waitFor(() => expect(result.current).toEqual(HOLDS))
  })
})
