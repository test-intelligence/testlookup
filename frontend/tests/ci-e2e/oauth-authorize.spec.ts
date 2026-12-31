/**
 * An assistant asks to connect as the signed-in person (`/oauth/authorize?client_id=…`), hermetic, 1280 × 800:
 *
 *  - The page says who is asking and where the answer goes, and Allow stays off until ONE project is chosen. What is
 *    sent is the request unchanged plus the decision: the project, and no permission the person did not tick.
 *  - Refuse is one click and sends no project, permission or code.
 *  - An account with two-factor authentication also enters a fresh code; a refused code is shown in the server's
 *    sentence, the field is emptied, and nothing was approved.
 *  - The browser leaves only for an address the API answered with that is https (or http on this computer).
 *  - A person who is signed out signs in first and comes back to the SAME request.
 *
 * Harness: `tests/lib/rollout.ts` (signed in, fail closed) and `tests/lib/public-pages.ts` (signed out).
 */
import { expect, test, type Page } from '@playwright/test'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, openRollout } from '../lib/rollout'
import { openSignedOut, recording, SIGN_IN_PAGE, TOKENS, type Write } from '../lib/public-pages'
import { USER } from '../visual/production/fixtures'

test.use({ viewport: { width: 1280, height: 800 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const REVIEW_API = '/api/v1/oauth/authorize/review'
const DECISION_API = '/api/v1/oauth/authorize/decision'
const REQUEST = {
  response_type: 'code',
  client_id: 'https://assistant.example/client.json',
  redirect_uri: 'https://assistant.example/callback',
  code_challenge: 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
  code_challenge_method: 'S256',
  scope: 'project:read project:write ai',
  resource: 'https://mcp.example.test/mcp',
  state: 'state-1',
}
const SEARCH = `?${new URLSearchParams(REQUEST)}`
const PATH = `/oauth/authorize${SEARCH}`
const CONSENT = {
  client_name: 'Example Assistant',
  client_host: 'assistant.example',
  redirect_host: 'assistant.example',
  redirect_is_loopback: false,
  resource: 'https://mcp.example.test/mcp',
  account: 'lead@example.test',
  account_name: 'QA Lead',
  projects: [{ id: 'p-checkout', name: 'Checkout' }, { id: 'p-payments', name: 'Payments' }],
  scopes: ['project:read', 'project:write', 'ai'],
  access_ends_after_days: 90,
  mfa_required: false,
}
const BACK = 'https://assistant.example/callback?code=granted-1&state=state-1'
const DENIED = 'https://assistant.example/callback?error=access_denied&state=state-1'

const consent = (changes: Partial<Record<keyof typeof CONSENT, unknown>> = {}) => () => ({ consent: { ...CONSENT, ...changes }, redirect_to: null })
const allow = (page: Page) => page.getByRole('button', { name: 'Allow' })
const project = (page: Page) => page.getByLabel('Project', { exact: true })
const heading = (page: Page) => page.getByRole('heading', { name: 'Connect Example Assistant to TestLookup' })

/** The assistant's own site, so "the browser left for it" is a URL the test can read. Registered after the router: it wins for this host. */
async function assistantSite(page: Page) {
  await page.route('https://assistant.example/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<h1>Back at the assistant</h1>' }))
}

async function open(page: Page, handlers: ApiHandlers, ready: (p: Page) => ReturnType<Page['getByRole']> = heading) {
  const opened = await openRollout(page, PATH, { handlers, ready })
  await assistantSite(page)
  return opened
}

test('who is asking is shown, Allow waits for one project, and only what was ticked is granted', async ({ page }) => {
  const writes: Write[] = []
  const { api, errors } = await open(page, [
    [REVIEW_API, recording(writes, consent()), 'POST'],
    [DECISION_API, recording(writes, () => ({ redirect_to: BACK })), 'POST'],
  ])
  const card = page.locator('[data-oauth-authorize]')
  await expect(card).toContainText('Example Assistant (assistant.example)')
  await expect(card.locator('dd').nth(1)).toHaveText('assistant.example')
  await expect(card.locator('dd').nth(2)).toHaveText('https://mcp.example.test/mcp')
  await expect(card.locator('dd').nth(3)).toContainText('QA Lead, lead@example.test')
  await expect(card).toContainText('The connection ends after 90 days.')
  await expect(card).not.toContainText('The answer goes to a program on this computer.')
  // One question, without the app around it.
  await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0)

  await expect(project(page)).toHaveValue('')
  await expect(allow(page)).toBeDisabled()
  await expect(page.getByLabel("Read this project's data")).toBeChecked()
  await expect(page.getByLabel("Read this project's data")).toBeDisabled()
  await expect(page.getByLabel('Triage and write below the QA-lead role')).not.toBeChecked()
  await expect(page.getByLabel('Ask questions and start AI runs')).not.toBeChecked()
  await expect(page.getByLabel('Authenticator code')).toHaveCount(0)
  assertHermetic(api, errors)

  await project(page).selectOption({ label: 'Payments' })
  await page.getByLabel('Ask questions and start AI runs').check()
  await allow(page).click()

  await expect(page).toHaveURL(BACK)
  await expect(page.getByRole('heading', { name: 'Back at the assistant' })).toBeVisible()
  // The dev server's StrictMode runs the review effect twice; what matters is that every review is the request
  // unchanged and that there is exactly ONE decision.
  const reviews = writes.filter((write) => write.line === `POST ${REVIEW_API}`)
  expect(reviews.length).toBeGreaterThanOrEqual(1)
  for (const review of reviews) expect(review.body).toEqual(REQUEST)
  expect(writes.filter((write) => write.line !== `POST ${REVIEW_API}`)).toEqual([
    { line: `POST ${DECISION_API}`, body: { ...REQUEST, decision: 'approved', project_id: 'p-payments', scopes: ['project:read', 'ai'] } },
  ])
})

