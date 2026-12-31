/**
 * Two-factor authentication beyond the sign-in challenge (which `auth-sign-in-second-step.spec.ts` owns), hermetic:
 *
 *  - Profile › Two-Factor Authentication: turning it on asks for the password first, confirms with a live code, and
 *    shows the ten recovery codes ONCE (they cannot be dismissed until the person says they saved them). The
 *    replacement session the server issues is installed BEFORE the codes are dismissed, because every earlier
 *    session was revoked. Regenerating and turning off each need the password and a current second factor.
 *  - The states that are not "off": a stored secret that cannot be read, and an account managed by single sign-on.
 *  - Sign-in when the workspace requires it and the account has not set it up: nobody is signed in until the
 *    recovery codes are acknowledged.
 *  - `/settings/mfa-policy`: turning the requirement ON is confirmed in words before anything is saved; "Everyone"
 *    is sent as `clear_required_for_role` (a null role alone is a no-op on the server).
 *
 * Harness: `tests/lib/rollout.ts` (signed in, fail closed) and `tests/lib/public-pages.ts` (signed out).
 */
import { expect, test, type Page } from '@playwright/test'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, openRollout } from '../lib/rollout'
import {
  ACCOUNT, expectSignedOut, openSignedOut, recording, SIGN_IN_PAGE, signedInShell, storedSession, TOKENS, type Write,
} from '../lib/public-pages'
import { LAYOUT, USER } from '../visual/production/fixtures'
import { withoutScope } from '../lib/scope-address'

