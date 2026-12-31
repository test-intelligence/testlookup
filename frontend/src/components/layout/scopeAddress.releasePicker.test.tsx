/**
 * The address sync beside the real release picker (issue 993).
 *
 * Two writers share one address: the picker keeps `?release=`, the scope hook
 * keeps `?project=` and `?window=`. Each builds its next address from the one
 * it rendered with, so in one commit the later write replaces the earlier one.
 * These cases pin that they still converge on an address that carries all
 * three, and that a link naming a project and a release of it keeps both.
 *
 * Mounted in the app's order: the picker (in the top bar) before the strip.
 */
import { useEffect } from 'react'
import { act, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { routeDimensions } from '@/config/routeScope'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { Project } from '@/types/projects'
import { ReleasePicker } from './ReleasePicker'
import { useScopeAddress } from './scopeAddress'

const A = 'aaaaaaaa-0000-4000-8000-000000000001'
const B = 'bbbbbbbb-0000-4000-8000-000000000002'
const RELEASE_OF_A = 'dddddddd-0000-4000-8000-00000000000a'
const RELEASE_OF_B = 'dddddddd-0000-4000-8000-00000000000b'
const PROJECTS = [
  { id: A, name: 'Storefront' },
  { id: B, name: 'Checkout' },
] as Project[]

const mocked = vi.hoisted(() => ({
  toast: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }),
}))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isAdmin: true }) }))
vi.mock('react-hot-toast', () => ({ default: mocked.toast }))
// Each project's own list, loaded: what `GET /releases` answers for the project selected now.
vi.mock('@/hooks/useReleases', async () => {
  const { useProjectStore: store } = await import('@/store/projectStore')
  return {
    useReleases: () => {
      const projectId = store((s) => s.activeProjectId)
      const items =
        projectId === A ? [{ id: RELEASE_OF_A, name: '2.4.0' }] : projectId === B ? [{ id: RELEASE_OF_B, name: '9.1.0' }] : []
      return { data: { items, total: items.length }, isLoading: false, isValidating: false }
    },
  }
})

let moves = 0

function Shell() {
  const location = useLocation()
  useScopeAddress(routeDimensions(location.pathname))
  useEffect(() => {
    moves += 1
  }, [location])
  return <output data-testid="address">{location.pathname + location.search}</output>
}

function open(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <ReleasePicker />
      <Shell />
    </MemoryRouter>,
  )
}

const params = () => new URLSearchParams((screen.getByTestId('address').textContent ?? '').split('?')[1] ?? '')

beforeEach(() => {
  moves = 0
  mocked.toast.mockClear()
  mocked.toast.error.mockClear()
  useProjectStore.setState({ projects: PROJECTS, activeProjectId: ALL_PROJECTS_ID, activeProject: null })
  useReleaseStore.setState({ activeReleaseId: null, scopedProjectId: null })
  useTimeWindowStore.setState({ days: 30 })
})

describe('project, release and window in one address', () => {
  it('a stored scope is written whole: both writers land', async () => {
    useProjectStore.setState({ activeProjectId: A, activeProject: PROJECTS[0] })
    useReleaseStore.setState({ activeReleaseId: RELEASE_OF_A, scopedProjectId: A })
    useTimeWindowStore.setState({ days: 7 })
    open('/overview')
    await waitFor(() => expect(Object.fromEntries(params())).toEqual({ project: A, window: '7', release: RELEASE_OF_A }))
    // It settles: no further address change once all three are there.
    const settled = moves
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(moves).toBe(settled)
    expect(settled).toBeLessThanOrEqual(5)
  })

  it('a link that names another project and a release of it opens in both, and nothing is reported as cleared', async () => {
    useProjectStore.setState({ activeProjectId: A, activeProject: PROJECTS[0] })
    open(`/overview?project=${B}&release=${RELEASE_OF_B}&window=90`)
    await waitFor(() => expect(useProjectStore.getState().activeProjectId).toBe(B))
    expect(useReleaseStore.getState()).toMatchObject({ activeReleaseId: RELEASE_OF_B, scopedProjectId: B })
    expect(useTimeWindowStore.getState().days).toBe(90)
    expect(Object.fromEntries(params())).toEqual({ project: B, release: RELEASE_OF_B, window: '90' })
    expect([...mocked.toast.mock.calls, ...mocked.toast.error.mock.calls].map((c) => c[0])).toEqual([])
  })

  it('choosing a release and then another project keeps the address true to both stores', async () => {
    useProjectStore.setState({ activeProjectId: A, activeProject: PROJECTS[0] })
    open('/overview')
    act(() => useReleaseStore.getState().setActiveRelease(RELEASE_OF_A, A))
    await waitFor(() => expect(Object.fromEntries(params())).toEqual({ project: A, release: RELEASE_OF_A }))
    act(() => useProjectStore.getState().setActiveProject(PROJECTS[1]))
    // The release belonged to Storefront: the picker clears it and says why.
    await waitFor(() => expect(Object.fromEntries(params())).toEqual({ project: B }))
    expect(useProjectStore.getState().activeProjectId).toBe(B)
    expect(useReleaseStore.getState().activeReleaseId).toBeNull()
  })
})
