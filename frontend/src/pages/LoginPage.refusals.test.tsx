/**
 * The sign-in page when something is refused, and the ways back to its first
 * step. A locked account, a throttled address and a server that cannot check
 * anything are not a wrong password, and the page must not call them one. The
 * real session store runs: "signed in" is what it holds.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { confirmMfaEnrollment, startMfaEnrollment } from '@/hooks/useMfaStatus'
import { api } from '@/services/api'
import { getAuthOptions, loginWithPassword } from '@/services/authService'
import { getSSOStatus } from '@/services/ssoService'
import { useAuthStore } from '@/store/authStore'
import LoginPage from './LoginPage'

vi.mock('@/services/authService', () => ({ loginWithPassword: vi.fn(), fetchCurrentUser: vi.fn(), getAuthOptions: vi.fn(), demoLogin: vi.fn() }))
vi.mock('@/hooks/useMfaStatus', () => ({ startMfaEnrollment: vi.fn(), confirmMfaEnrollment: vi.fn(), verifyMfaChallenge: vi.fn() }))
vi.mock('@/services/ssoService', () => ({ getSSOStatus: vi.fn() }))
vi.mock('@/services/api', () => ({ api: { post: vi.fn(), get: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const login = vi.mocked(loginWithPassword)
const httpError = (status: number, detail?: unknown, headers = {}) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data: { detail }, headers } })
const initialAuth = useAuthStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(getAuthOptions).mockResolvedValue({ registration_enabled: true })
  vi.mocked(getSSOStatus).mockResolvedValue({ sso_enabled: true, has_active_config: true } as never)
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  localStorage.clear()
})

function Landed() {
  const { pathname, search } = useLocation()
  return <p>{`at ${pathname}${search}`}</p>
}
/** The page as a signed-out reader of /runs/r1?tab=analysis meets it. */
function show() {
  render(
    <MemoryRouter initialEntries={[{ pathname: '/login', state: { from: { pathname: '/runs/r1', search: '?tab=analysis' } } }]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="*" element={<Landed />} />
      </Routes>
    </MemoryRouter>,
  )
}
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const signIn = () => {
  type('Email or Username', 'alice')
  type('Password', 'typed-by-alice')
  click('Log In')
}
const signedIn = () => useAuthStore.getState().isAuthenticated
/** The password step again: the name is kept, the password is not. */
const atPasswordStep = async () => {
  expect(await screen.findByLabelText('Password')).toHaveValue('')
  expect(screen.getByLabelText('Email or Username')).toHaveValue('alice')
  expect(signedIn()).toBe(false)
}

describe('the password step', () => {
  it.each([
    ['a locked account',
      httpError(429, 'Account temporarily locked after repeated failed sign-in attempts.', { 'retry-after': '300' }),
      'Account temporarily locked', 'Account temporarily locked after repeated failed sign-in attempts. Try again in about 5 minutes.'],
    ['a throttled address', httpError(429, 'Too many login attempts. Try again in a minute.'),
      'Sign-in unavailable right now', 'Too many login attempts. Try again in a minute.'],
    ['a second factor the server cannot read', httpError(503, 'unreadable'),
      'Sign-in unavailable right now', /a problem on our side, not with your code/],
    ['a disabled account', httpError(403, 'Account disabled'), 'Account disabled', 'Account disabled'],
  ])('%s is said as that, not as a wrong password', async (_label, error, toasted, notice) => {
    login.mockRejectedValue(error)
    show()
    signIn()
    expect(await screen.findByRole('alert')).toHaveTextContent(notice)
    expect(vi.mocked(toast.error).mock.calls).toEqual([[toasted]])
    expect(await screen.findByRole('button', { name: 'Log In' })).toBeEnabled()
    expect(signedIn()).toBe(false)
  })

  it('a wrong password is called one, and the notice of an earlier attempt goes', async () => {
    login.mockRejectedValueOnce(httpError(403, 'Account disabled')).mockRejectedValue(httpError(401, 'Incorrect username or password'))
    show()
    signIn()
    await screen.findByRole('alert')
    click('Log In')
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith('Invalid username or password'))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it.each([
    ['does not answer', new Error('Network Error'), 'The server did not answer, so your password was not checked. Check your connection and try again.'],
    ['answers 502', httpError(502), 'The server could not check your password. This is a problem on our side. Try again shortly.'],
    ['refuses the request itself', httpError(400, 'The name is too long.'), 'The name is too long.'],
  ])('a server that %s is not called a wrong password', async (_label, error, notice) => {
    login.mockRejectedValue(error)
    show()
    signIn()
    await screen.findByRole('button', { name: 'Log In' })
    expect(toast.error).not.toHaveBeenCalledWith('Invalid username or password')
    expect(await screen.findByRole('alert')).toHaveTextContent(notice)
    expect(toast.error).toHaveBeenCalledWith('Sign-in unavailable right now')
  })

  // The per-name limit sends Retry-After, as a lock does.
  it('too many attempts for one name is not called a locked account', async () => {
    login.mockRejectedValue(httpError(429, 'Too many sign-in attempts for this account name. Wait a minute and try again.', { 'retry-after': '60' }))
    show()
    signIn()
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Too many sign-in attempts for this account name\./)
    expect(toast.error).not.toHaveBeenCalledWith('Account temporarily locked')
  })
})

describe('back from the two-factor steps', () => {
  it('Back from the code step asks for the password again', async () => {
    login.mockResolvedValue({ mfa_required: true, challenge_token: 'challenge', expires_in: 300, methods: ['totp'] } as never)
    show()
    signIn()
    fireEvent.click(await screen.findByRole('button', { name: 'Back' }))
    await atPasswordStep()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  describe('while setting it up', () => {
    beforeEach(() => {
      login.mockResolvedValue({ mfa_enrollment_required: true, enrollment_token: 'enrol', expires_in: 300, required_for_role: null } as never)
      vi.mocked(startMfaEnrollment).mockResolvedValue({
        secret: 'TESTONLY', otpauth_uri: 'otpauth://totp/x', issuer: 'TestLookup', account_name: 'alice', digits: 6, period_seconds: 30,
      })
    })
    async function enterCode() {
      show()
      signIn()
      fireEvent.change(await screen.findByLabelText('Enter the code your app shows now'), { target: { value: '123456' } })
      click('Verify and enable')
    }

    it('Back to sign in asks for the password again', async () => {
      show()
      signIn()
      fireEvent.click(await screen.findByRole('button', { name: 'Back to sign in' }))
      await atPasswordStep()
      expect(confirmMfaEnrollment).not.toHaveBeenCalled()
    })

    it('an account that has it already is sent back to sign in with a code', async () => {
      vi.mocked(confirmMfaEnrollment).mockRejectedValue(httpError(409, 'MFA is already enabled.'))
      await enterCode()
      await atPasswordStep()
      expect(screen.getByRole('alert')).toHaveTextContent('This account already has two-factor authentication enabled.')
    })

    it('without a new session in the answer, the user signs in again after saving the recovery codes', async () => {
      vi.mocked(confirmMfaEnrollment).mockResolvedValue({ enabled: true, recovery_codes: ['one', 'two'], tokens: null } as never)
      await enterCode()
      fireEvent.click(await screen.findByRole('checkbox', { name: /saved these recovery codes/i }))
      click('Continue to TestLookup')
      await atPasswordStep()
      expect(screen.getByRole('alert')).toHaveTextContent('Two-factor authentication is enabled. Sign in again to continue.')
    })
  })
})

describe('registering', () => {
  async function fill(confirm = 'chosen-by-bob') {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Register' }))
    type(/^Email/, 'bob@x.test')
    type(/^Username/, 'bob')
    type(/^Full Name/, 'Bob B')
    type(/^Password/, 'chosen-by-bob')
    type(/^Confirm Password/, confirm)
  }

  it('sends the form, then goes to sign-in with the email filled in and no password', async () => {
    vi.mocked(api.post).mockResolvedValue({ data: {} })
    await fill()
    click('Create Account')
    expect(await screen.findByLabelText('Email or Username')).toHaveValue('bob@x.test')
    expect(screen.getByLabelText('Password')).toHaveValue('')
    expect(vi.mocked(api.post).mock.calls).toEqual([[
      '/api/v1/auth/register', { email: 'bob@x.test', username: 'bob', full_name: 'Bob B', password: 'chosen-by-bob' }, { suppressToast: true },
    ]])
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('Account created!'))
  })

  it('two different passwords are not sent', async () => {
    await fill('chosen-by-rob')
    click('Create Account')
    expect(toast.error).toHaveBeenCalledWith('Passwords do not match')
    expect(api.post).not.toHaveBeenCalled()
  })

  it.each([['Username already taken', 'Username already taken'], [undefined, 'Registration failed. Please try again.']])(
    'a refusal (%s) is said, and the form stays as typed', async (detail, message) => {
      vi.mocked(api.post).mockRejectedValue(httpError(409, detail))
      await fill()
      click('Create Account')
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
      expect(await screen.findByRole('button', { name: 'Create Account' })).toBeEnabled()
      expect(screen.getByLabelText(/^Username/)).toHaveValue('bob')
    })

  it('Sign in goes back without sending', async () => {
    await fill()
    click('Sign in')
    expect(screen.getByRole('button', { name: 'Log In' })).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })
})

describe('single sign-on', () => {
  it.each([['a script', { redirect_url: 'javascript:alert(1)' }], ['a path', { redirect_url: '/elsewhere' }], ['nothing', {}]])(
    'an answer that names %s is refused', async (_label, data) => {
      vi.mocked(api.get).mockResolvedValue({ data })
      show()
      const before = window.location.href
      fireEvent.click(await screen.findByRole('button', { name: 'Sign in with SSO' }))
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith('SSO login URL rejected'))
      expect(window.location.href).toBe(before)
    })

  it('says when the login address cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(httpError(503))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Sign in with SSO' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('SSO login unavailable'))
    expect(screen.getByRole('button', { name: 'Log In' })).toBeEnabled()
  })
})