test('Refuse is one click and sends no project, permission or code', async ({ page }) => {
  const writes: Write[] = []
  await open(page, [
    [REVIEW_API, consent({ mfa_required: true }), 'POST'],
    [DECISION_API, recording(writes, () => ({ redirect_to: DENIED })), 'POST'],
  ])
  await page.getByRole('button', { name: 'Refuse' }).click()
  await expect(page).toHaveURL(DENIED)
  expect(writes).toEqual([{ line: `POST ${DECISION_API}`, body: { ...REQUEST, decision: 'refused' } }])
})

test('a single project is already chosen; an account in no project can only refuse', async ({ page }) => {
  const one = await open(page, [[REVIEW_API, consent({ projects: [CONSENT.projects[0]] }), 'POST']])
  await expect(project(page)).toHaveValue('p-checkout')
  await expect(project(page).locator('option')).toHaveText(['Checkout'])
  await expect(allow(page)).toBeEnabled()
  assertHermetic(one.api, one.errors)
})

test('an account that is a member of no project is told so, and Allow never arms', async ({ page }) => {
  const { api, errors } = await open(page, [[REVIEW_API, consent({ projects: [] }), 'POST']])
  await expect(page.getByRole('alert')).toHaveText(
    'You are not a member of any project, so there is nothing to connect. Ask a QA lead to add you to one.',
  )
  await expect(project(page)).toHaveCount(0)
  await expect(allow(page)).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Refuse' })).toBeEnabled()
  assertHermetic(api, errors)
})

test('a permission the server did not offer is not a tick box, and a loopback answer is called out', async ({ page }) => {
  const { api, errors } = await open(page, [
    [REVIEW_API, consent({ scopes: ['project:read', 'ai', 'admin:everything'], redirect_is_loopback: true, client_host: null, redirect_host: '127.0.0.1:53211' }), 'POST'],
  ])
  await expect(page.getByLabel('Ask questions and start AI runs')).toBeVisible()
  await expect(page.getByLabel('Triage and write below the QA-lead role')).toHaveCount(0)
  await expect(page.getByText('admin:everything')).toHaveCount(0)
  await expect(page.getByRole('checkbox')).toHaveCount(2)
  await expect(page.locator('[data-oauth-authorize]')).toContainText('Example Assistant (registered by an administrator)')
  await expect(page.locator('[data-oauth-authorize]')).toContainText(
    'The answer goes to a program on this computer. TestLookup cannot tell which program asked',
  )
  assertHermetic(api, errors)
})

