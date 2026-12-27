import { useAuthStore } from '@/store/authStore'

/**
 * The reader has the same role in every project as on the instance, for tests that are not about the difference:
 * `vi.mock('@/services/permissionsService', async () => (await import('@/test/projectRoleMocks')).sameRoleInEveryProject())`
 */
export const sameRoleInEveryProject = () => ({
  permissionsService: {
    getMine: async (projectId?: string | null) => ({
      project_id: projectId ?? null,
      project_role: useAuthStore.getState().user?.role ?? null,
    }),
  },
})
