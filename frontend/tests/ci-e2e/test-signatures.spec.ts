/**
 * TM-4 A5 "electronic signatures", hermetic, 1440 × 900, in a project that requires them:
 *
 *  - A test case: the approval asks what the signature means and for the password, and stays disabled without them. A
 *    wrong password is said in the server's sentence, the password field is empty again, the reason is kept and nothing
 *    is saved; the right one → ONE `POST …/transition` with the signature, and History lists it.
 *  - Closing a run names the results that are signed. A result that was recorded meanwhile refuses the close in the
 *    form; the numbers are read again, and the second try closes the run.
 *  - A strategy: choosing Approved asks for the signature first and saves nothing before it; another status does not ask.
 *  - Off for the project, an approval and a close read as before and send no signature.
 *  - A VIEWER reads the signatures and is offered nothing to sign. One whose content was changed says so.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `signaturesWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import type { ApiHandlers } from '../lib/production-pages'
import { expectNoOverlay, opened, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { USER } from '../visual/production/fixtures'
import { tmCaseId, tmCaseTitle } from '../visual/production/fixtures-in-page-b'
import { PLAN_RUN_API, planRunsWorld, RUN_2 } from '../visual/production/fixtures-plan-runs'
import { signature, signaturesWorld, NOT_CORRECT, RESULTS_CHANGED, RIGHT, WRONG, SIGNATURES } from '../visual/production/fixtures-signatures'
import { STRATEGY_API, STRATEGY_ID, strategyHistoryWorld } from '../visual/production/fixtures-strategy-history'
import { ACTIVE_CASE, OWN_CASE, testCaseEditingWorld, VIEWER, type FixtureUser } from '../visual/production/fixtures-test-case-editing'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_plan_runs: true }
const CASE_API = `/api/v1/test-management/cases/${tmCaseId(OWN_CASE)}`
const RUN_PAGE = `/test-management?tab=plans&planRun=${RUN_2}`
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const pane = (p: Page) => p.locator('[data-case-panel]')
const signed = (p: Page) => p.locator('[data-signatures] [data-signature]')
const closing = (p: Page) => p.getByTestId('plan-run-close')

async function open(page: Page, path: string, handlers: ApiHandlers, user: FixtureUser = USER) {
  watchNativeDialogs(page)
  return openRollout(page, path, { handlers, ready: tmReady, user, flags: ON })
}

async function askToApproveMine(page: Page) {
  await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(OWN_CASE)}"]:not([data-in-page-row])`).click()
  await expect(pane(page).getByRole('heading', { name: tmCaseTitle(OWN_CASE) })).toBeVisible()
  await pane(page).getByRole('button', { name: 'Request review', exact: true }).click()
  await pane(page).getByRole('button', { name: 'Approve my case…' }).click()
  const form = opened(page, 'Approve my case')
  await form.getByLabel('Reason').fill('Covered by the checkout walkthrough')
  return { form, send: form.getByRole('button', { name: 'Approve my case', exact: true }) }
}

test('TM-4 A5 an approval is signed: a wrong password saves nothing, the right one is listed in History', async ({ page }) => {
  const base = testCaseEditingWorld({ lifecycleV2: true })
  const world = signaturesWorld(base)
  const { api, errors } = await open(page, '/test-management', world.handlers)
  const { form, send } = await askToApproveMine(page)
  await expect(form).toContainText(`You are signing as ${USER.full_name}.`)
  await expect(send, 'a meaning and the password are asked for').toBeDisabled()
  await form.getByLabel('Meaning').selectOption({ label: 'Reviewed' })
  await expect(send).toBeDisabled()
  const password = form.getByLabel('Password', { exact: true })
  await expect(password).toHaveAttribute('type', 'password')
  await password.fill(WRONG)
  await send.click()

  await expect(page.getByText(NOT_CORRECT)).toBeVisible()
  await expect(password).toHaveValue('')
  await expect(form.getByLabel('Reason')).toHaveValue('Covered by the checkout walkthrough')
  await expect(form.getByLabel('Meaning')).toHaveValue('reviewed')
  expect(base.writes.map((write) => (write.body as { action: string }).action), 'nothing was approved').toEqual(['request_review'])

  await password.fill(RIGHT)
  await password.press('Enter')
  await expect(form).toHaveCount(0)
  await expect(page.getByText('Moved to Approved', { exact: true })).toBeVisible()
  expect(base.writes[1]).toEqual({
    line: `POST ${CASE_API}/transition`,
    body: {
      action: 'approve', reason: 'Covered by the checkout walkthrough', notes: 'Covered by the checkout walkthrough', expected_version: 2,
      signature: { meaning: 'reviewed', method: 'password', proof: RIGHT },
    },
  })
  await pane(page).getByRole('button', { name: 'History', exact: true }).click()
  await expect(signed(page)).toHaveCount(1)
  await expect(signed(page)).toContainText(`Reviewed by ${USER.full_name} · Approval of version 3`)
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  expect(world.sent, 'one wrong, one right').toHaveLength(2)
  assertHermetic(api, errors)
})

test('TM-4 A5 closing a run signs its results: one recorded meanwhile refuses it, and the second try closes', async ({ page }) => {
  const base = planRunsWorld()
  const world = signaturesWorld(base, { resultMeanwhile: true })
  const { api, errors } = await open(page, RUN_PAGE, world.handlers)
  await page.getByRole('button', { name: 'Close run' }).click()
  await expect(closing(page).locator('[data-plan-run-sign-off]')).toHaveText('You are signing: 3 of 4 run: 1 passed, 1 failed, 1 blocked')
  const send = closing(page).getByRole('button', { name: 'Sign and close run' })
  await expect(send).toBeDisabled()
  await closing(page).getByLabel('Meaning').selectOption({ label: 'Verified' })
  await closing(page).getByLabel('Password', { exact: true }).fill(RIGHT)
  await send.click()
  await expect(closing(page).getByRole('alert')).toHaveText(RESULTS_CHANGED)
  expect(base.writes, 'the run is still open').toEqual([])
  await expect(send, 'the password is typed again').toBeDisabled()
  await expect(closing(page).getByLabel('Password', { exact: true })).toBeEnabled()

  await closing(page).getByLabel('Password', { exact: true }).fill(RIGHT)
  await send.click()
  await expect(closing(page)).toHaveCount(0)
  await expect(signed(page)).toContainText(`Verified by ${USER.full_name} · Close`)
  expect(base.writes).toEqual([{
    line: `POST ${PLAN_RUN_API}/${RUN_2}/close`,
    body: { expected_digest: 'b2'.repeat(32), signature: { meaning: 'verified', method: 'password', proof: RIGHT } },
  }])
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-4 A5 a strategy: Approved asks for the signature first, another status does not', async ({ page }) => {
  const base = strategyHistoryWorld()
  const world = signaturesWorld(base)
  const { api, errors } = await open(page, '/test-management?tab=strategy', world.handlers)
  const status = page.getByRole('combobox', { name: 'Strategy status' })
  await status.selectOption('review')
  await expect(status).toHaveValue('review')
  await expect(page.getByTestId('strategy-version')).toHaveText('Version 5')
  expect(base.writes, 'saved without a signature').toHaveLength(1)

  await status.selectOption('approved')
  const form = page.locator('[data-strategy-approve]')
  await expect(form).toContainText('version 5?')
  await expect(status, 'nothing is saved yet').toHaveValue('review')
  await form.getByRole('button', { name: 'Cancel' }).click()
  await expect(form).toHaveCount(0)
  expect(base.writes).toHaveLength(1)

  await status.selectOption('approved')
  await form.getByLabel('Meaning').selectOption({ label: 'Approved' })
  await form.getByLabel('Password', { exact: true }).fill(RIGHT)
  await form.getByRole('button', { name: 'Sign and approve' }).click()
  await expect(status).toHaveValue('approved')
  await expect(signed(page)).toContainText(`Approved by ${USER.full_name} · Approval of version 6`)
  expect(base.writes[1]).toEqual({
    line: `PUT ${STRATEGY_API}`,
    body: { status: 'approved', expected_version: 5, signature: { meaning: 'approved', method: 'password', proof: RIGHT } },
  })
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-4 A5 off for the project: an approval and a close ask for nothing', async ({ page }) => {
  const cases = testCaseEditingWorld({ lifecycleV2: true })
  const first = await open(page, '/test-management', signaturesWorld(cases, { off: true }).handlers)
  const { form, send } = await askToApproveMine(page)
  await expect(form.locator('[data-signature-fields]')).toHaveCount(0)
  await send.click()
  await expect(page.getByText('Moved to Approved', { exact: true })).toBeVisible()
  expect(cases.writes[1].body).not.toHaveProperty('signature')
  await networkQuiet(page, first.api)
  expect(requestsTo(first.api, '/api/v1/auth/mfa/status'), 'nobody has to sign').toEqual([])
  assertHermetic(first.api, first.errors)
})

test('TM-4 A5 a viewer reads the signatures, a changed one says so, and is offered nothing to sign', async ({ page }) => {
  const world = signaturesWorld(planRunsWorld({ user: VIEWER }), {
    user: VIEWER,
    signed: { [RUN_2]: [
      signature({ action: 'close', meaning: 'approved', signer_name: 'Lena Lead', content_matches: false }),
      signature({ action: 'close', meaning: 'verified', signer_name: 'Lena Lead', content_matches: null }),
    ] },
  })
  const { api, errors } = await open(page, RUN_PAGE, world.handlers, VIEWER)
  await expect(signed(page)).toHaveCount(2)
  await expect(signed(page).nth(0)).toContainText('What was signed is not what is stored now.')
  await expect(signed(page).nth(1)).toContainText('The run was reopened after this signature.')
  await expect(page.getByRole('button', { name: 'Close run' })).toHaveCount(0)
  await networkQuiet(page, api)
  expect(requestsTo(api, SIGNATURES)).toHaveLength(1)
  expect(requestsTo(api, /\/sign-off$/), 'only the form reads what would be signed').toEqual([])
  assertHermetic(api, errors)
})