test.use({ viewport: { width: 1280, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const STATUS_API = '/api/v1/auth/mfa/status'
const START_API = '/api/v1/auth/mfa/enroll/start'
const CONFIRM_API = '/api/v1/auth/mfa/enroll/confirm'
const DISABLE_API = '/api/v1/auth/mfa/disable'
const CODES_API = '/api/v1/auth/mfa/recovery-codes'
const POLICY_API = '/api/v1/settings/mfa-policy'

const OFF = { enabled: false, enrolled_at: null, recovery_codes_remaining: 0, required_by_policy: false, sso_managed: false, secret_unreadable: false }
const ON = { ...OFF, enabled: true, enrolled_at: '2026-09-18T12:00:00Z', recovery_codes_remaining: 10 }
const ENROLLMENT = {
  secret: 'JBSWY3DPEHPK3PXP', otpauth_uri: 'otpauth://totp/TestLookup:qa_lead?secret=JBSWY3DPEHPK3PXP&issuer=TestLookup',
  issuer: 'TestLookup', account_name: 'qa_lead', digits: 6, period_seconds: 30,
}
const CODES = Array.from({ length: 10 }, (_, i) => `RC${i}A-BCDE-FGH${i}`)
const NEW_CODES = Array.from({ length: 10 }, (_, i) => `NEW${i}-QRST-UVW${i}`)
const NEW_SESSION = { ...TOKENS, access_token: 'access-after-enrolment', refresh_token: 'refresh-after-enrolment' }

/** What Profile reads besides the two-factor card. */
const PROFILE: ApiHandlers = [
  ...LAYOUT,
  ['/api/v1/me/data-exports', () => ({ items: [], total: 0 })],
  ['/api/v1/me/erasure-request', () => null],
  ['/api/v1/oauth/grants', () => ({ connections: [] })],
]

const card = (page: Page) => page.locator('section.card').filter({ has: page.getByRole('heading', { level: 2, name: 'Two-Factor Authentication' }) })
const profileReady = (page: Page) => page.getByRole('heading', { level: 1, name: 'Profile' })
const codesPanel = (page: Page) => page.getByTestId('recovery-codes-panel')

async function expectCodesShownOnce(page: Page, codes: string[], dismiss: string) {
  await expect(page.getByTestId('recovery-codes-list').locator('li')).toHaveText(codes)
  await expect(codesPanel(page)).toContainText('This is the only time these codes will be shown.')
  const done = codesPanel(page).getByRole('button', { name: dismiss })
  await expect(done).toBeDisabled()
  await codesPanel(page).getByLabel('I have saved these recovery codes somewhere safe.').check()
  await expect(done).toBeEnabled()
  return done
}

test.describe('Profile: my own two-factor authentication', () => {
  test('turning it on: password, a live code, the recovery codes once, and the replacement session', async ({ page }) => {
    const writes: Write[] = []
    let status: typeof OFF | typeof ON = OFF
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [
        [STATUS_API, () => status],
        [START_API, recording(writes, () => ENROLLMENT), 'POST'],
        [CONFIRM_API, recording(writes, (_body, nth) => {
          if (nth === 1) return respond(400, { detail: 'That code does not match. Check the time on your phone.' })
          status = ON
          return { enabled: true, recovery_codes: CODES, tokens: NEW_SESSION }
        }), 'POST'],
        ...PROFILE,
      ],
    })
    const enable = card(page).getByRole('button', { name: 'Enable two-factor authentication' })
    await expect(page.getByTestId('mfa-not-enrolled')).toBeVisible()
    await expect(enable).toBeDisabled()

    await card(page).getByLabel('Password').fill('my current password')
    await enable.click()

    // The manual-entry secret is always beside the QR (plenty of people cannot scan).
    await expect(page.getByTestId('mfa-manual-secret')).toHaveText(/JBSW\s?Y3DP\s?EHPK\s?3PXP/)
    await expect(card(page).getByLabel('Password')).toHaveCount(0)
    const confirm = card(page).getByRole('button', { name: 'Verify and enable' })
    await expect(confirm).toBeDisabled()

    await card(page).getByLabel('Enter the code your app shows now').fill('000000')
    await confirm.click()
    await expect(card(page).getByRole('alert')).toHaveText('That code does not match. Check the time on your phone.')
    await expect(card(page).getByLabel('Enter the code your app shows now')).toHaveValue('')
    await expect(codesPanel(page)).toHaveCount(0)
    expect((await storedSession(page))?.token, 'a refused code changed the session').toBe('access')

    await card(page).getByLabel('Enter the code your app shows now').fill('123456')
    await confirm.click()

    const finish = await expectCodesShownOnce(page, CODES, 'Finish')
    // Every earlier session was revoked by the confirm: the replacement is in place while the codes are still up.
    await expect.poll(async () => (await storedSession(page))?.token).toBe(NEW_SESSION.access_token)
    expect((await storedSession(page))?.refreshToken).toBe(NEW_SESSION.refresh_token)
    await finish.click()

    await expect(page.getByTestId('mfa-enrolled')).toContainText('Enabled')
    await expect(page.getByTestId('mfa-enrolled')).toContainText('10 of 10 recovery codes remaining.')
    await expect(page.getByText(CODES[0])).toHaveCount(0)
    expect(writes).toEqual([
      { line: `POST ${START_API}`, body: { password: 'my current password' } },
      { line: `POST ${CONFIRM_API}`, body: { code: '000000' } },
      { line: `POST ${CONFIRM_API}`, body: { code: '123456' } },
    ])
    assertHermetic(api, errors)
  })

  test('a wrong password starts nothing: no secret is shown and the reason is on the card', async ({ page }) => {
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [
        [STATUS_API, () => ({ ...OFF, required_by_policy: true })],
        [START_API, () => respond(400, { detail: 'The password is not correct.' }), 'POST'],
        ...PROFILE,
      ],
    })
    await expect(card(page).getByRole('alert')).toContainText('This workspace requires two-factor authentication for your role.')
    await card(page).getByLabel('Password').fill('not my password')
    await card(page).getByRole('button', { name: 'Enable two-factor authentication' }).click()

    await expect(card(page).getByRole('alert').filter({ hasText: 'The password is not correct.' })).toBeVisible()
    await expect(page.getByTestId('mfa-manual-secret')).toHaveCount(0)
    await expect(page.getByTestId('mfa-not-enrolled')).toBeVisible()
    assertHermetic(api, errors)
  })

  test('regenerating recovery codes needs the password and a code, and says the old set is dead', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [
        [STATUS_API, () => ({ ...ON, recovery_codes_remaining: 2 })],
        [CODES_API, recording(writes, () => ({ recovery_codes: NEW_CODES })), 'POST'],
        ...PROFILE,
      ],
    })
    await expect(page.getByTestId('mfa-enrolled')).toContainText('2 of 10 recovery codes remaining. Regenerate a fresh set before you run out.')
    await card(page).getByRole('button', { name: 'Regenerate recovery codes' }).click()

    const form = page.getByTestId('mfa-regenerate-form')
    const generate = form.getByRole('button', { name: 'Generate new codes' })
    await expect(form).toContainText('immediately invalidates every code you have now')
    await expect(generate).toBeDisabled()
    await form.getByLabel('Password').fill('my current password')
    await expect(generate).toBeDisabled()
    await form.getByLabel('Authentication code').fill('123456')
    await generate.click()

    await expect(codesPanel(page)).toContainText('Your previous recovery codes have just been invalidated')
    const done = await expectCodesShownOnce(page, NEW_CODES, 'Done')
    expect(writes).toEqual([{ line: `POST ${CODES_API}`, body: { password: 'my current password', code: '123456' } }])
    await done.click()
    await expect(page.getByText(NEW_CODES[0])).toHaveCount(0)
    await expect(card(page).getByRole('button', { name: 'Regenerate recovery codes' })).toBeVisible()
    assertHermetic(api, errors)
  })

  test('turning it off with a recovery code sends that code alone, and the card goes back to "not set up"', async ({ page }) => {
    const writes: Write[] = []
    let status: typeof OFF | typeof ON = ON
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [
        [STATUS_API, () => status],
        [DISABLE_API, recording(writes, () => { status = OFF; return respond(204) }), 'POST'],
        ...PROFILE,
      ],
    })
    await card(page).getByRole('button', { name: 'Turn off two-factor authentication' }).click()
    const form = page.getByTestId('mfa-disable-form')
    await expect(form).toContainText('leaves your password as the only thing protecting this account')

    await form.getByLabel('Password').fill('my current password')
    await form.getByLabel('Authentication code').fill('123456')
    await form.getByRole('button', { name: 'Use a recovery code instead' }).click()
    await expect(form.getByLabel('Recovery code')).toHaveValue('')
    await expect(form.getByRole('button', { name: 'Turn off MFA' })).toBeDisabled()
    await form.getByLabel('Recovery code').fill('RC0A-BCDE-FGH0')
    await form.getByRole('button', { name: 'Turn off MFA' }).click()

    await expect(page.getByTestId('mfa-not-enrolled')).toBeVisible()
    expect(writes).toHaveLength(1)
    const sent = writes[0].body as Record<string, string>
    expect(Object.keys(sent).sort()).toEqual(['password', 'recovery_code'])
    expect(sent.password).toBe('my current password')
    assertHermetic(api, errors)
  })

  test('a refusal to turn it off (workspace policy) is shown on the form, and it stays on', async ({ page }) => {
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [
        [STATUS_API, () => ({ ...ON, required_by_policy: true })],
        [DISABLE_API, () => respond(403, { detail: 'Workspace policy requires MFA for your role, so it cannot be disabled.' }), 'POST'],
        ...PROFILE,
      ],
    })
    await expect(page.getByTestId('mfa-enrolled')).toContainText('Workspace policy requires MFA for your role')
    await card(page).getByRole('button', { name: 'Turn off two-factor authentication' }).click()
    const form = page.getByTestId('mfa-disable-form')
    await form.getByLabel('Password').fill('my current password')
    await form.getByLabel('Authentication code').fill('123456')
    await form.getByRole('button', { name: 'Turn off MFA' }).click()

    await expect(form.getByRole('alert')).toHaveText('Workspace policy requires MFA for your role, so it cannot be disabled.')
    await expect(page.getByTestId('mfa-enrolled')).toContainText('Enabled')
    assertHermetic(api, errors)
  })

  test('a stored secret that cannot be read is "broken", never "off": nothing can be started from here', async ({ page }) => {
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [[STATUS_API, () => ({ ...ON, secret_unreadable: true, recovery_codes_remaining: 4 })], ...PROFILE],
    })
    const broken = page.getByTestId('mfa-secret-unreadable')
    await expect(broken).toContainText('Two-factor authentication is enabled but broken')
    await expect(broken).toContainText('Contact an administrator')
    await expect(broken).toContainText('Recovery codes remaining: 4')
    await expect(card(page).getByRole('button')).toHaveCount(0)
    await expect(page.getByTestId('mfa-not-enrolled')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('an account that signs in through an identity provider is pointed there, with nothing to enable', async ({ page }) => {
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [[STATUS_API, () => ({ ...OFF, sso_managed: true })], ...PROFILE],
    })
    await expect(page.getByTestId('mfa-sso-managed')).toContainText("manage your second factor with your organisation's identity provider")
    await expect(card(page).getByRole('button')).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('settings that cannot be read say so, and are not shown as "off"', async ({ page }) => {
    const { api, errors } = await openRollout(page, '/settings/profile', {
      ready: profileReady,
      handlers: [[STATUS_API, () => respond(500, { detail: 'boom' })], ...PROFILE],
    })
    await expect(card(page).getByRole('alert')).toHaveText("We couldn't load your two-factor settings. Reload the page to try again.")
    await expect(page.getByTestId('mfa-not-enrolled')).toHaveCount(0)
    await expect(card(page).getByRole('button')).toHaveCount(0)
    assertHermetic(api, errors)
  })
})

