import type { ReactNode } from 'react'
import { renderHook, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useMyPermissions } from './useMyPermissions'

const getMine = vi.fn()
vi.mock('@/services/permissionsService', () => ({
  permissionsService: { getMine: (projectId?: string | null) => getMine(projectId) },
}))
vi.mock('@/store/authStore', () => ({
  useAuthStore: (select: (state: unknown) => unknown) => select({ user: { id: 'u1' } }),
}))

const ANSWER = { project_id: 'p1', project_role: 'VIEWER', read_permissions: [], write_permissions: [], conditional: {} }
const ownCache = ({ children }: { children: ReactNode }) => (
  <SWRConfig value={{ provider: () => new Map() }}>{children}</SWRConfig>
)

describe('useMyPermissions', () => {
  beforeEach(() => {
    getMine.mockReset().mockResolvedValue(ANSWER)
  })

  it('asks nothing while it is switched off, and asks once it is switched on', async () => {
    const { result, rerender } = renderHook(({ enabled }) => useMyPermissions('p1', { enabled }), {
      initialProps: { enabled: false },
      wrapper: ownCache,
    })
    expect(getMine).not.toHaveBeenCalled()
    expect(result.current.permissions).toBeUndefined()

    rerender({ enabled: true })
    await waitFor(() => expect(result.current.permissions).toEqual(ANSWER))
    expect(getMine).toHaveBeenCalledExactlyOnceWith('p1')
  })
})
