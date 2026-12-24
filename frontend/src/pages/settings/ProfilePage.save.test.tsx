/** My Profile: saving the name and colour, and changing the password. The real auth store runs. */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/services/api'
import { useAuthStore, type User } from '@/store/authStore'
import ProfilePage from './ProfilePage'

vi.mock('@/services/api', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/api')>(),
  api: { get: vi.fn(), patch: vi.fn(), post: vi.fn() },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/hooks/useSubjectRights', () => ({ useMyExports: () => ({ data: [], error: undefined, mutate: vi.fn() }) }))
vi.mock('@/components/mfa/MfaSecuritySection', () => ({ default: () => null }))
vi.mock('@/components/account/MySessionsCard', () => ({ default: () => null }))
vi.mock('@/components/subjectRights/MyDataCard', () => ({ default: () => null }))
const patch = vi.mocked(api.patch)
const post = vi.mocked(api.post)

const USER: User = {
  id: '1', email: 'a@example.com', username: 'alice', full_name: 'Alice Adams', role: 'VIEWER', is_active: true,
  must_change_password: false, avatar_color: 'blue',
}
const initialAuth = useAuthStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: USER, token: 'access', refreshToken: 'refresh', isAuthenticated: true })
})
afterEach(() => useAuthStore.setState(initialAuth, true))

const name = () => screen.getByLabelText('Full Name')
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save Profile' }))

describe('ProfilePage: the profile', () => {
  it('saves the trimmed name and the colour, and the session shows the server’s answer', async () => {
    patch.mockResolvedValue({ data: { ...USER, full_name: 'Al Adams', avatar_color: 'red' } })
    render(<ProfilePage />)
    fireEvent.change(name(), { target: { value: '  Al Adams  ' } })
    fireEvent.click(screen.getByTitle('red'))
    save()
    await waitFor(() => expect(useAuthStore.getState().user?.full_name).toBe('Al Adams'))
    expect(patch).toHaveBeenCalledWith('/api/v1/auth/me', { full_name: 'Al Adams', avatar_color: 'red' })
    expect(useAuthStore.getState()).toMatchObject({ token: 'access', refreshToken: 'refresh' })
    expect(name()).toHaveValue('Al Adams')
  })

  it('a blank name is cleared, not saved as spaces', async () => {
    patch.mockResolvedValue({ data: { ...USER, full_name: null } })
    render(<ProfilePage />)
    fireEvent.change(name(), { target: { value: '   ' } })
    save()
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/api/v1/auth/me', { full_name: null, avatar_color: 'blue' }))
  })

  it.each([
    [422, 1],
    // The shared client already toasts a 500: a second one would repeat it.
    [500, 0],
  ])('a %i keeps the typed name and adds %i message(s) of its own', async (status, toasts) => {
    patch.mockRejectedValue({ response: { status } })
    render(<ProfilePage />)
    fireEvent.change(name(), { target: { value: 'New Name' } })
    save()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save Profile' })).toBeEnabled())
    expect(name()).toHaveValue('New Name')
    expect(toast.error).toHaveBeenCalledTimes(toasts)
    expect(useAuthStore.getState().user?.full_name).toBe('Alice Adams')
  })
})

describe('ProfilePage: the password', () => {
  const update = () => screen.getByRole('button', { name: 'Update Password' })
  const fill = (current: string, next: string, confirm = next) => {
    fireEvent.change(screen.getByLabelText('Current Password'), { target: { value: current } })
    fireEvent.change(screen.getByLabelText('New Password'), { target: { value: next } })
    fireEvent.change(screen.getByLabelText('Confirm New Password'), { target: { value: confirm } })
  }

  it('two different new passwords cannot be submitted', () => {
    render(<ProfilePage />)
    fill('old-one', 'Example-1a', 'Example-1b')
    expect(screen.getByText('Passwords do not match')).toBeInTheDocument()
    expect(update()).toBeDisabled()
  })

  it.each([
    ['aaaa', 'Weak'],
    ['aaaaaaaa', 'Fair'],
    ['Aaaaaaa1', 'Strong'],
    ['Aaaaaa1!', 'Very strong'],
  ])('rates %s as %s', (value, label) => {
    render(<ProfilePage />)
    fireEvent.change(screen.getByLabelText('New Password'), { target: { value } })
    expect(screen.getByText(label)).toBeInTheDocument()
  })

  it('a weak one is refused before it is sent', () => {
    render(<ProfilePage />)
    fill('old-one', 'aaaa')
    fireEvent.click(update())
    expect(toast.error).toHaveBeenCalledWith('Password is too weak — please make it stronger')
    expect(post).not.toHaveBeenCalled()
  })

  it('a change is sent once and every field is emptied', async () => {
    post.mockResolvedValue({ data: null })
    render(<ProfilePage />)
    fill('old-one', 'Example-1a')
    fireEvent.click(update())
    await waitFor(() => expect(screen.getByLabelText('Current Password')).toHaveValue(''))
    expect(post).toHaveBeenCalledWith('/api/v1/auth/change-password', { current_password: 'old-one', new_password: 'Example-1a' })
    expect(screen.getByLabelText('New Password')).toHaveValue('')
    expect(screen.getByLabelText('Confirm New Password')).toHaveValue('')
  })

  it('a refusal shows the server’s reason and keeps the fields', async () => {
    post.mockRejectedValue({ response: { status: 400, data: { detail: 'Current password is incorrect' } } })
    render(<ProfilePage />)
    fill('wrong', 'Example-1a')
    fireEvent.click(update())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Current password is incorrect'))
    expect(screen.getByLabelText('New Password')).toHaveValue('Example-1a')
  })
})