test.describe('sign-in when the workspace requires two-factor and the account has none', () => {
  const HANDOFF = { mfa_enrollment_required: true, enrollment_token: 'enrol-token-1', expires_in: 600, required_for_role: 'QA_ENGINEER' }

  async function signIn(page: Page) {
    await page.getByLabel('Email or Username').fill('dana')
    await page.getByLabel('Password').fill('correct horse battery staple')
    await page.getByRole('button', { name: 'Log In' }).click()
  }

  test('set-up is forced, and nobody is signed in until the recovery codes are acknowledged', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      ['/api/v1/auth/login', () => HANDOFF, 'POST'],
      [START_API, recording(writes, () => ({ ...ENROLLMENT, account_name: 'dana' })), 'POST'],
      [CONFIRM_API, recording(writes, () => ({ enabled: true, recovery_codes: CODES, tokens: NEW_SESSION })), 'POST'],
      ...signedInShell(),
    ])
    await signIn(page)

    await expect(page.getByRole('heading', { name: 'Set up two-factor authentication' })).toBeVisible()
    await expect(page.getByText(/requires two-factor authentication for\s+qa engineer\s+accounts and above/)).toBeVisible()
    await expect(page.getByTestId('mfa-manual-secret')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Back to sign in' })).toBeVisible()
    await expectSignedOut(page)

    await page.getByLabel('Enter the code your app shows now').fill('123456')
    await page.getByRole('button', { name: 'Verify and enable' }).click()

    const proceed = await expectCodesShownOnce(page, CODES, 'Continue to TestLookup')
    await expect(page).toHaveURL(/\/login$/)
    await expectSignedOut(page)
    expect(api.unhandled).toEqual([])
    expect(errors).toEqual([])

    await proceed.click()
    await expect(page).toHaveURL((url) => /\/overview$/.test(withoutScope(url)))
    await expect.poll(() => storedSession(page)).toEqual({
      token: NEW_SESSION.access_token, refreshToken: NEW_SESSION.refresh_token, username: ACCOUNT.username, isAuthenticated: true,
    })
    expect(writes).toEqual([
      { line: `POST ${START_API}`, body: { enrollment_token: 'enrol-token-1' } },
      { line: `POST ${CONFIRM_API}`, body: { code: '123456', enrollment_token: 'enrol-token-1' } },
    ])
  })

  test('a set-up that took too long goes back to the password step and says why', async ({ page }) => {
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      ['/api/v1/auth/login', () => ({ ...HANDOFF, required_for_role: null }), 'POST'],
      [START_API, () => ENROLLMENT, 'POST'],
      [CONFIRM_API, () => respond(401, { detail: 'This set-up request expired. Start over.' }), 'POST'],
    ])
    await signIn(page)
    await expect(page.getByText('This workspace requires two-factor authentication for every account.')).toBeVisible()
    await page.getByLabel('Enter the code your app shows now').fill('123456')
    await page.getByRole('button', { name: 'Verify and enable' }).click()

    await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveText('This set-up request expired. Start over.')
    await expect(page.getByLabel('Password')).toHaveValue('')
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })

  test('"Back to sign in" abandons the set-up with nothing held against the account', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openSignedOut(page, '/login', [
      ...SIGN_IN_PAGE,
      ['/api/v1/auth/login', () => HANDOFF, 'POST'],
      [START_API, () => ENROLLMENT, 'POST'],
      [CONFIRM_API, recording(writes, () => respond(500)), 'POST'],
    ])
    await signIn(page)
    await page.getByRole('button', { name: 'Back to sign in' }).click()
    await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    expect(writes).toEqual([])
    await expectSignedOut(page)
    assertHermetic(api, errors)
  })
})