describe('the development quick login', () => {
  it('signs in as the seeded role and goes on to the page asked for', async () => {
    vi.mocked(api.post).mockResolvedValue({ data: { access_token: 'acc', refresh_token: 'ref' } })
    vi.mocked(api.get).mockResolvedValue({ data: { id: 'u-lead', role: 'QA_LEAD' } })
    show()
    click('QA Lead')
    expect(await screen.findByText('at /runs/r1?tab=analysis')).toBeInTheDocument()
    expect(vi.mocked(api.post).mock.calls).toEqual([['/api/v1/auth/dev-login?role=qa_lead', {}]])
    // The user is read with the new token, not with whatever session was there.
    expect(vi.mocked(api.get).mock.calls).toEqual([['/api/v1/auth/me', { headers: { Authorization: 'Bearer acc' } }]])
    expect(useAuthStore.getState()).toMatchObject({ token: 'acc', refreshToken: 'ref', user: { id: 'u-lead', role: 'QA_LEAD' } })
  })

  it('says why it is not available, and signs nobody in', async () => {
    vi.mocked(api.post).mockRejectedValue(httpError(404))
    show()
    click('Admin')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Dev login unavailable')))
    expect(await screen.findByRole('button', { name: 'Admin' })).toBeEnabled()
    expect(signedIn()).toBe(false)
  })
})
