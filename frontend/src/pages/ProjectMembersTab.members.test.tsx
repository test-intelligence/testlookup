/**
 * Project members: adding, changing a role, removing, the default QA lead and
 * the one-time reset password. The real member hooks run, so the list shown
 * after each write is the page's own cache edit.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { projectsService } from '@/services/projectsService'
import { userManagementService, type ProjectMember } from '@/services/userManagementService'
import type { Project } from '@/types/projects'
import { useAuthStore } from '@/store/authStore'
import { copyTextToClipboard } from '@/utils/clipboard'
import { ProjectMembersTab } from './ProjectMembersTab'

vi.mock('@/services/projectsService', () => ({
  projectsService: { list: vi.fn(), update: vi.fn(), resetDefaultQaLeadPassword: vi.fn() },
}))
vi.mock('@/services/userManagementService', () => ({
  userManagementService: {
    listProjectMembers: vi.fn(), listUsersPage: vi.fn(), addProjectMember: vi.fn(), updateProjectMemberRole: vi.fn(), removeProjectMember: vi.fn(),
  },
}))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const projects = vi.mocked(projectsService)
const users = vi.mocked(userManagementService)

const project = (id: string, over: Partial<Project> = {}) =>
  ({ id, name: `Project ${id}`, slug: id, is_active: true, created_at: '', default_qa_lead_user_id: null, ...over }) as Project
const member = (user: string, over: Partial<ProjectMember> = {}) => ({
  id: `m-${user}`, project_id: 'p1', user_id: user, role: 'TESTER', full_name: `Name ${user}`, username: user, email: `${user}@x.test`,
  created_at: '2026-05-01T00:00:00Z', ...over,
}) as ProjectMember

beforeEach(() => {
  vi.resetAllMocks()
  projects.list.mockResolvedValue([project('p1'), project('p2')])
  users.listProjectMembers.mockResolvedValue([member('ann'), member('lead', { role: 'QA_LEAD' })])
  users.listUsersPage.mockResolvedValue({ items: [], total: 0 } as never)
  vi.mocked(copyTextToClipboard).mockResolvedValue(true)
})

const pickProject = async (id: string) => {
  await screen.findByRole('option', { name: `Project ${id}` })
  fireEvent.change(screen.getByLabelText('Select Project:'), { target: { value: id } })
}
async function show(admin = true) {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <ProjectMembersTab isAdmin={admin} canManageMembers />
    </SWRConfig>,
  )
  await pickProject('p1')
}
const row = async (user: string) => (await screen.findByText(`${user}@x.test`)).closest('tr') as HTMLElement
const roleOf = async (user: string) => within(await row(user)).getByRole('combobox')
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

describe('ProjectMembersTab: the list', () => {
  it('a role change shows once the server accepts it, and not when it refuses', async () => {
    await show()
    users.updateProjectMemberRole.mockResolvedValueOnce(member('ann', { role: 'QA_ENGINEER' }))
    fireEvent.change(await roleOf('ann'), { target: { value: 'QA_ENGINEER' } })
    await waitFor(async () => expect(await roleOf('ann')).toHaveValue('QA_ENGINEER'))
    expect(users.updateProjectMemberRole).toHaveBeenCalledWith('p1', 'ann', 'QA_ENGINEER')

    users.updateProjectMemberRole.mockRejectedValueOnce(new Error('403'))
    fireEvent.change(await roleOf('ann'), { target: { value: 'VIEWER' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to update role'))
    expect(await roleOf('ann')).toHaveValue('QA_ENGINEER')
  })

  it('a removed member leaves the list; a refused removal keeps them', async () => {
    users.removeProjectMember.mockRejectedValueOnce(new Error('500')).mockResolvedValueOnce(undefined as never)
    await show()
    const remove = async () => {
      fireEvent.click(within(await row('ann')).getByTitle('Remove from project'))
      click('Remove')
    }
    await remove()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to remove member'))
    expect(await row('ann')).toBeInTheDocument()
    await remove()
    await waitFor(() => expect(screen.queryByText('ann@x.test')).toBeNull())
    expect(screen.getByText('lead@x.test')).toBeInTheDocument()
  })

  it('a failed read is said', async () => {
    users.listProjectMembers.mockRejectedValue(new Error('503'))
    await show()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load project members'))
  })

  it('a project with nobody offers to add the first member', async () => {
    users.listProjectMembers.mockResolvedValue([])
    await show()
    fireEvent.click(await screen.findByRole('button', { name: 'Add the first member' }))
    expect(await screen.findByText('No eligible users found.')).toBeInTheDocument()
  })
})

describe('ProjectMembersTab: a QA lead (issue 962)', () => {
  const before = useAuthStore.getState().user
  beforeEach(() => useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never }))
  afterEach(() => useAuthStore.setState({ user: before }))

  it('adds members and changes roles, up to the ones the server lets them give', async () => {
    await show(false)
    const offered = within(await roleOf('ann')).getAllByRole('option').map((option) => (option as HTMLOptionElement).value)
    expect(offered).toContain('QA_LEAD')
    expect(offered).not.toContain('ADMIN')
    expect(offered).not.toContain('RELEASE_MANAGER')
    expect(within(await row('ann')).getByRole('button', { name: 'Extra roles' })).toBeInTheDocument()
    expect(within(await row('ann')).queryByTitle('Remove from project')).toBeNull()
    click('Add Member')
    expect(within(screen.getByLabelText('Project Role')).queryByRole('option', { name: 'Admin' })).toBeNull()
  })

  it('cannot change their own membership, which the server refuses', async () => {
    await show(false)
    const own = await row('lead')
    expect(within(own).queryByRole('combobox')).toBeNull()
    expect(within(own).queryByRole('button', { name: 'Extra roles' })).toBeNull()
  })
})

describe('ProjectMembersTab: adding', () => {
  it('adds the person picked with the role picked, and lists them', async () => {
    users.listUsersPage.mockResolvedValue({
      items: [{ id: 'bob', username: 'bob', full_name: 'Bob', email: 'bob@x.test', is_active: true }], total: 1,
    } as never)
    users.addProjectMember.mockResolvedValue(member('bob', { role: 'VIEWER' }))
    await show()
    await row('ann')
    click('Add Member')
    const person = (await screen.findByRole('option', { name: 'Bob (bob@x.test)' })).parentElement as HTMLElement
    fireEvent.change(person, { target: { value: 'bob' } })
    fireEvent.change(screen.getByLabelText('Project Role'), { target: { value: 'VIEWER' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Add Member' }).slice(-1)[0])
    expect(await row('bob')).toHaveTextContent('Name bob')
    expect(users.addProjectMember).toHaveBeenCalledWith('p1', 'bob', 'VIEWER')
  })

  it('a refused user search says so instead of "no eligible users"', async () => {
    users.listUsersPage.mockRejectedValue(new Error('403'))
    await show()
    await row('ann')
    click('Add Member')
    expect(await screen.findByText(/Could not load users/)).toBeInTheDocument()
    expect(screen.queryByText('No eligible users found.')).toBeNull()
  })
})

describe('ProjectMembersTab: the default QA lead', () => {
  const picker = async () => (await screen.findByRole('option', { name: 'Name lead (lead@x.test)' })).parentElement as HTMLElement

  it('saves the pick, and Save rests again once it is the stored value', async () => {
    projects.update.mockResolvedValue(project('p1', { default_qa_lead_user_id: 'lead' }))
    await show()
    fireEvent.change(await picker(), { target: { value: 'lead' } })
    click('Save')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Default QA Lead updated'))
    expect(projects.update).toHaveBeenCalledWith('p1', { default_qa_lead_user_id: 'lead' })
    expect(await picker()).toHaveValue('lead')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('a refusal shows the server’s reason and leaves Save ready', async () => {
    projects.update.mockRejectedValue({ response: { data: { detail: 'Not a QA lead here' } } })
    await show()
    fireEvent.change(await picker(), { target: { value: 'lead' } })
    click('Save')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Not a QA lead here'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
  })
})

describe('ProjectMembersTab: the reset password', () => {
  const reset = async () => {
    await show()
    fireEvent.click(await screen.findByRole('button', { name: 'Reset QA Lead password' }))
    click('Reset password')
  }

  it('is shown once in the card, never in a toast, and Done takes it away', async () => {
    projects.resetDefaultQaLeadPassword.mockResolvedValue({ email: 'qa@x.test', password: 'one-time-value' } as never)
    await reset()
    expect(await screen.findByText('one-time-value')).toBeInTheDocument()
    await waitFor(() => expect(toast.success).toHaveBeenCalled())
    expect(JSON.stringify(vi.mocked(toast.success).mock.calls)).not.toContain('one-time-value')
    click('Done')
    expect(screen.queryByText('one-time-value')).toBeNull()
  })

  it('a blocked clipboard is not reported as copied', async () => {
    vi.mocked(copyTextToClipboard).mockResolvedValue(false)
    projects.resetDefaultQaLeadPassword.mockResolvedValue({ email: 'qa@x.test', password: 'one-time-value' } as never)
    await reset()
    await screen.findByText('one-time-value')
    await waitFor(() => expect(vi.mocked(toast.success).mock.calls[0][0]).toBe(
      'Password reset for qa@x.test. Copy it below — it is shown once.'))
    click('Copy')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Clipboard access denied — copy manually'))
  })

  it('an answer that lands after a switch to another project is not shown there', async () => {
    let answer!: (value: never) => void
    projects.resetDefaultQaLeadPassword.mockReturnValue(new Promise((resolve) => { answer = resolve }))
    await reset()
    await pickProject('p2')
    answer({ email: 'qa@x.test', password: 'one-time-value' } as never)
    await waitFor(() => expect(copyTextToClipboard).toHaveBeenCalledWith('one-time-value'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Reset QA Lead password' })).toBeEnabled())
    expect(screen.queryByText('one-time-value')).toBeNull()
  })
})

it('a failed member read does not claim the project is empty', async () => {
  users.listProjectMembers.mockRejectedValue(new Error('503'))
  await show()
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load project members'))
  expect(screen.queryByText(/No members assigned to/)).toBeNull()
  // Nor that it has no QA lead; and nobody can be added to a list that is not known.
  expect(screen.queryByText(/No project members have the QA Lead role yet/)).toBeNull()
  expect(screen.queryByRole('button', { name: 'Add Member' })).toBeNull()
  users.listProjectMembers.mockResolvedValue([member('ann')])
  click('Retry')
  expect(await row('ann')).toBeInTheDocument()
  expect(screen.getByText(/No project members have the QA Lead role yet/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add Member' })).toBeInTheDocument()
})

it('projects that cannot be read are not offered as an empty choice; Retry reads them', async () => {
  projects.list.mockRejectedValueOnce(new Error('503'))
  render(<ProjectMembersTab isAdmin canManageMembers />)
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.queryByText('Select a project to view and manage its members.')).toBeNull()
  click('Retry')
  expect(await screen.findByRole('option', { name: 'Project p1' })).toBeInTheDocument()
  expect(screen.getByText('Select a project to view and manage its members.')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})
