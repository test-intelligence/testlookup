/**
 * Changing users: the inline role and status controls, Edit user with its
 * project access, and what Add User and the reset link do after the request.
 * The real user hooks run, so a row changes only when the page reads it again.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { projectsService } from '@/services/projectsService'
import { userManagementService, type UserItem, type UserRole, type UsersPageParams } from '@/services/userManagementService'
import { useAuthStore } from '@/store/authStore'
import { copyTextToClipboard } from '@/utils/clipboard'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import UserManagementPage from './UserManagementPage'

vi.mock('@/services/userManagementService', () => ({
  userManagementService: {
    listUsersPage: vi.fn(), updateUserRole: vi.fn(), updateUserStatus: vi.fn(), updateUserProfile: vi.fn(), createUser: vi.fn(),
    inviteUser: vi.fn(), listInvitations: vi.fn(), getUserMemberships: vi.fn(), addProjectMember: vi.fn(), removeProjectMember: vi.fn(),
    issuePasswordResetLink: vi.fn(),
  },
}))
vi.mock('@/services/projectsService', () => ({ projectsService: { list: vi.fn() } }))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
vi.mock('./ProjectMembersTab', () => ({ ProjectMembersTab: () => null }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

const svc = vi.mocked(userManagementService)
const user = (id: string, over: Partial<UserItem> = {}): UserItem => ({
  id, email: `${id}@x.test`, username: id, full_name: `Name ${id}`, role: 'QA_ENGINEER', is_active: true, created_at: '2026-01-01T00:00:00Z', ...over,
}) as UserItem
const refusal = (detail?: string) => Object.assign(new Error('refused'), { response: { status: 400, data: { detail } } })

/** The users the server holds. */
let stored: UserItem[]
const write = (id: string, over: Partial<UserItem>) => {
  stored = stored.map(u => (u.id === id ? { ...u, ...over } : u))
  return stored.find(u => u.id === id) as UserItem
}
/** The signed-in admin's own record, as `GET /auth/me` answers it. */
const fetchUser = vi.fn(async () => {
  const me = stored.find(u => u.id === 'me') as UserItem
  useAuthStore.setState({ user: { id: 'me', role: me.role } as never })
})
const initialAuth = useAuthStore.getState()

beforeEach(() => {
  vi.clearAllMocks()
  Object.values(svc).forEach(fn => vi.mocked(fn).mockReset())
  stored = [user('me', { role: 'ADMIN' }), user('ann'), user('bob', { is_active: false })]
  useAuthStore.setState({ user: { id: 'me', role: 'ADMIN' } as never, fetchUser })
  svc.listUsersPage.mockImplementation(async () => ({ items: stored, total: stored.length }))
  svc.updateUserRole.mockImplementation(async (id, role) => write(id, { role }))
  svc.updateUserStatus.mockImplementation(async (id, is_active) => write(id, { is_active }))
  svc.updateUserProfile.mockImplementation(async (id, over) => write(id, over as Partial<UserItem>))
  svc.getUserMemberships.mockResolvedValue([{ project_id: 'p1', project_name: 'Web', role: 'TESTER', created_at: '' }])
  svc.addProjectMember.mockResolvedValue({} as never)
  svc.removeProjectMember.mockResolvedValue({} as never)
  vi.mocked(projectsService.list).mockResolvedValue([{ id: 'p1', name: 'Web' }, { id: 'p2', name: 'Mobile' }, { id: 'p3', name: 'Api' }] as never)
  vi.mocked(copyTextToClipboard).mockResolvedValue(true)
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  resetAppMutate()
})

async function show() {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={['/users']}><UserManagementPage /></MemoryRouter>
    </SWRConfig>,
  )
  await screen.findByText('Name ann')
}
const row = (id: string) => document.querySelector(`[data-user-row="${id}"]`) as HTMLElement
const roleOf = (id: string) => screen.getByRole('combobox', { name: `Role for ${id}` })
const button = (name: string | RegExp, within_: HTMLElement = document.body) => within(within_).getByRole('button', { name })
const set = (label: string | RegExp, value: string, within_: HTMLElement = document.body) =>
  fireEvent.change(within(within_).getByLabelText(label), { target: { value } })

