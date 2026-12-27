import useSWR from 'swr'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { roleAtLeast } from '@/lib/roles'
import { runsService } from '@/services/runsService'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import { useAuthStore } from '@/store/authStore'
import type { RankRole } from '@/types/permissions'

export interface RoleInProject {
  /** Ask for the read: the server will answer it. */
  holds: boolean
  /** Not known yet: ask for nothing and say nothing. */
  waiting: boolean
  /** The account's own role would do; the one in this project is lower. */
  lowerHere: boolean
}

/** The account's own role would do, and it is not an administrator's: the role in the project decides. */
function useProjectRoleDecides(heldOnInstance: boolean): boolean {
  return useAuthStore((state) => heldOnInstance && Boolean(state.user) && !roleAtLeast(state.user?.role, 'ADMIN'))
}

/**
 * Whether the caller holds `minRole` in ONE project.
 *
 * A route's role minimum is needed on the instance AND in the project it names, for a read as for a write
 * (`backend/app/core/deps.py`), and the axios interceptor toasts a 403. `usePermissions()` knows the instance role
 * only, so a surface that reads something a project keeps for a role asks here before it asks the server.
 *
 * `heldOnInstance` is the caller's own `usePermissions()` answer; a page whose route is already kept for `minRole`
 * leaves it out. No single project (All Projects) and an administrator: that answer, with no request. A role that
 * could not be read is left to the server.
 *
 * Lazily loaded pages only: `lib/roles` and `useMyPermissions` stay out of the eager shell bundle.
 */
export function useRoleInProject(
  minRole: RankRole,
  projectId: string | null | undefined,
  heldOnInstance: boolean = true,
): RoleInProject {
  const decides = useProjectRoleDecides(heldOnInstance)
  const oneProject = projectId && projectId !== ALL_PROJECTS_ID ? projectId : null
  const ask = decides && Boolean(oneProject)
  const { permissions, error } = useMyPermissions(oneProject, { enabled: ask })

  if (!heldOnInstance) return { holds: false, waiting: false, lowerHere: false }
  if (!ask || (error && !permissions)) return { holds: true, waiting: false, lowerHere: false }
  if (!permissions) return { holds: false, waiting: true, lowerHere: false }
  const role = permissions.project_role
  const holds = role === undefined || roleAtLeast(role, minRole)
  return { holds, waiting: false, lowerHere: !holds }
}

/**
 * The same for the project a run belongs to, which need not be the one picked in the top bar (All Projects, a link
 * from elsewhere). A test's own answer names its run, not its project. The run is read once, from `useRun`'s cache
 * entry when a page already holds it.
 */
export function useRoleInRunProject(minRole: RankRole, runId: string, heldOnInstance: boolean = true): RoleInProject {
  const decides = useProjectRoleDecides(heldOnInstance)
  const { data: run, error } = useSWR(decides ? ['run', runId] : null, () => runsService.get(runId), {
    revalidateIfStale: false,
    revalidateOnFocus: false,
  })
  const role = useRoleInProject(minRole, run?.project_id, heldOnInstance)
  return decides && !run && !error ? { holds: false, waiting: true, lowerHere: false } : role
}
