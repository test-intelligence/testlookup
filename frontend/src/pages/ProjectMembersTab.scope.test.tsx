import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ProjectMembersTab } from './ProjectMembersTab'

const state = vi.hoisted(() => ({ activeProjectId: 'project-one', members: vi.fn() }))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: (selector: (s: { activeProjectId: string }) => unknown) => selector(state),
}))
vi.mock('@/hooks/useUserManagement', () => ({
  useUsersPage: () => ({ data: { items: [], total: 0 }, isLoading: false }),
  useProjectMembers: (projectId: string | null) => {
    state.members(projectId)
    return { data: [], isLoading: false, error: null, mutate: vi.fn() }
  },
}))
vi.mock('@/services/projectsService', () => ({ projectsService: {
  list: async () => [{ id: 'project-one', name: 'Project One' }],
} }))

describe('TL-21 initial membership scope', () => {
  it('loads the project selected in the top bar without requiring a second selection', async () => {
    state.activeProjectId = 'project-one'
    render(<ProjectMembersTab isAdmin canManageMembers />)
    await screen.findByRole('option', { name: 'Project One' })
    expect(screen.getByLabelText('Select Project:')).toHaveValue('project-one')
    expect(state.members).toHaveBeenCalledWith('project-one')
  })
  it('does not request membership for the All Projects sentinel', async () => {
    state.activeProjectId = '__ALL__'
    state.members.mockClear()
    render(<ProjectMembersTab isAdmin canManageMembers />)
    await screen.findByRole('option', { name: 'Project One' })
    expect(screen.getByLabelText('Select Project:')).toHaveValue('')
    expect(state.members).not.toHaveBeenCalledWith('__ALL__')
  })
})
