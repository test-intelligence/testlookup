/**
 * The one-time links a person follows signed out (W17b ADM-01 / ADM-02), hermetic, 1280 × 800:
 *
 *  - `/accept-invite#token=…`: the invitation is previewed, the token leaves the address bar, and the account is
 *    created with ONE `POST …/invitations/accept` that signs the person in. A dead link (400) reads as a dead link; a
 *    server that could not answer does NOT (it is not the invitee's fault, and the link still works).
 *  - `/register?token=…&email=…` (links handed out before W17b) forwards with the token moved into the fragment.
 *  - `/forgot-password`: the confirmation is the same sentence whatever the server answers, so the page cannot say
 *    whether an address has an account. Without mail it says to ask an administrator and offers no form.
 *  - `/reset-password/confirm#token=…`: one `POST …/password/reset`, then sign-in says every session was signed out.
 *  - `/reset-password` (the forced first-sign-in change): every route leads there until the password is set.
 *
 * Harness: `tests/lib/public-pages.ts` (no stored session, fail closed).
 */
import { expect, test, type Page } from '@playwright/test'
import { type ApiHandlers } from '../lib/production-pages'
import {
  ACCOUNT, assertHermetic, expectNoTokenInAddress, expectSignedOut, openSignedOut, PUBLIC_VIEWPORT, recording, respond,
  SIGN_IN_PAGE, signedInShell, storedSession, TOKENS, type Write,
} from '../lib/public-pages'
import { withoutScope } from '../lib/scope-address'

test.use(PUBLIC_VIEWPORT)

const INVITE_LINK_ID = 'inv_3fJq8ZkT0aXw'
const RESET_LINK_ID = 'rst_9LmB2cVd7eRy'
const PREVIEW = {
  email: 'dana@example.test', role: 'QA_ENGINEER', invited_by_name: 'Priya Raman',
  expires_at: '2026-09-25T12:00:00Z', project_names: ['Checkout', 'Payments'], sso_required: false,
}
const DEAD_INVITE = 'This invitation link is invalid, expired or already used.'
const DEAD_RESET = 'This reset link is invalid, expired or already used.'
const ON_ITS_WAY = 'If an account exists for that address, a reset link is on its way.'

const PREVIEW_API = '/api/v1/auth/invitations/preview'
const ACCEPT_API = '/api/v1/auth/invitations/accept'
const FORGOT_API = '/api/v1/auth/password/forgot'
const RESET_API = '/api/v1/auth/password/reset'

async function fillInvite(page: Page, password = 'correct horse battery', confirm = password) {
  await page.getByLabel('Username').fill('  dana  ')
  await page.getByLabel('Full name').fill('Dana Whitfield')
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByLabel('Confirm password').fill(confirm)
}
const createAccount = (page: Page) => page.getByRole('button', { name: 'Create account and sign in' })

