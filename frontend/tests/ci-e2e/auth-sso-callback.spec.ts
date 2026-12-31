/**
 * Where the browser lands after an identity provider (`/sso/callback#code=…&next=…`), hermetic, 1280 × 800:
 *
 *  - The one-time code is exchanged ONCE (the dev server's StrictMode runs the effect twice, and the route remounts
 *    when the session appears), leaves the address bar, and the person lands where the sign-in started.
 *  - `next` is honoured only when it is a path in this app; anything else lands on Overview.
 *  - A refused exchange, or no code at all, is one dead end with a way back to sign-in; nobody is signed in.
 *
 * Harness: `tests/lib/public-pages.ts` (no stored session, fail closed).
 */
import { expect, test } from '@playwright/test'
import {
  ACCOUNT, assertHermetic, expectNoTokenInAddress, expectSignedOut, openSignedOut, PUBLIC_VIEWPORT, recording, respond,
  SIGN_IN_PAGE, signedInShell, storedSession, type Write,
} from '../lib/public-pages'
import { withoutScope } from '../lib/scope-address'

test.use(PUBLIC_VIEWPORT)

const EXCHANGE_API = '/api/v1/sso/exchange'
const CODE = 'sso_code_7Hq2'
const SSO_TOKENS = { access_token: 'sso-access', refresh_token: 'sso-refresh', token_type: 'bearer', expires_in: 1800, is_new_user: false }
const DEAD_END = 'This single sign-on link has expired or was already used.'

test('the code is exchanged once, leaves the address bar, and the person lands where the sign-in started', async ({ page }) => {
  const writes: Write[] = []
  const { errors } = await openSignedOut(page, `/sso/callback#code=${CODE}&next=${encodeURIComponent('/docs?from=sso')}`, [
    [EXCHANGE_API, recording(writes, () => SSO_TOKENS), 'POST'],
    ...signedInShell(),
  ])

  await expect(page).toHaveURL(/\/docs\?from=sso$/)
  await expect(page.getByRole('navigation', { name: 'Main navigation' })).toBeVisible()
  await expectNoTokenInAddress(page, CODE)
  await expect.poll(() => storedSession(page)).toEqual({
    token: 'sso-access', refreshToken: 'sso-refresh', username: ACCOUNT.username, isAuthenticated: true,
  })
  // Give a remount its chance to spend the code again before counting.
  await page.waitForTimeout(1_000)
  expect(writes).toEqual([{ line: `POST ${EXCHANGE_API}`, body: { code: CODE } }])
  expect(errors, 'uncaught page errors').toEqual([])
})

for (const [what, next] of [
  ['another site', 'https://evil.example/steal'],
  ['a protocol-relative address', '//evil.example/steal'],
  ['a script address', 'javascript:alert(1)'],
  ['nothing', ''],
] as const) {
  test(`a return address that is ${what} lands on Overview`, async ({ page }) => {
    await openSignedOut(page, `/sso/callback#code=${CODE}${next ? `&next=${encodeURIComponent(next)}` : ''}`, [
      [EXCHANGE_API, () => SSO_TOKENS, 'POST'],
      ...signedInShell(),
    ])
    await expect(page).toHaveURL((url) => /127\.0\.0\.1:\d+\/overview$/.test(withoutScope(url)))
    await expect.poll(async () => (await storedSession(page))?.token).toBe('sso-access')
  })
}

test('a refused exchange is a dead end with a way back to sign-in, and nobody is signed in', async ({ page }) => {
  const writes: Write[] = []
  const { api, errors } = await openSignedOut(page, `/sso/callback#code=${CODE}&next=%2Fruns`, [
    [EXCHANGE_API, recording(writes, () => respond(400, { detail: 'Invalid or expired code' })), 'POST'],
    ...SIGN_IN_PAGE,
  ])
  await expect(page.getByRole('alert')).toHaveText(DEAD_END)
  await expect(page.getByRole('status')).toHaveCount(0)
  // The page reports the refusal itself: no second, global toast with the server's wording.
  await expect(page.getByText('Invalid or expired code')).toHaveCount(0)
  await expectNoTokenInAddress(page, CODE)
  await expectSignedOut(page)
  expect(writes).toHaveLength(1)

  await page.getByRole('link', { name: 'Back to sign in' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
  assertHermetic(api, errors)
})

test('tokens that do not belong to an account (the session read is refused) sign nobody in', async ({ page }) => {
  const { api, errors } = await openSignedOut(page, `/sso/callback#code=${CODE}`, [
    [EXCHANGE_API, () => SSO_TOKENS, 'POST'],
    ['/api/v1/auth/me', () => respond(403, { detail: 'This account is disabled.' })],
  ])
  await expect(page.getByRole('alert')).toHaveText(DEAD_END)
  await expect(page).toHaveURL(/\/sso\/callback$/)
  await expectSignedOut(page)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('no code in the address asks the server nothing', async ({ page }) => {
  const { api, errors } = await openSignedOut(page, '/sso/callback', [])
  await expect(page.getByRole('alert')).toHaveText(DEAD_END)
  await expect(page.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login')
  expect(api.seen).toEqual([])
  assertHermetic(api, errors)
})
