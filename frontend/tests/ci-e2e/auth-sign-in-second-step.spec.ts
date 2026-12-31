/**
 * Password sign-in beyond the happy path (`/login`), hermetic, 1280 × 800. `critical-journeys.spec.ts` owns the
 * plain sign-in and the return to a deep link; this owns what `POST /auth/login` answers besides a token pair:
 *
 *  - An MFA challenge. A wrong code KEEPS the challenge (the person is not sent back to the password); the right one
 *    signs in with ONE more `POST /auth/mfa/verify`. A recovery code is sent alone, never beside a TOTP code.
 *  - A challenge that lapses, by the clock or by the server's word, says so and leads back to the password step.
 *  - A locked account (429 + Retry-After), a throttle (429 without) and a server that cannot check (503) are each
 *    named for what they are. None of them may read as "wrong password": that sends people to reset a credential
 *    that was fine.
 *  - Single sign-on: the button asks for the provider's address with the place to return to, and refuses an address
 *    that is not http(s).
 *
 * Harness: `tests/lib/public-pages.ts` (no stored session, fail closed).
 */
import { expect, test, type Page } from '@playwright/test'
import { type ApiHandlers } from '../lib/production-pages'
import {
  ACCOUNT, assertHermetic, expectSignedOut, openSignedOut, PUBLIC_VIEWPORT, recording, respond, SIGN_IN_PAGE,
  signedInShell, storedSession, TOKENS, type Write,
} from '../lib/public-pages'
import { withoutScope } from '../lib/scope-address'

test.use(PUBLIC_VIEWPORT)

const LOGIN_API = '/api/v1/auth/login'
const VERIFY_API = '/api/v1/auth/mfa/verify'
const CHALLENGE = { mfa_required: true, challenge_token: 'challenge-1', expires_in: 300, methods: ['totp', 'recovery_code'] }
const WRONG_PASSWORD = 'Invalid username or password'
const TIMED_OUT = 'That sign-in request timed out before the code was entered. Enter your password again to get a fresh one.'

async function submitPassword(page: Page, password = 'correct horse battery staple') {
  await page.getByLabel('Email or Username').fill('dana')
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Log In' }).click()
}
const challengePanel = (page: Page) => page.getByTestId('mfa-challenge-panel')
const verify = (page: Page) => page.getByRole('button', { name: 'Verify' })