test.describe('/settings/mfa-policy: the workspace requirement', () => {
  const ADMIN = { ...USER, username: 'admin', full_name: 'Admin', role: 'ADMIN' }
  const POLICY = {
    require_mfa: false, required_for_role: null, required_roles: [],
    lockout_enabled: true, lockout_threshold: 5, lockout_duration_minutes: 15,
  }
  const save = (page: Page) => page.getByRole('button', { name: 'Save policy' })
  const confirmBox = (page: Page) => page.getByTestId('mfa-enable-confirm')

  async function openPolicy(page: Page, policy: Record<string, unknown>, writes: Write[], answer?: (body: unknown) => unknown) {
    return openRollout(page, '/settings/mfa-policy', {
      user: ADMIN,
      ready: (p) => p.getByRole('heading', { level: 1, name: 'MFA & lockout' }),
      handlers: [
        [POLICY_API, () => policy],
        [POLICY_API, recording(writes, (body) => (answer ? answer(body) : { ...policy, ...(body as object) })), 'PUT'],
        ...LAYOUT,
      ],
    })
  }

  test('turning the requirement on is confirmed in words before anything is saved', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openPolicy(page, POLICY, writes, (body) => ({ ...POLICY, ...(body as object) }))
    await expect(page.getByLabel('Applies to', { exact: true })).toBeDisabled()

    await page.getByLabel('Require MFA to sign in').check()
    await page.getByLabel('Applies to', { exact: true }).selectOption('QA_LEAD')
    await save(page).click()

    await expect(confirmBox(page)).toContainText('every QA Lead and above will be forced to enrol the next time they sign in')
    await expect(confirmBox(page)).toContainText('there is no self-service path')
    await expect(save(page)).toHaveCount(0)
    expect(writes, 'the policy was saved before it was confirmed').toEqual([])

    await confirmBox(page).getByRole('button', { name: 'Cancel' }).click()
    await expect(confirmBox(page)).toHaveCount(0)
    await expect(page.getByLabel('Require MFA to sign in')).toBeChecked()
    expect(writes).toEqual([])

    await save(page).click()
    await confirmBox(page).getByRole('button', { name: 'Yes, require MFA' }).click()

    await expect(page.getByText('MFA policy saved')).toBeVisible()
    await expect(confirmBox(page)).toHaveCount(0)
    expect(writes).toEqual([{
      line: `PUT ${POLICY_API}`,
      body: { require_mfa: true, lockout_enabled: true, lockout_threshold: 5, lockout_duration_minutes: 15, required_for_role: 'QA_LEAD' },
    }])
    assertHermetic(api, errors)
  })

  test('"Everyone" is sent as clear_required_for_role, and a policy already on saves without the confirmation', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openPolicy(page, { ...POLICY, require_mfa: true, required_for_role: 'ADMIN' }, writes)
    await expect(page.getByLabel('Applies to', { exact: true })).toHaveValue('ADMIN')

    await page.getByLabel('Applies to', { exact: true }).selectOption({ label: 'Everyone' })
    await page.getByLabel('Failed attempts before lockout').fill('8')
    await save(page).click()

    await expect(page.getByText('MFA policy saved')).toBeVisible()
    await expect(confirmBox(page)).toHaveCount(0)
    expect(writes).toEqual([{
      line: `PUT ${POLICY_API}`,
      body: { require_mfa: true, lockout_enabled: true, lockout_threshold: 8, lockout_duration_minutes: 15, clear_required_for_role: true },
    }])
    assertHermetic(api, errors)
  })

  for (const [field, value, message] of [
    ['Failed attempts before lockout', '2', 'Lockout threshold must be a whole number between 3 and 100'],
    ['Failed attempts before lockout', '4.5', 'Lockout threshold must be a whole number between 3 and 100'],
    ['Lockout duration (minutes)', '1441', 'Lockout duration must be a whole number between 1 and 1440 minutes'],
  ] as const) {
    test(`${field} = ${value} is refused on the page, and nothing is sent`, async ({ page }) => {
      const writes: Write[] = []
      const { api, errors } = await openPolicy(page, POLICY, writes)
      await page.getByLabel(field).fill(value)
      await save(page).click()
      await expect(page.getByText(message)).toBeVisible()
      expect(writes).toEqual([])
      assertHermetic(api, errors)
    })
  }

  test('a refused save keeps the draft and shows the server\'s reason', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openPolicy(page, { ...POLICY, require_mfa: true }, writes, () =>
      respond(409, { detail: 'You cannot require MFA before enabling it on your own account.' }))
    await page.getByLabel('Lockout duration (minutes)').fill('30')
    await save(page).click()

    await expect(page.getByText('You cannot require MFA before enabling it on your own account.').first()).toBeVisible()
    await expect(page.getByText('MFA policy saved')).toHaveCount(0)
    await expect(page.getByLabel('Lockout duration (minutes)')).toHaveValue('30')
    expect(writes).toHaveLength(1)
    assertHermetic(api, errors)
  })

  test('the lockout numbers cannot be edited while lockout is off', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await openPolicy(page, { ...POLICY, lockout_enabled: false }, writes)
    await expect(page.getByLabel('Failed attempts before lockout')).toBeDisabled()
    await expect(page.getByLabel('Lockout duration (minutes)')).toBeDisabled()
    await page.getByLabel('Lock accounts after repeated failures').check()
    await expect(page.getByLabel('Failed attempts before lockout')).toBeEnabled()
    assertHermetic(api, errors)
  })
})