test.describe('accepting an invitation', () => {
  test('the invitation is previewed, the token leaves the address bar, and one accept signs the invitee in', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, recording(writes, () => PREVIEW), 'POST'],
      [ACCEPT_API, recording(writes, () => TOKENS), 'POST'],
      ...signedInShell(),
    ])

    await expect(page.getByTestId('invite-summary')).toHaveText('You were invited by Priya Raman as QA Engineer.')
    await expect(page.getByText('Projects: Checkout, Payments')).toBeVisible()
    await expect(page.getByLabel('Email')).toHaveValue(PREVIEW.email)
    await expect(page.getByLabel('Email')).toBeDisabled()
    await expectNoTokenInAddress(page, INVITE_LINK_ID)
    await expectSignedOut(page)
    assertHermetic(api, errors)

    await fillInvite(page)
    await createAccount(page).click()

    await expect(page).toHaveURL((url) => /\/overview$/.test(withoutScope(url)))
    expect(writes).toEqual([
      { line: `POST ${PREVIEW_API}`, body: { token: INVITE_LINK_ID } },
      {
        line: `POST ${ACCEPT_API}`,
        body: { token: INVITE_LINK_ID, username: 'dana', full_name: 'Dana Whitfield', password: 'correct horse battery' },
      },
    ])
    await expect.poll(() => storedSession(page)).toEqual({
      token: TOKENS.access_token, refreshToken: TOKENS.refresh_token, username: ACCOUNT.username, isAuthenticated: true,
    })
    expect(errors, 'uncaught page errors').toEqual([])
  })

  test('passwords that differ, or one under 8 characters, never reach the server', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => PREVIEW, 'POST'],
      [ACCEPT_API, recording(writes, () => TOKENS), 'POST'],
    ])
    await expect(page.getByTestId('invite-summary')).toBeVisible()

    await fillInvite(page, 'correct horse battery', 'correct horse batterx')
    await expect(page.getByText('Passwords do not match.')).toBeVisible()
    await expect(createAccount(page)).toBeDisabled()

    await fillInvite(page, 'short', 'short')
    await expect(page.getByText('Passwords do not match.')).toHaveCount(0)
    await createAccount(page).click()
    // The browser's own `minlength` check holds the form; the page's guard is the second line.
    await expect(page.getByLabel('Password', { exact: true })).toHaveJSProperty('validity.tooShort', true)
    await expect(page.getByTestId('invite-summary')).toBeVisible()

    expect(writes, 'an account request was sent').toEqual([])
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a refusal that is about the form (409) is shown in the server\'s words and the form is kept', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => PREVIEW, 'POST'],
      [ACCEPT_API, recording(writes, (_body, nth) => (nth === 1 ? respond(409, { detail: 'That username is already taken.' }) : TOKENS)), 'POST'],
      ...signedInShell(),
    ])
    await expect(page.getByTestId('invite-summary')).toBeVisible()
    await fillInvite(page)
    await createAccount(page).click()

    await expect(page.getByRole('alert')).toHaveText('That username is already taken.')
    await expect(page.getByLabel('Full name')).toHaveValue('Dana Whitfield')
    await expect(page.getByTestId('invite-invalid')).toHaveCount(0)
    await expectSignedOut(page)
    assertHermetic(api, errors)

    await page.getByLabel('Username').fill('dana.w')
    await createAccount(page).click()
    await expect(page).toHaveURL((url) => /\/overview$/.test(withoutScope(url)))
    expect(writes.map((write) => (write.body as { username: string }).username)).toEqual(['dana', 'dana.w'])
  })

  test('an account that still owes two-factor set-up is sent to sign in, and told why', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => PREVIEW, 'POST'],
      [ACCEPT_API, () => ({ mfa_enrollment_required: true, enrollment_token: 'enroll-1', expires_in: 600, required_for_role: 'QA_ENGINEER' }), 'POST'],
      ...SIGN_IN_PAGE,
    ])
    await expect(page.getByTestId('invite-summary')).toBeVisible()
    await fillInvite(page)
    await createAccount(page).click()

    await expect(page).toHaveURL(/\/login\?invited=1$/)
    await expect(page.getByRole('alert')).toHaveText('Your account is ready. Sign in to set up two-factor authentication.')
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a dead link (400) says so and offers sign-in; a server that could not answer does not call the link dead', async ({ page }) => {
    const dead = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => respond(400, { detail: 'Invalid invitation' }), 'POST'],
      ...SIGN_IN_PAGE,
    ])
    await expect(page.getByTestId('invite-invalid').getByRole('alert')).toHaveText(DEAD_INVITE)
    await expect(page.getByText('Ask your administrator for a new invitation.')).toBeVisible()
    await expect(createAccount(page)).toHaveCount(0)
    await expectNoTokenInAddress(page, INVITE_LINK_ID)
    await page.getByRole('link', { name: 'Go to sign in' }).click()
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
    assertHermetic(dead.api, dead.errors)
  })

  test('a server error while checking the invitation is not reported as a dead link', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => respond(503, { detail: 'Service unavailable' }), 'POST'],
    ])
    await expect(page.getByTestId('invite-load-error').getByRole('alert')).toHaveText(
      'We could not check this invitation right now. Try the link again in a moment.',
    )
    await expect(page.getByText(DEAD_INVITE)).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('a link that expires between the preview and the submit turns into the dead-link page', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => PREVIEW, 'POST'],
      [ACCEPT_API, () => respond(400, { detail: 'Invalid invitation' }), 'POST'],
    ])
    await expect(page.getByTestId('invite-summary')).toBeVisible()
    await fillInvite(page)
    await createAccount(page).click()
    await expect(page.getByTestId('invite-invalid').getByRole('alert')).toHaveText(DEAD_INVITE)
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('no token in the link asks the server nothing', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/accept-invite', [])
    await expect(page.getByTestId('invite-invalid').getByRole('alert')).toHaveText(DEAD_INVITE)
    expect(api.seen.filter((line) => line.includes('/invitations/'))).toEqual([])
    assertHermetic(api, errors)
  })

  test('a workspace that signs in with SSO offers no password form, and names the address to use', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, `/accept-invite#token=${INVITE_LINK_ID}`, [
      [PREVIEW_API, () => ({ ...PREVIEW, invited_by_name: null, project_names: [], sso_required: true }), 'POST'],
    ])
    await expect(page.getByTestId('invite-summary')).toHaveText('You were invited by an administrator as QA Engineer.')
    await expect(page.getByRole('alert')).toContainText('This workspace signs in with single sign-on.')
    await expect(page.getByRole('alert')).toContainText(PREVIEW.email)
    await expect(page.getByText(/^Projects:/)).toHaveCount(0)
    await expect(page.getByLabel('Username')).toHaveCount(0)
    await expect(createAccount(page)).toHaveCount(0)
    await expect(page.getByRole('link', { name: 'Go to sign in' })).toHaveAttribute('href', '/login')
    assertHermetic(api, errors)
  })

  test('an old /register link forwards with the token in the fragment and the email dropped', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, `/register?token=${INVITE_LINK_ID}&email=dana%40example.test`, [
      [PREVIEW_API, recording(writes, () => PREVIEW), 'POST'],
    ])
    await expect(page.getByTestId('invite-summary')).toBeVisible()
    await expect(page).toHaveURL(/\/accept-invite$/)
    expect(page.url()).not.toContain('dana')
    expect(writes).toEqual([{ line: `POST ${PREVIEW_API}`, body: { token: INVITE_LINK_ID } }])
    assertHermetic(api, errors)
  })

  test('an old /register link with no token goes to sign-in', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/register', [...SIGN_IN_PAGE])
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
    assertHermetic(api, errors)
  })
})