test.describe('the second factor', () => {
  test('a wrong code keeps the challenge; the right one signs in with one more verify', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [LOGIN_API, recording(writes, () => CHALLENGE), 'POST'],
      [VERIFY_API, recording(writes, (_body, nth) => (nth === 1 ? respond(401, { detail: 'Invalid authentication code.' }) : TOKENS)), 'POST'],
      ...signedInShell(),
    ])
    await submitPassword(page)

    await expect(page.getByRole('heading', { name: 'One more step' })).toBeVisible()
    await expect(challengePanel(page)).toContainText('Finish signing in as dana.')
    await expect(challengePanel(page)).toContainText(/This request expires in\s*[45]:\d\d/)
    await expect(verify(page)).toBeDisabled()
    await expectSignedOut(page)

    // Only digits are kept, and six of them arm the button.
    await page.getByLabel('Authentication code').fill('12 34-5')
    await expect(page.getByLabel('Authentication code')).toHaveValue('12345')
    await expect(verify(page)).toBeDisabled()
    await page.getByLabel('Authentication code').fill('000000')
    await verify(page).click()

    await expect(challengePanel(page).getByRole('alert')).toHaveText('Invalid authentication code.')
    await expect(page.getByLabel('Authentication code')).toHaveValue('')
    await expect(page.getByLabel('Email or Username')).toHaveCount(0)
    await expectSignedOut(page)
    assertHermetic(api, errors)

    await page.getByLabel('Authentication code').fill('123456')
    await verify(page).click()

    await expect(page).toHaveURL((url) => /\/overview$/.test(withoutScope(url)))
    expect(writes).toEqual([
      { line: `POST ${LOGIN_API}`, body: { username: 'dana', password: 'correct horse battery staple' } },
      { line: `POST ${VERIFY_API}`, body: { challenge_token: 'challenge-1', code: '000000' } },
      { line: `POST ${VERIFY_API}`, body: { challenge_token: 'challenge-1', code: '123456' } },
    ])
    await expect.poll(() => storedSession(page)).toEqual({
      token: TOKENS.access_token, refreshToken: TOKENS.refresh_token, username: ACCOUNT.username, isAuthenticated: true,
    })
    expect(errors, 'uncaught page errors').toEqual([])
  })

  test('a recovery code is sent alone, and switching factors clears what was typed', async ({ page }) => {
    const writes: Write[] = []
    await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [LOGIN_API, () => CHALLENGE, 'POST'],
      [VERIFY_API, recording(writes, () => TOKENS), 'POST'],
      ...signedInShell(),
    ])
    await submitPassword(page)
    await page.getByLabel('Authentication code').fill('123456')
    await page.getByRole('button', { name: 'Use a recovery code instead' }).click()

    await expect(page.getByLabel('Authentication code')).toHaveCount(0)
    await expect(page.getByLabel('Recovery code')).toHaveValue('')
    await expect(verify(page)).toBeDisabled()
    await page.getByLabel('Recovery code').fill('ABCD-EFGH')
    await verify(page).click()

    await expect(page).toHaveURL((url) => /\/overview$/.test(withoutScope(url)))
    expect(writes).toHaveLength(1)
    expect(writes[0].line).toBe(`POST ${VERIFY_API}`)
    const sent = writes[0].body as Record<string, unknown>
    expect(Object.keys(sent).sort()).toEqual(['challenge_token', 'recovery_code'])
    expect(String(sent.recovery_code).replace(/-/g, '').toUpperCase()).toBe('ABCDEFGH')
  })

  test('an account whose only method is its authenticator is offered no recovery code', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [LOGIN_API, () => ({ ...CHALLENGE, methods: ['totp'] }), 'POST'],
    ])
    await submitPassword(page)
    await expect(challengePanel(page)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Use a recovery code instead' })).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('a challenge the clock runs out on says so, and leads back to an empty password field with the reason', async ({ page }) => {
    await page.clock.install({ time: new Date('2026-09-18T12:00:00Z') })
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [LOGIN_API, () => ({ ...CHALLENGE, expires_in: 90 }), 'POST'],
      [VERIFY_API, recording(writes, () => TOKENS), 'POST'],
    ])
    await submitPassword(page)
    await expect(challengePanel(page)).toContainText(/This request expires in\s*1:(30|29|28)/)

    await page.clock.fastForward('01:31')

    const expired = page.getByTestId('mfa-challenge-expired')
    await expect(expired.getByRole('alert')).toHaveText(TIMED_OUT)
    await expect(verify(page)).toHaveCount(0)
    await expired.getByRole('button', { name: 'Enter your password again' }).click()

    await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveText(TIMED_OUT)
    await expect(page.getByLabel('Password')).toHaveValue('')
    expect(writes, 'a code was sent for a challenge that had lapsed').toEqual([])
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a challenge the server calls expired stops taking codes, in the server\'s words', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [LOGIN_API, () => CHALLENGE, 'POST'],
      [VERIFY_API, recording(writes, () => respond(401, { detail: 'This sign-in request expired. Start over.' })), 'POST'],
    ])
    await submitPassword(page)
    await page.getByLabel('Authentication code').fill('123456')
    await verify(page).click()

    const expired = page.getByTestId('mfa-challenge-expired')
    await expect(expired.getByRole('alert')).toHaveText('This sign-in request expired. Start over.')
    await expect(page.getByLabel('Authentication code')).toHaveCount(0)
    expect(writes).toHaveLength(1)
    assertHermetic(api, errors)
  })

  test('a second factor the server cannot check (503) is not called a wrong code, and the challenge is kept', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      [LOGIN_API, () => CHALLENGE, 'POST'],
      [VERIFY_API, () => respond(503, { detail: 'MFA verification is unavailable' }), 'POST'],
    ])
    await submitPassword(page)
    await page.getByLabel('Authentication code').fill('123456')
    await verify(page).click()

    await expect(challengePanel(page).getByRole('alert')).toContainText('this is a problem on our side, not with your code')
    await expect(challengePanel(page).getByRole('alert')).not.toContainText(/did not match|invalid/i)
    await expect(page.getByTestId('mfa-challenge-expired')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('Back leaves the challenge for the password step, with nothing held against the person', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [...SIGN_IN_PAGE, [LOGIN_API, () => CHALLENGE, 'POST']])
    await submitPassword(page)
    await challengePanel(page).getByRole('button', { name: 'Back' }).click()

    await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(page.getByLabel('Password')).toHaveValue('')
    await expect(page.getByLabel('Email or Username')).toHaveValue('dana')
    assertHermetic(api, errors)
  })
})