describe('the role and status of a row', () => {
  it('a new role is sent for that user and shown once the list is read again', async () => {
    await show()
    fireEvent.change(roleOf('ann'), { target: { value: 'QA_LEAD' } })
    await waitFor(() => expect(roleOf('ann')).toHaveValue('QA_LEAD'))
    expect(svc.updateUserRole.mock.calls).toEqual([['ann', 'QA_LEAD']])
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Role updated'))
    // Somebody else's record: the signed-in user is not read again.
    expect(fetchUser).not.toHaveBeenCalled()
  })

  it('a refused role change leaves the old role', async () => {
    svc.updateUserRole.mockRejectedValue(refusal())
    await show()
    fireEvent.change(roleOf('ann'), { target: { value: 'ADMIN' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to update role'))
    expect(roleOf('ann')).toHaveValue('QA_ENGINEER')
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('an admin who gives up the role loses the admin controls at once', async () => {
    await show()
    fireEvent.change(roleOf('me'), { target: { value: 'QA_LEAD' } })
    await waitFor(() => expect(screen.queryByRole('columnheader', { name: 'Actions' })).toBeNull())
    expect(screen.queryByRole('button', { name: 'Add User' })).toBeNull()
  })

  it('Deactivate and Activate flip the status of that user', async () => {
    await show()
    fireEvent.click(button('Deactivate', row('ann')))
    await waitFor(() => expect(row('ann')).toHaveTextContent('Inactive'))
    expect(toast.success).toHaveBeenLastCalledWith('User deactivated')
    fireEvent.click(button('Activate', row('bob')))
    await waitFor(() => expect(within(row('bob')).getByText('Active')).toBeInTheDocument())
    expect(toast.success).toHaveBeenLastCalledWith('User activated')
    expect(svc.updateUserStatus.mock.calls).toEqual([['ann', false], ['bob', true]])
  })

  it('a refused deactivation leaves the user active', async () => {
    svc.updateUserStatus.mockRejectedValue(refusal())
    await show()
    fireEvent.click(button('Deactivate', row('ann')))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to update status'))
    expect(within(row('ann')).getByText('Active')).toBeInTheDocument()
  })
})

describe('which users are asked for', () => {
  const asked = () => svc.listUsersPage.mock.lastCall?.[0] as UsersPageParams
  // The search box's 300 ms delay also runs once on opening, and goes to page 1: let it pass first.
  const showSettled = async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    await show()
    await act(async () => { vi.advanceTimersByTime(300) })
  }
  afterEach(() => { vi.useRealTimers() })

  it.each([['active', true], ['inactive', false]])('the %s filter goes to the server and starts at page 1', async (value, is_active) => {
    svc.listUsersPage.mockImplementation(async () => ({ items: stored, total: 200 }))
    await showSettled()
    fireEvent.click(button('Next'))
    await waitFor(() => expect(asked()).toEqual({ page: 2, page_size: 50 }))
    fireEvent.change(await screen.findByLabelText('Filter by status'), { target: { value } })
    await waitFor(() => expect(asked()).toEqual({ page: 1, page_size: 50, is_active }))
  })

  it('Prev goes back a page', async () => {
    svc.listUsersPage.mockImplementation(async ({ page }) => ({ items: page === 2 ? [user('zoe')] : stored, total: 51 }))
    await showSettled()
    fireEvent.click(button('Next'))
    expect(await screen.findByText('Name zoe')).toBeInTheDocument()
    expect(screen.getByTestId('users-pager')).toHaveTextContent('51–51 of 51')
    fireEvent.click(button('Prev'))
    expect(await screen.findByText('Name ann')).toBeInTheDocument()
    expect(button('Prev')).toBeDisabled()
  })
})

describe('Edit user', () => {
  async function edit(id: string) {
    await show()
    fireEvent.click(within(row(id)).getByTitle('Edit user'))
    return screen.findByRole('region', { name: 'Edit User' })
  }

  it('sends what changed, and only that; an emptied full name is cleared', async () => {
    const form = await edit('ann')
    set('Email', 'ann@new.test', form)
    set('Full Name', '', form)
    set('Role', 'QA_LEAD', form)
    set('Status', 'inactive', form)
    fireEvent.click(button('Save Changes', form))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Edit User' })).toBeNull())
    expect(svc.updateUserProfile.mock.calls).toEqual([['ann', { email: 'ann@new.test', full_name: null, role: 'QA_LEAD', is_active: false }]])
    expect(toast.success).toHaveBeenCalledWith('User updated')
    await waitFor(() => expect(row('ann')).toHaveTextContent('ann@new.test'))
  })

  it('with nothing changed sends nothing and says so', async () => {
    const form = await edit('ann')
    fireEvent.click(button('Save Changes', form))
    await waitFor(() => expect(toast).toHaveBeenCalledWith('No changes to save'))
    expect(svc.updateUserProfile).not.toHaveBeenCalled()
    expect(screen.queryByRole('region', { name: 'Edit User' })).toBeNull()
  })

  it('a new username for yourself is read back into the session', async () => {
    const form = await edit('me')
    set('Username', 'boss', form)
    fireEvent.click(button('Save Changes', form))
    await waitFor(() => expect(fetchUser).toHaveBeenCalledTimes(1))
    expect(svc.updateUserProfile.mock.calls).toEqual([['me', { username: 'boss' }]])
  })

  it('adds the user to a project with the chosen role, and takes them off one', async () => {
    const form = await edit('ann')
    await within(form).findByText('Web')
    // Only projects they are not in are offered.
    await within(form).findByRole('option', { name: 'Mobile' })
    expect(within(form).queryByRole('option', { name: 'Web' })).toBeNull()
    expect(button('Add', form)).toBeDisabled()
    set('Project to add', 'p2', form)
    set('Role in project', 'VIEWER', form)
    fireEvent.click(button('Add', form))
    expect(await within(form).findByText('Mobile', { selector: 'span' })).toBeInTheDocument()
    expect(svc.addProjectMember.mock.calls).toEqual([['p2', 'ann', 'VIEWER']])
    // The choice is cleared, so a second click cannot add the same project again.
    expect(button('Add', form)).toBeDisabled()

    fireEvent.click(within(within(form).getByText('Web').parentElement as HTMLElement).getByRole('button', { name: 'Remove' }))
    expect(await within(form).findByRole('option', { name: 'Web' })).toBeInTheDocument()
    expect(svc.removeProjectMember.mock.calls).toEqual([['p1', 'ann']])
    expect(within(form).queryByText('Web', { selector: 'span' })).toBeNull()
    expect(within(form).getByText('Mobile', { selector: 'span' })).toBeInTheDocument()
  })

  it.each([['the server’s sentence', 'User is already a member'], ['a plain message', undefined]])('a refused add shows %s and keeps the choice', async (_label, detail) => {
    svc.addProjectMember.mockRejectedValue(refusal(detail))
    const form = await edit('ann')
    await within(form).findByRole('option', { name: 'Mobile' })
    set('Project to add', 'p2', form)
    fireEvent.click(button('Add', form))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail ?? 'Failed to add to project'))
    expect(within(form).getByLabelText('Project to add')).toHaveValue('p2')
    expect(within(form).queryByText('Mobile', { selector: 'span' })).toBeNull()
  })

  it('a refused removal keeps the project', async () => {
    svc.removeProjectMember.mockRejectedValue(refusal())
    const form = await edit('ann')
    await within(form).findByText('Web')
    fireEvent.click(button('Remove', form))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to remove from project'))
    expect(within(form).getByText('Web')).toBeInTheDocument()
  })

  it('a failed membership read is not shown as "Not assigned to any projects."', async () => {
    svc.getUserMemberships.mockRejectedValueOnce(refusal('The members are being moved'))
    const form = await edit('ann')
    await within(form).findByRole('option', { name: 'Mobile' })
    expect(within(form).queryByText('Not assigned to any projects.')).toBeNull()
    expect(await within(form).findByRole('alert')).toHaveTextContent('This person’s projects could not be read. The members are being moved')
    fireEvent.click(button('Retry', form))
    expect(await within(form).findByText('Web', { selector: 'span' })).toBeInTheDocument()
    expect(within(form).queryByRole('alert')).toBeNull()
  })

  it('adding to a project while the person’s projects are not known reads them all again', async () => {
    svc.getUserMemberships.mockRejectedValueOnce(refusal())
    const form = await edit('ann')
    await within(form).findByRole('option', { name: 'Mobile' })
    svc.getUserMemberships.mockResolvedValue([{ project_id: 'p1', project_name: 'Web', role: 'TESTER', created_at: '' }, { project_id: 'p2', project_name: 'Mobile', role: 'QA_ENGINEER', created_at: '' }])
    set('Project to add', 'p2', form)
    fireEvent.click(button('Add', form))
    expect(await within(form).findByText('Web', { selector: 'span' })).toBeInTheDocument()
    expect(within(form).getByText('Mobile', { selector: 'span' })).toBeInTheDocument()
  })

  it('says "Not assigned to any projects." only once the answer is there', async () => {
    let answer = (_: never[]) => {}
    svc.getUserMemberships.mockReturnValue(new Promise(done => { answer = done as typeof answer }) as never)
    const form = await edit('ann')
    expect(within(form).queryByText('Not assigned to any projects.')).toBeNull()
    await act(async () => answer([]))
    expect(within(form).getByText('Not assigned to any projects.')).toBeInTheDocument()
  })
})

describe('Add User, after the user is created', () => {
  async function create(role: UserRole = 'TESTER') {
    svc.createUser.mockResolvedValue({ id: 'new', username: 'cat', temp_password: 'one-time-value' } as never)
    await show()
    fireEvent.click(button('Add User'))
    const form = screen.getByRole('region', { name: 'Add User' })
    set('Email address', 'cat@x.test', form)
    set('Username', 'cat', form)
    set('Full name (optional)', 'Cat', form)
    set('Role', role, form)
    fireEvent.click(button('Create User', form))
    await within(form).findByText('one-time-value')
    return form
  }

  it('sends the name and role typed, then adds the new user to a project once', async () => {
    const form = await create()
    expect(svc.createUser.mock.calls).toEqual([['cat@x.test', 'cat', 'TESTER', 'Cat']])
    await within(form).findByRole('option', { name: 'Mobile' })
    set('Project to add', 'p2', form)
    set('Role in project', 'QA_LEAD', form)
    fireEvent.click(button('Add', form))
    await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith('Added to project'))
    expect(svc.addProjectMember.mock.calls).toEqual([['p2', 'new', 'QA_LEAD']])
    expect(within(form).getByText('Mobile').tagName).not.toBe('OPTION')
    expect(within(form).queryByRole('option', { name: 'Mobile' })).toBeNull()
  })

  it('a refused add is said, and the password is still there', async () => {
    svc.addProjectMember.mockRejectedValue(refusal('Project is archived'))
    const form = await create()
    await within(form).findByRole('option', { name: 'Mobile' })
    set('Project to add', 'p2', form)
    fireEvent.click(button('Add', form))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Project is archived'))
    expect(within(form).getByText('one-time-value')).toBeInTheDocument()
    expect(within(form).getByRole('option', { name: 'Mobile' })).toBeInTheDocument()
  })

  it.each([[true, 'success', 'Copied!'], [false, 'error', 'Clipboard access denied — copy manually']] as const)(
    'Copy Password (clipboard allowed: %s) says what happened', async (allowed, kind, message) => {
      vi.mocked(copyTextToClipboard).mockResolvedValue(allowed)
      const form = await create()
      fireEvent.click(button('Copy Password', form))
      await waitFor(() => expect(toast[kind]).toHaveBeenLastCalledWith(message))
      expect(copyTextToClipboard).toHaveBeenCalledWith('one-time-value')
      expect(within(form).getByText('one-time-value')).toBeInTheDocument()
    })
})

it('Invite User: a project ticked and unticked is not in the invitation', async () => {
  svc.inviteUser.mockResolvedValue({ invitation_link: 'https://x.test/accept-invite#token=t', email_sent: true, email: 'dan@x.test' } as never)
  await show()
  fireEvent.click(button('Invite User'))
  const form = screen.getByRole('region', { name: 'Invite User' })
  set('Email address', 'dan@x.test', form)
  const web = await within(form).findByRole('checkbox', { name: 'Web' })
  fireEvent.click(web)
  fireEvent.click(within(form).getByRole('checkbox', { name: 'Mobile' }))
  fireEvent.click(web)
  fireEvent.click(button('Send Invitation', form))
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Invitation emailed'))
  expect(svc.inviteUser.mock.calls).toEqual([['dan@x.test', 'QA_ENGINEER', [{ project_id: 'p2', role: 'QA_ENGINEER' }]]])
})

it.each([['Too many reset links, try again later'], [undefined]])('a refused reset link (%s) is said and shows no link', async (detail) => {
  svc.issuePasswordResetLink.mockRejectedValue(refusal(detail))
  await show()
  fireEvent.click(button('Send password reset link to ann'))
  const section = screen.getByRole('region', { name: 'Send password reset link to Name ann' })
  fireEvent.click(button('Create reset link', section))
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail ?? 'Failed to create a reset link'))
  expect(svc.issuePasswordResetLink).toHaveBeenCalledWith('ann')
  expect(section).not.toHaveTextContent('/reset-password')
  await waitFor(() => expect(button('Create reset link', section)).toBeEnabled())
})