test.describe('forgotten password', () => {
  const withMail: ApiHandlers = [['/api/v1/auth/options', () => ({ registration_enabled: false, password_reset_email: true })]]

  test('sign-in links to it, and an address gets the confirmation with one request', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [FORGOT_API, recording(writes, () => respond(202, { detail: 'accepted' })), 'POST'],
    ])
    await page.getByRole('link', { name: 'Forgot password?' }).click()
    await expect(page).toHaveURL(/\/forgot-password$/)
    await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible()

    await page.getByLabel('Email address').fill('  dana@example.test ')
    await page.getByRole('button', { name: 'Send reset link' }).click()

    await expect(page.getByTestId('forgot-sent')).toHaveText(ON_ITS_WAY)
    await expect(page.getByRole('button', { name: 'Send reset link' })).toHaveCount(0)
    expect(writes).toEqual([{ line: `POST ${FORGOT_API}`, body: { email: 'dana@example.test' } }])
    assertHermetic(api, errors)
  })

  for (const [what, answer] of [
    ['a rate limit (429)', () => respond(429, { detail: 'Too many requests' })],
    ['a server error (500)', () => respond(500, { detail: 'boom' })],
    ['an unknown address (404)', () => respond(404, { detail: 'No such account' })],
  ] as const) {
    test(`${what} reads exactly like success, so the page cannot reveal whether an account exists`, async ({ page }) => {
      const { api, errors } = await openSignedOut(page, '/forgot-password', [...withMail, [FORGOT_API, answer, 'POST']])
      await page.getByLabel('Email address').fill('nobody@example.test')
      await page.getByRole('button', { name: 'Send reset link' }).click()
      await expect(page.getByTestId('forgot-sent')).toHaveText(ON_ITS_WAY)
      await expect(page.getByRole('alert')).toHaveCount(0)
      await expect(page.getByText(/too many|no such|boom/i)).toHaveCount(0)
      assertHermetic(api, errors)
    })
  }

  test('a deployment without mail offers no form and says to ask an administrator', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/forgot-password', [
      ['/api/v1/auth/options', () => ({ registration_enabled: false, password_reset_email: false })],
      ...SIGN_IN_PAGE,
    ])
    const panel = page.getByTestId('forgot-no-smtp')
    await expect(panel).toContainText('Ask an administrator for a reset link.')
    await expect(panel).toContainText('This deployment does not send email.')
    await expect(panel.getByRole('alert')).toHaveCount(0)
    await expect(page.getByLabel('Email address')).toHaveCount(0)
    await page.getByRole('link', { name: 'Back to sign in' }).click()
    await expect(page).toHaveURL(/\/login$/)
    assertHermetic(api, errors)
  })

  test('when the options cannot be read, it falls back to "ask an administrator" and says it could not check', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/forgot-password', [
      ['/api/v1/auth/options', () => respond(500, { detail: 'boom' })],
    ])
    const panel = page.getByTestId('forgot-no-smtp')
    await expect(panel).toContainText('Ask an administrator for a reset link.')
    await expect(panel.getByRole('alert')).toHaveText('Could not check whether this deployment sends email.')
    await expect(page.getByLabel('Email address')).toHaveCount(0)
    assertHermetic(api, errors)
  })
})

