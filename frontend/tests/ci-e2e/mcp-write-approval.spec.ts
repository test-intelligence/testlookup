/**
 * TM-8 W2 "approve what an assistant proposes" (`/mcp-approvals/{id}`), hermetic, 1440 × 900:
 *
 *  - An edit names the test case it is about and shows the values it replaces beside the proposed ones.
 *  - Approve needs a code. A wrong one is refused in the server's sentence and the proposal stays open; the right one →
 *    ONE more `POST …/decision`, and the proposal cannot be decided again.
 *  - Reject needs no code.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `approvalWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, openRollout } from '../lib/rollout'
import {
  APPROVAL_API, APPROVAL_ID, APPROVAL_TARGET, approvalWorld, RIGHT_CODE, WRONG_CODE_REFUSAL,
} from '../visual/production/fixtures-assistant-writes'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

async function open(page: Page) {
  const world = approvalWorld()
  const { api, errors } = await openRollout(page, `/mcp-approvals/${APPROVAL_ID}`, {
    handlers: world.handlers, ready: (p) => p.getByRole('heading', { name: 'Edit a test case', level: 1 }),
  })
  return { world, api, errors }
}
const approve = (page: Page) => page.getByRole('button', { name: 'Approve this exact action' })

test('an edit shows what it changes, and is approved with a fresh code', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await expect(page.locator('[data-approval-target]')).toHaveText(APPROVAL_TARGET)
  await expect(page.locator('[data-approval-current]')).toContainText('"title": "Refund a card payment"')
  await expect(page.locator('[data-approval-arguments]')).toContainText('"title": "Refund a card payment in full"')
  await expect(approve(page)).toBeDisabled()

  await page.getByLabel('Authenticator code').fill('000000')
  await approve(page).click()
  await expect(page.getByRole('alert')).toHaveText(WRONG_CODE_REFUSAL)
  await expect(approve(page)).toBeEnabled()

  await page.getByLabel('Authenticator code').fill(RIGHT_CODE)
  await approve(page).click()
  await expect(page.getByText('This proposal is approved and cannot be decided again.')).toBeVisible()
  await expect(page.locator('[data-approval-current]')).toHaveCount(0)
  await expect(approve(page)).toHaveCount(0)
  expect(world.writes).toEqual([
    { line: `POST ${APPROVAL_API}/decision`, body: { decision: 'approved', code: '000000' } },
    { line: `POST ${APPROVAL_API}/decision`, body: { decision: 'approved', code: RIGHT_CODE } },
  ])
  assertHermetic(api, errors)
})

test('a proposal is rejected without a code', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await page.getByRole('button', { name: 'Reject' }).click()
  await expect(page.getByText('This proposal is rejected and cannot be decided again.')).toBeVisible()
  expect(world.writes).toEqual([{ line: `POST ${APPROVAL_API}/decision`, body: { decision: 'rejected' } }])
  assertHermetic(api, errors)
})