test.describe('a sign-in the server refuses', () => {
  const refused = (answer: () => unknown): ApiHandlers => [...SIGN_IN_PAGE, [LOGIN_API, answer, 'POST']]

  test('a wrong password says so, and nothing else', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', refused(() => respond(401, { detail: 'Incorrect username or password' })))
    await submitPassword(page, 'not the password')
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(1)
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(page).toHaveURL(/\/login$/)
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a locked account names the wait and never reads as a wrong password', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', refused(() =>
      respond(429, { detail: 'This account is locked after repeated failed sign-ins.' }, { 'Retry-After': '240' })))
    await submitPassword(page)
    await expect(page.getByRole('alert')).toHaveText('This account is locked after repeated failed sign-ins. Try again in about 4 minutes.')
    await expect(page.getByText('Account temporarily locked')).toBeVisible()
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(0)
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a throttle without a wait is not called a lock', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', refused(() => respond(429, {})))
    await submitPassword(page)
    await expect(page.getByRole('alert')).toHaveText('Too many attempts from this device. Wait a minute and try again.')
    await expect(page.getByText(/locked/i)).toHaveCount(0)
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('a server that cannot verify (503) says the problem is on its side', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', refused(() => respond(503, { detail: 'unavailable' })))
    await submitPassword(page)
    await expect(page.getByRole('alert')).toContainText('this is a problem on our side')
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('a server error (500) says the password was not judged', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', refused(() => respond(500, { detail: 'Internal Server Error' })))
    await submitPassword(page)
    await expect(page.getByRole('alert')).toHaveText(
      'The server could not check your password. This is a problem on our side. Try again shortly.',
    )
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('a disabled account (403) is told so in the server\'s sentence', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', refused(() =>
      respond(403, { detail: 'This account is disabled. Ask an administrator.' })))
    await submitPassword(page)
    await expect(page.getByRole('alert')).toHaveText('This account is disabled. Ask an administrator.')
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(0)
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('a request the network drops says the password was not checked', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [...SIGN_IN_PAGE])
    // Registered after the fail-closed router, so it wins for this one path: the connection is refused.
    await page.route(`**${LOGIN_API}`, (route) => route.abort('connectionrefused'))
    await submitPassword(page)
    await expect(page.getByRole('alert')).toHaveText(
      'The server did not answer, so your password was not checked. Check your connection and try again.',
    )
    await expect(page.getByText(WRONG_PASSWORD)).toHaveCount(0)
    expect(api.unhandled).toEqual([])
    expect(errors).toEqual([])
  })
})