test.describe('setting a password from a reset link', () => {
  test('one reset, then sign-in says every session was signed out; the token never stays in the address', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, `/reset-password/confirm#token=${RESET_LINK_ID}`, [
      [RESET_API, recording(writes, () => respond(204)), 'POST'],
      ...SIGN_IN_PAGE,
    ])
    await expect(page.getByRole('heading', { name: 'Set a new password' })).toBeVisible()
    await expectNoTokenInAddress(page, RESET_LINK_ID)

    await page.getByLabel('New password', { exact: true }).fill('a much better password')
    await page.getByLabel('Confirm new password').fill('a much better passworx')
    await expect(page.getByText('Passwords do not match.')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Change password' })).toBeDisabled()
    expect(writes).toEqual([])

    await page.getByLabel('Confirm new password').fill('a much better password')
    await page.getByRole('button', { name: 'Change password' }).click()

    await expect(page).toHaveURL(/\/login\?reset=1$/)
    await expect(page.getByRole('alert')).toHaveText(
      'Your password was changed and every session was signed out. Sign in with the new password.',
    )
    expect(writes).toEqual([{ line: `POST ${RESET_API}`, body: { token: RESET_LINK_ID, new_password: 'a much better password' } }])
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a used or expired link (400) says so and leads to a new one', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, `/reset-password/confirm#token=${RESET_LINK_ID}`, [
      [RESET_API, () => respond(400, { detail: 'Invalid or expired token' }), 'POST'],
      ['/api/v1/auth/options', () => ({ registration_enabled: false, password_reset_email: true })],
    ])
    await page.getByLabel('New password', { exact: true }).fill('a much better password')
    await page.getByLabel('Confirm new password').fill('a much better password')
    await page.getByRole('button', { name: 'Change password' }).click()

    await expect(page.getByTestId('reset-invalid').getByRole('alert')).toHaveText(DEAD_RESET)
    await expect(page.getByLabel('New password', { exact: true })).toHaveCount(0)
    await page.getByRole('link', { name: 'Get a new link' }).click()
    await expect(page).toHaveURL(/\/forgot-password$/)
    await expect(page.getByLabel('Email address')).toBeVisible()
    assertHermetic(api, errors)
  })

  test('a refusal about the password itself (422) keeps the form and shows the server\'s sentence', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, `/reset-password/confirm#token=${RESET_LINK_ID}`, [
      [RESET_API, () => respond(422, { detail: 'That password has appeared in a known breach. Choose another.' }), 'POST'],
    ])
    await page.getByLabel('New password', { exact: true }).fill('password123')
    await page.getByLabel('Confirm new password').fill('password123')
    await page.getByRole('button', { name: 'Change password' }).click()

    await expect(page.getByRole('alert')).toHaveText('That password has appeared in a known breach. Choose another.')
    await expect(page.getByTestId('reset-invalid')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Change password' })).toBeEnabled()
    await expect(page).toHaveURL(/\/reset-password\/confirm$/)
    assertHermetic(api, errors)
  })

  test('no token in the link is a dead link, with nothing asked of the server', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/reset-password/confirm', [])
    await expect(page.getByTestId('reset-invalid').getByRole('alert')).toHaveText(DEAD_RESET)
    expect(api.seen).toEqual([])
    assertHermetic(api, errors)
  })
})