it('Cancel sends no reset link; a link that was made is shown until Close, and not again after it', async () => {
  svc.issuePasswordResetLink.mockResolvedValue({ link: 'https://x.test/reset-password/confirm#token=one-time-value', email_sent: false } as never)
  await show()
  const section = () => screen.getByRole('region', { name: 'Send password reset link to Name ann' })
  fireEvent.click(button('Send password reset link to ann'))
  fireEvent.click(button('Cancel', section()))
  expect(row('ann').nextElementSibling).toBe(row('bob'))
  expect(svc.issuePasswordResetLink).not.toHaveBeenCalled()

  fireEvent.click(button('Send password reset link to ann'))
  fireEvent.click(button('Create reset link', section()))
  await waitFor(() => expect(section()).toHaveTextContent('one-time-value'))
  fireEvent.click(button('Close', section()))
  expect(row('ann').nextElementSibling).toBe(row('bob'))
  fireEvent.click(button('Send password reset link to ann'))
  expect(section()).not.toHaveTextContent('one-time-value')
})

describe('a list of projects that cannot be read', () => {
  const failed = () => vi.mocked(projectsService.list).mockRejectedValueOnce(refusal('The project list is locked'))
  const said = 'The list of projects could not be read. The project list is locked'
  /** The reason, and the choices after Retry. */
  async function retried(form: HTMLElement, role: 'option' | 'checkbox') {
    expect(await within(form).findByRole('alert')).toHaveTextContent(said)
    expect(within(form).queryByRole(role, { name: 'Mobile' })).toBeNull()
    fireEvent.click(button('Retry', form))
    expect(await within(form).findByRole(role, { name: 'Mobile' })).toBeInTheDocument()
    expect(within(form).queryByRole('alert')).toBeNull()
  }

  it('is said in Edit user', async () => {
    failed()
    await show()
    fireEvent.click(within(row('ann')).getByTitle('Edit user'))
    await retried(await screen.findByRole('region', { name: 'Edit User' }), 'option')
  })

  it('is said in Add User once the user is created', async () => {
    failed()
    svc.createUser.mockResolvedValue({ id: 'new', username: 'cat', temp_password: 'one-time-value' } as never)
    await show()
    fireEvent.click(button('Add User'))
    const form = screen.getByRole('region', { name: 'Add User' })
    set('Email address', 'cat@x.test', form)
    set('Username', 'cat', form)
    fireEvent.click(button('Create User', form))
    await within(form).findByText('one-time-value')
    await retried(form, 'option')
  })

  it('is said in Invite User', async () => {
    failed()
    await show()
    fireEvent.click(button('Invite User'))
    await retried(screen.getByRole('region', { name: 'Invite User' }), 'checkbox')
  })
})