test('two-factor: Allow needs a code, a refused code approves nothing, and a recovery code is sent as one', async ({ page }) => {
  const writes: Write[] = []
  const { api, errors } = await open(page, [
    [REVIEW_API, consent({ mfa_required: true, projects: [CONSENT.projects[0]] }), 'POST'],
    [DECISION_API, recording(writes, (_body, nth) =>
      // 422 on purpose (`backend/app/routers/oauth.py`): a 401 reads to the web app as an expired session, which it
      // would refresh and then send the same wrong code again.
      nth === 1
        ? respond(422, { detail: { code: 'approval_factor_invalid', message: 'That code is wrong or was already used.' } })
        : { redirect_to: BACK }), 'POST'],
  ])
  await expect(allow(page)).toBeDisabled()
  await page.getByLabel('Authenticator code').fill('000000')
  await allow(page).click()

  await expect(page.getByRole('alert')).toHaveText('That code is wrong or was already used.')
  await expect(page.getByLabel('Authenticator code')).toHaveValue('')
  await expect(allow(page)).toBeDisabled()
  expect(new URL(page.url()).pathname).toBe('/oauth/authorize')
  assertHermetic(api, errors)

  await page.getByRole('button', { name: 'Use a recovery code' }).click()
  await expect(page.getByLabel('Authenticator code')).toHaveCount(0)
  await page.getByLabel('Recovery code').fill(' ABCD-EFGH-JKLM ')
  await allow(page).click()

  await expect(page).toHaveURL(BACK)
  const granted = { ...REQUEST, decision: 'approved', project_id: 'p-checkout', scopes: ['project:read'] }
  expect(writes).toEqual([
    { line: `POST ${DECISION_API}`, body: { ...granted, mfa_code: '000000' } },
    { line: `POST ${DECISION_API}`, body: { ...granted, recovery_code: 'ABCD-EFGH-JKLM' } },
  ])
})

for (const [what, address] of [
  ['a script address', 'javascript:alert(document.domain)'],
  ['plain http on another machine', 'http://assistant.example/callback?code=x'],
  ['no address', null],
] as const) {
  test(`an answer with ${what} is not followed`, async ({ page }) => {
    page.on('dialog', () => { throw new Error('the answer was run as script') })
    const { api, errors } = await open(page, [
      [REVIEW_API, consent({ projects: [CONSENT.projects[0]] }), 'POST'],
      [DECISION_API, () => ({ redirect_to: address }), 'POST'],
    ])
    await allow(page).click()
    // Not a consent, not a redirect: the page's "could not load" state, with the request still in the address bar.
    await expect(page.getByTestId('data-unavailable')).toBeVisible()
    await expect(allow(page)).toHaveCount(0)
    expect(new URL(page.url()).pathname).toBe('/oauth/authorize')
    assertHermetic(api, errors)
  })
}