test.describe('the forced first-sign-in password change', () => {
  const MUST_CHANGE = { ...ACCOUNT, must_change_password: true }
  const FIRST_TIME_API = '/api/v1/auth/first-time-reset'

  async function openAsNewAccount(page: Page, path: string, handlers: ApiHandlers) {
    await page.addInitScript((user) => {
      // Only on the first document: the page signs this account out, and a reload must not sign it back in.
      if (sessionStorage.getItem('seeded')) return
      sessionStorage.setItem('seeded', '1')
      localStorage.setItem('auth-storage', JSON.stringify({
        state: { token: 'temporary', refreshToken: 'temporary-refresh', user, isAuthenticated: true }, version: 0,
      }))
    }, MUST_CHANGE)
    return openSignedOut(page, path, handlers, MUST_CHANGE)
  }

  test('every route leads to it, and setting the password signs the account out to sign in again', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openAsNewAccount(page, '/runs?status=FAILED', [
      [FIRST_TIME_API, recording(writes, () => ({ detail: 'Password updated' })), 'POST'],
      ...SIGN_IN_PAGE,
    ])
    await expect(page).toHaveURL(/\/reset-password$/)
    await expect(page.getByRole('heading', { name: 'Set your password' })).toBeVisible()
    await expect(page.getByText('Hi Dana Whitfield! Please set a permanent password before continuing.')).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0)

    await page.getByLabel('New Password').fill('a permanent password')
    await page.getByLabel('Confirm Password').fill('a permanent passworx')
    await page.getByRole('button', { name: 'Set Password & Continue' }).click()
    await expect(page.getByText('Passwords do not match')).toBeVisible()
    expect(writes, 'a mismatch was sent').toEqual([])

    await page.getByLabel('Confirm Password').fill('a permanent password')
    await page.getByRole('button', { name: 'Set Password & Continue' }).click()

    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByText('Password updated. Sign in with your new password.')).toBeVisible()
    expect(writes).toEqual([
      { line: `POST ${FIRST_TIME_API}`, body: { new_password: 'a permanent password', confirm_password: 'a permanent password' } },
    ])
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a refusal keeps the account on the page, still signed in, with the server\'s reason', async ({ page }) => {
    const { api, errors } = await openAsNewAccount(page, '/overview', [
      [FIRST_TIME_API, () => respond(400, { detail: 'The new password must differ from the temporary one.' }), 'POST'],
    ])
    await expect(page).toHaveURL(/\/reset-password$/)
    await page.getByLabel('New Password').fill('a permanent password')
    await page.getByLabel('Confirm Password').fill('a permanent password')
    await page.getByRole('button', { name: 'Set Password & Continue' }).click()

    // Once: the page reports its own refusals, so the global error toast stays out of it.
    await expect(page.getByText('The new password must differ from the temporary one.')).toHaveCount(1)
    await expect(page).toHaveURL(/\/reset-password$/)
    expect((await storedSession(page))?.token).toBe('temporary')
    assertHermetic(api, errors)
  })
})