test.describe('what sign-in offers', () => {
  test('self-registration and the demo are offered only when the server says so', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [...SIGN_IN_PAGE])
    await expect(page.getByRole('button', { name: 'Log In' })).toBeVisible()
    await expect(page.getByTestId('demo-sign-in')).toHaveCount(0)
    await expect(page.getByRole('button', { name: /sign in with/i })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /create an account|register|sign up/i })).toBeHidden()
    assertHermetic(api, errors)
  })

  test('a refused single sign-on comes back with a notice', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login?sso_error=1', [...SIGN_IN_PAGE])
    await expect(page.getByRole('alert')).toHaveText('Single sign-on did not complete. Try again, or ask your administrator.')
    assertHermetic(api, errors)
  })

  test('the public demo signs in with one click and no password form', async ({ page }) => {
    const writes: Write[] = []
    await openSignedOut(page, '/login', [
      ['/api/v1/sso/status', () => ({ sso_enabled: false, has_active_config: false, enforcement_mode: 'OPTIONAL' })],
      ['/api/v1/auth/options', () => ({ registration_enabled: false, demo_mode: true })],
      ['/api/v1/auth/demo-login', recording(writes, () => TOKENS), 'POST'],
      ...signedInShell({ ...ACCOUNT, username: 'demo', role: 'VIEWER' }),
    ])
    await expect(page.getByRole('heading', { name: 'Explore the TestLookup demo' })).toBeVisible()
    await expect(page.getByLabel('Password')).toHaveCount(0)
    await page.getByRole('button', { name: 'Explore the demo' }).click()

    await expect(page).toHaveURL((url) => /\/overview$/.test(withoutScope(url)))
    expect(writes).toEqual([{ line: 'POST /api/v1/auth/demo-login', body: {} }])
    await expect.poll(async () => (await storedSession(page))?.username).toBe('demo')
  })

  test('the demo says why when it cannot sign in (the nightly reset), and stays on the page', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [
      ['/api/v1/sso/status', () => ({ sso_enabled: false, has_active_config: false, enforcement_mode: 'OPTIONAL' })],
      ['/api/v1/auth/options', () => ({ registration_enabled: false, demo_mode: true })],
      ['/api/v1/auth/demo-login', () => respond(503, { detail: 'The demo is being reset. Try again in a few minutes.' }), 'POST'],
    ])
    await page.getByRole('button', { name: 'Explore the demo' }).click()
    await expect(page.getByText('The demo is being reset. Try again in a few minutes.').first()).toBeVisible()
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByRole('button', { name: 'Explore the demo' })).toBeEnabled()
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })
})

test.describe('single sign-on from the sign-in page', () => {
  const IDP = 'https://idp.example.test'
  const withSso = (enforcement: 'OPTIONAL' | 'SSO_REQUIRED', loginUrl: () => unknown, seen: string[]): ApiHandlers => [
    ['/api/v1/sso/status', () => ({ sso_enabled: true, has_active_config: true, enforcement_mode: enforcement, display_name: 'Okta' })],
    ['/api/v1/auth/options', () => ({ registration_enabled: false })],
    ['/api/v1/sso/login-url', ({ url }) => { seen.push(url.search); return loginUrl() }],
  ]

  test('the button is named after the provider and goes there, carrying the deep link to return to', async ({ page }) => {
    const seen: string[] = []
    await openSignedOut(page, '/runs?status=FAILED', withSso('OPTIONAL', () => ({ redirect_url: `${IDP}/sso/saml?SAMLRequest=abc` }), seen))
    // Registered after the fail-closed router, so it wins for this one host: the provider's page.
    await page.route(`${IDP}/**`, (route) => route.fulfill({ contentType: 'text/html', body: '<h1>Identity provider</h1>' }))
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByText('SSO is required.')).toHaveCount(0)

    await page.getByRole('button', { name: 'Sign in with Okta' }).click()

    await expect(page).toHaveURL(`${IDP}/sso/saml?SAMLRequest=abc`)
    await expect(page.getByRole('heading', { name: 'Identity provider' })).toBeVisible()
    expect(seen.map((search) => new URLSearchParams(search).get('next'))).toEqual(['/runs?status=FAILED'])
  })

  test('an address that is not http(s) is refused, and the browser stays put', async ({ page }) => {
    const seen: string[] = []
    const { api, errors } = await openSignedOut(page, '/login', withSso('SSO_REQUIRED', () => ({ redirect_url: 'javascript:alert(1)' }), seen))
    await expect(page.getByText('SSO is required. Password login is only available for admin accounts.')).toBeVisible()
    page.on('dialog', () => { throw new Error('the refused address was run as script') })

    await page.getByRole('button', { name: 'Sign in with Okta' }).click()

    await expect(page.getByText('SSO login URL rejected')).toBeVisible()
    await expect(page).toHaveURL(/\/login$/)
    expect(seen).toHaveLength(1)
    assertHermetic(api, errors)
  })

  test('a provider address the server cannot give is reported, not silently ignored', async ({ page }) => {
    const seen: string[] = []
    const { api, errors } = await openSignedOut(page, '/login', withSso('OPTIONAL', () => respond(404, { detail: 'No active SSO configuration' }), seen))
    await page.getByRole('button', { name: 'Sign in with Okta' }).click()
    await expect(page.getByText('SSO login unavailable')).toBeVisible()
    await expect(page).toHaveURL(/\/login$/)
    assertHermetic(api, errors)
  })
})