test('a request the API sends straight back (nothing to ask) leaves without showing a consent', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const world: ApiHandlers = [[REVIEW_API, () => ({ consent: null, redirect_to: DENIED }), 'POST']]
  // The page leaves before any heading settles, so open it without `ready`: seed, mock, go.
  const { seedSession, mockApi } = await import('../lib/production-pages')
  const { PROJECT_ID } = await import('../visual/production/fixtures')
  await seedSession(page, { theme: 'signal', user: USER, projectId: PROJECT_ID })
  const api = await mockApi(page, USER, world)
  await assistantSite(page)
  await page.goto(PATH)
  await expect(page).toHaveURL(DENIED)
  expect(api.seen.filter((line) => line.includes('/decision'))).toEqual([])
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('a deployment with assistants turned off says so', async ({ page }) => {
  const { api, errors } = await open(
    page, [[REVIEW_API, () => respond(404, { detail: 'Not Found' }), 'POST']],
    (p) => p.getByRole('heading', { name: 'Connecting assistants is turned off' }),
  )
  await expect(page.getByRole('alert')).toContainText('An administrator can turn it on.')
  await expect(allow(page)).toHaveCount(0)
  assertHermetic(api, errors)
})

test('a request the API refuses is a dead end in its words, with no retry and no way to allow it', async ({ page }) => {
  const { api, errors } = await open(
    page, [[REVIEW_API, () => respond(400, { detail: 'This address is not one the assistant registered.' }), 'POST']],
    (p) => p.getByRole('heading', { name: 'This assistant cannot be connected' }),
  )
  await expect(page.getByRole('alert')).toContainText('This address is not one the assistant registered.')
  await expect(page.getByRole('button', { name: /retry|try again/i })).toHaveCount(0)
  await expect(allow(page)).toHaveCount(0)
  assertHermetic(api, errors)
})

test('a server error can be retried, and the retry shows the consent', async ({ page }) => {
  const writes: Write[] = []
  let recovered = false
  const { api, errors } = await open(
    page,
    [[REVIEW_API, recording(writes, () => (recovered ? consent()() : respond(503, { detail: 'unavailable' }))), 'POST']],
    (p) => p.getByTestId('data-unavailable'),
  )
  await expect(heading(page)).toHaveCount(0)
  await expect(allow(page)).toHaveCount(0)
  const before = writes.length

  recovered = true
  await page.getByRole('button', { name: 'Retry' }).click()

  await expect(heading(page)).toBeVisible()
  expect(writes.length, 'Retry asked the server again').toBeGreaterThan(before)
  for (const review of writes) expect(review.body).toEqual(REQUEST)
  assertHermetic(api, errors)
})

for (const [what, search] of [
  ['no client', `?${new URLSearchParams({ redirect_uri: REQUEST.redirect_uri })}`],
  ['a parameter sent twice', `${SEARCH}&redirect_uri=${encodeURIComponent('https://evil.example/cb')}`],
] as const) {
  test(`an address with ${what} is not a request: nothing is asked of the server`, async ({ page }) => {
    const { api, errors } = await openRollout(page, `/oauth/authorize${search}`, {
      handlers: [], ready: (p) => p.getByRole('heading', { name: 'Nothing to approve here' }),
    })
    expect(api.seen.filter((line) => line.includes('/oauth/'))).toEqual([])
    assertHermetic(api, errors)
  })
}

test('"Use another account" signs out on the server and asks for a sign-in', async ({ page }) => {
  const writes: Write[] = []
  const { api, errors } = await open(page, [
    [REVIEW_API, consent(), 'POST'],
    ['/api/v1/auth/logout', recording(writes, () => respond(204)), 'POST'],
    ...SIGN_IN_PAGE,
  ])
  await page.getByRole('button', { name: 'Use another account' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Sign in to TestLookup' })).toBeVisible()
  expect(writes.map((write) => write.line)).toEqual(['POST /api/v1/auth/logout'])
  assertHermetic(api, errors)
})

test('signed out: the person signs in first and comes back to the same request', async ({ page }) => {
  const writes: Write[] = []
  const { api, errors } = await openSignedOut(page, PATH, [
    ...SIGN_IN_PAGE,
    ['/api/v1/auth/login', () => TOKENS, 'POST'],
    [REVIEW_API, recording(writes, consent()), 'POST'],
  ], USER)
  await expect(page).toHaveURL(/\/login$/)
  expect(writes, 'the request was reviewed for nobody').toEqual([])

  await page.getByLabel('Email or Username').fill('qa_lead')
  await page.getByLabel('Password').fill('correct horse battery staple')
  await page.getByRole('button', { name: 'Log In' }).click()

  await expect(heading(page)).toBeVisible()
  expect(page.url().endsWith(PATH), `came back to ${page.url()}`).toBe(true)
  expect(writes.length).toBeGreaterThanOrEqual(1)
  expect(writes[0]).toEqual({ line: `POST ${REVIEW_API}`, body: REQUEST })
  assertHermetic(api, errors)
})