describe('a users read that failed', () => {
  it('under a filter does not show the users of the filter before', async () => {
    await show()
    svc.listUsersPage.mockRejectedValue(refusal('The directory is busy'))
    fireEvent.change(screen.getByLabelText('Filter by status'), { target: { value: 'inactive' } })
    expect(await screen.findByText('The directory is busy')).toBeInTheDocument()
    expect(screen.queryByText('Name ann')).toBeNull()
    svc.listUsersPage.mockImplementation(async () => ({ items: [user('bob', { is_active: false })], total: 1 }))
    fireEvent.click(button('Retry'))
    expect(await screen.findByText('Name bob')).toBeInTheDocument()
    expect(screen.queryByText('The directory is busy')).toBeNull()
  })

  it('on the next page still lets you go back', async () => {
    svc.listUsersPage.mockImplementation(async ({ page }) => { if (page === 2) throw refusal('The directory is busy'); return { items: stored, total: 51 } })
    await show()
    fireEvent.click(button('Next'))
    expect(await screen.findByText('The directory is busy')).toBeInTheDocument()
    expect(screen.getByTestId('users-pager')).not.toHaveTextContent(/\d/)
    expect(button('Next')).toBeDisabled()
    fireEvent.click(button('Prev'))
    expect(await screen.findByText('Name ann')).toBeInTheDocument()
  })

  it('again, for users already on the screen, leaves them there', async () => {
    await show()
    svc.listUsersPage.mockRejectedValue(refusal('The directory is busy'))
    fireEvent.change(roleOf('ann'), { target: { value: 'QA_LEAD' } })
    await waitFor(() => expect(svc.listUsersPage).toHaveBeenCalledTimes(2))
    await act(async () => {})
    expect(screen.getByText('Name ann')).toBeInTheDocument()
    expect(screen.queryByText('The directory is busy')).toBeNull()
  })
})

it('a failed users read does not claim there are no users', async () => {
  svc.listUsersPage.mockRejectedValue(new Error('503'))
  render(
    <SWRConfig value={{ provider: () => new Map(), shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={['/users']}><UserManagementPage /></MemoryRouter>
    </SWRConfig>,
  )
  await screen.findByRole('table')
  expect(screen.queryByText('No users found')).toBeNull()
  expect(screen.getByRole('alert')).toHaveTextContent('Can\'t reach the server')
})
