/**
 * TM-8 W2 "approve what an assistant proposes" (`/mcp-approvals/{id}`), hermetic, 1440 × 900:
 *
 *  - The page leads with the request as one sentence, names the project and the test case, says who asked and how
 *    long is left, and shows the values an edit replaces beside the proposed ones. The raw data is behind a toggle.
 *  - Approve needs a code. A wrong one is refused in the server's sentence and the proposal stays open; the right one →
 *    ONE more `POST …/decision`, and the page says to go back to the assistant.
 *  - Reject needs no code, and says that nothing was changed.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `approvalWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, openRollout } from '../lib/rollout'
import {
  APPROVAL_API, APPROVAL_ASKER, APPROVAL_ID, APPROVAL_SENTENCE, APPROVAL_TARGET, approvalWorld, RIGHT_CODE,
  WRONG_CODE_REFUSAL,
} from '../visual/production/fixtures-assistant-writes'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

async function open(page: Page) {
  const world = approvalWorld()
  const { api, errors } = await openRollout(page, `/mcp-approvals/${APPROVAL_ID}`, {
    handlers: world.handlers, ready: (p) => p.getByRole('heading', { name: APPROVAL_SENTENCE, level: 1 }),
  })
  return { world, api, errors }
}
const approve = (page: Page) => page.getByRole('button', { name: 'Approve', exact: true })
const changes = (page: Page) => page.locator('[data-approval-changes] tbody tr')

test('an edit shows what it changes, and is approved with a fresh code', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await expect(page.locator('[data-approval-project]')).toHaveText('Checkout')
  await expect(page.locator('[data-approval-target]')).toHaveText(APPROVAL_TARGET)
  await expect(page.locator('[data-approval-asker]')).toHaveText(APPROVAL_ASKER)
  await expect(page.getByRole('timer')).toContainText('Time left to approve: 4:32')
  await expect(changes(page).nth(1).locator('td')).toHaveText([
    'Title', 'Refund a card payment', 'Refund a card payment in full',
  ])
  // The raw data is there for whoever wants it, closed until asked for.
  await expect(page.locator('[data-approval-arguments]')).toHaveCount(0)
  await page.getByRole('button', { name: 'Show raw data' }).click()
  await expect(page.locator('[data-approval-current]')).toContainText('"title": "Refund a card payment"')
  await expect(page.locator('[data-approval-arguments]')).toContainText('"title": "Refund a card payment in full"')
  await page.getByRole('button', { name: 'Hide raw data' }).click()
  await expect(approve(page)).toBeDisabled()

  await page.getByLabel('Authenticator code').fill('000000')
  await approve(page).click()
  await expect(page.getByRole('alert')).toHaveText(WRONG_CODE_REFUSAL)
  await expect(approve(page)).toBeEnabled()

  await page.getByLabel('Authenticator code').fill(RIGHT_CODE)
  await approve(page).click()
  await expect(page.getByText('Approved. Return to your assistant and ask it to continue.')).toBeVisible()
  await expect(page.locator('[data-approval-outcome="approved"]')).toContainText('10 minutes from your approval')
  await expect(page.getByRole('timer')).toHaveCount(0)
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
  await expect(page.getByText('Rejected. Nothing was changed.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Reject' })).toHaveCount(0)
  expect(world.writes).toEqual([{ line: `POST ${APPROVAL_API}/decision`, body: { decision: 'rejected' } }])
  assertHermetic(api, errors)
})
