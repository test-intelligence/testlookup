/** The project's members by name, for a control that chooses one. Nothing is asked without a project. */
import { useMemo } from 'react'
import { useProjectMembers } from './useUserManagement'

export interface ProjectPerson {
  id: string
  name: string
}

export function useProjectPeople(projectId: string | null): ProjectPerson[] {
  const { data: members } = useProjectMembers(projectId)
  return useMemo(
    () => (members ?? [])
      .map((member) => ({ id: member.user_id, name: member.full_name || member.username }))
      .sort((a, b) => a.name.localeCompare(b.name)),
    [members],
  )
}
