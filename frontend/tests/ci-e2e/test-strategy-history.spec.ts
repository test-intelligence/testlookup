/**
 * TM-3 V2 "strategy history", V5 "requirement links in case versions" and V6 "version labels and comparing any two
 * versions", hermetic, 1440 × 900:
 *
 *  - More › Strategy: the header names the version, its label and who approved which version, and says that the text has
 *    changed since. History is read only when it opens: newest first, what changed entry by entry, the approved version
 *    marked. `Restore this version` asks IN the card; Restore → exactly `POST …/restore`
 *    `{ version: 1, expected_version: 4 }` → `Restored v1 as v5`; the text on the page is v1's, the status and the
 *    approval record stay.
 *  - A status change sends the version on the page: `PUT …/strategies/{id}` `{ status, expected_version }`. On a strategy
 *    that has moved on (409) the page says so and reads it again.
 *  - A case's History: the requirements linked and unlinked per version, the label of a version, `Add label` →
 *    `PUT …/history/2/label` `{ label }` once, a label someone else set first (409, in words), and `Compare two
 *    versions` for any two of them, with no request.
 *  - A VIEWER reads all of it and is offered nothing that changes anything.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `strategyHistoryWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { USER } from '../visual/production/fixtures'
import { tmCaseId, tmCaseTitle } from '../visual/production/fixtures-in-page-b'
import { HISTORY_CASE, VIEWER } from '../visual/production/fixtures-test-case-editing'
import {
  CASE_HISTORY_API,
  LABEL_TAKEN,
  STRATEGIES_API,
  STRATEGY_API,
  strategyHistoryWorld,
  type StrategyHistoryOptions,
} from '../visual/production/fixtures-strategy-history'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const V2 = { test_case_lifecycle_v2: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const card = (p: Page, n: number) => p.locator(`[data-strategy-history-version="${n}"]`)
const caseCard = (p: Page, n: number) => p.locator(`[data-case-panel] [data-history-version="${n}"]`)

async function open(page: Page, path: string, options: StrategyHistoryOptions = {}) {
  watchNativeDialogs(page)
  const world = strategyHistoryWorld(options)
  const opened_ = await openRollout(page, path, { handlers: world.handlers, ready: tmReady, user: options.user ?? USER, flags: V2 })
  return { world, ...opened_ }
}

async function openCaseHistory(page: Page) {
  await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(HISTORY_CASE)}"]:not([data-in-page-row])`).click()
  await expect(page.locator('[data-case-panel]').getByRole('heading', { name: tmCaseTitle(HISTORY_CASE) })).toBeVisible()
  await page.locator('[data-case-panel]').getByRole('button', { name: 'History', exact: true }).click()
  await expect(page.locator('[data-case-panel] [data-history-version]')).toHaveCount(3)
}

test('TM-3 V2 the header, the history, and Restore → ONE restore POST; the status and the approval stay', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management?tab=strategy')
  await expect(page.getByTestId('strategy-version')).toHaveText('Version 4')
  await expect(page.getByTestId('strategy-label')).toHaveText('Label 2026 H2')
  await expect(page.getByTestId('strategy-approval')).toHaveText(new RegExp(`^Version 3 approved by ${USER.full_name} on .+ · The text has changed since$`))
  await networkQuiet(page, api)
  expect(requestsTo(api, `${STRATEGY_API}/history`), 'the history is read only when it opens').toEqual([])

  await page.getByRole('button', { name: 'History', exact: true }).click()
  const cards = page.locator('[data-strategy-history-version]')
  await expect(cards).toHaveCount(4)
  expect(await cards.evaluateAll((els) => els.map((el) => el.getAttribute('data-strategy-history-version')))).toEqual(['4', '3', '2', '1'])
  await expect(card(page, 4)).toContainText('v4 — edited')
  await expect(card(page, 4)).toContainText('Agreed with the payments team')
  await expect(card(page, 4).getByTestId('strategy-history-changes-v4').locator('li')).toHaveText(['Exit criteria, added: Refunds tested on staging'])
  await expect(card(page, 3)).toContainText('v3 — approved')
  await expect(page.getByText('Approved version', { exact: true })).toHaveCount(1)
  await expect(card(page, 3)).toContainText('Approved version')
  await expect(card(page, 2).getByTestId('strategy-history-changes-v2').locator('li')).toHaveText([
    'Status: Draft → Review',
    'In scope:Web checkout.Web checkout, refunds and the saved basket.',
    'Exit criteria, removed: All smoke tests pass',
  ])
  await expect(card(page, 1).locator('[data-history-source]')).toHaveText('AI')
  await card(page, 1).getByRole('button', { name: 'Show the text' }).click()
  await expect(card(page, 1).locator('[data-strategy-version-document]')).toContainText('All smoke tests pass')

  await card(page, 1).getByRole('button', { name: 'Restore this version' }).click()
  const confirm = card(page, 1).getByTestId('strategy-restore-confirm')
  await expect(confirm).toContainText('Restore the text of v1 as a new version? The status stays Approved and the label stays 2026 H2.')
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  expect(world.writes, 'Cancel sends nothing').toEqual([])
  await card(page, 1).getByRole('button', { name: 'Restore this version' }).click()
  await confirm.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(page.getByText('Restored v1 as v5', { exact: true })).toBeVisible()
  await networkQuiet(page, api)
  expect(world.writes).toEqual([{ line: `POST ${STRATEGY_API}/restore`, body: { version: 1, expected_version: 4 } }])
  await expect(card(page, 5)).toContainText('v5 — restored')
  await expect(page.getByTestId('strategy-version')).toHaveText('Version 5')
  await expect(page.getByRole('combobox', { name: 'Strategy status' })).toHaveValue('approved')
  await expect(page.getByTestId('strategy-approval')).toContainText('Version 3 approved by')
  await page.getByRole('button', { name: 'Back to strategy' }).click()
  await page.getByRole('button', { name: 'Entry / Exit Criteria' }).click()
  await expect(page.getByText('All smoke tests pass', { exact: true })).toBeVisible()
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-3 V2 approving sends the version on the page, and the header names the approved version', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management?tab=strategy')
  const status = page.getByRole('combobox', { name: 'Strategy status' })
  await status.selectOption('review')
  await expect(page.getByTestId('strategy-version')).toHaveText('Version 5')
  await status.selectOption('approved')
  await expect(page.getByTestId('strategy-approval')).toContainText(`Version 6 approved by ${USER.full_name}`)
  await expect(page.getByTestId('strategy-approval')).not.toContainText('changed since')
  await networkQuiet(page, api)
  expect(world.writes).toEqual([
    { line: `PUT ${STRATEGY_API}`, body: { status: 'review', expected_version: 4 } },
    { line: `PUT ${STRATEGY_API}`, body: { status: 'approved', expected_version: 5 } },
  ])
  assertHermetic(api, errors)
})

test('TM-3 V2 a strategy that moved on: the approval is refused in words and the strategy is read again; so is a restore', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management?tab=strategy', { staleStrategy: true })
  const status = page.getByRole('combobox', { name: 'Strategy status' })
  await expect(status).toHaveValue('approved')
  await networkQuiet(page, api)
  const reads = requestsTo(api, STRATEGIES_API).length
  await status.selectOption('draft')
  await expect(page.getByText('This strategy changed since you opened it. It has been reloaded: check it, then set the status again.')).toBeVisible()
  await expect(status, 'the stored status').toHaveValue('approved')
  await expect.poll(() => requestsTo(api, STRATEGIES_API).length, 'the strategy is read again').toBeGreaterThan(reads)

  await page.getByRole('button', { name: 'History', exact: true }).click()
  await card(page, 1).getByRole('button', { name: 'Restore this version' }).click()
  await card(page, 1).getByTestId('strategy-restore-confirm').getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(card(page, 1).getByRole('alert')).toContainText('This strategy changed since you opened it.')
  await expect(card(page, 1).getByRole('button', { name: 'Reload' })).toBeVisible()
  await expect(page.getByText('Request failed', { exact: false }), 'never a bare status line').toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-3 V5 / V6 a case: requirements per version, Add label → ONE label PUT, and any two versions compared', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management')
  await openCaseHistory(page)
  await expect(caseCard(page, 3).locator('[data-version-label]')).toHaveText('release 2.4')
  await expect(caseCard(page, 3).getByRole('button', { name: /^Add label/ }), 'a label is set once').toHaveCount(0)
  await expect(caseCard(page, 3).getByTestId('history-changes-v3').locator('li').filter({ hasText: 'Requirement' })).toHaveText([
    'Requirement SHOP-41: verifies → partly verifies', 'Requirement SHOP-57 linked: verifies',
  ])
  await expect(caseCard(page, 2).getByTestId('history-changes-v2').locator('li').filter({ hasText: 'Requirement' })).toHaveText(['Requirement SHOP-41 linked: verifies'])

  await caseCard(page, 2).getByRole('button', { name: 'Add label to v2' }).click()
  const form = caseCard(page, 2).locator('[data-version-label-form]')
  await expect(form).toContainText('A label is set once and cannot be changed later.')
  await form.getByLabel('Label for v2').fill(' release 2.3 ')
  await form.getByRole('button', { name: 'Save label' }).click()
  await expect(caseCard(page, 2).locator('[data-version-label]')).toHaveText('release 2.3')
  await expect(form).toHaveCount(0)
  expect(world.writes).toEqual([{ line: `PUT ${CASE_HISTORY_API}/2/label`, body: { label: 'release 2.3' } }])

  await networkQuiet(page, api)
  const reads = requestsTo(api, CASE_HISTORY_API).length
  await page.getByRole('button', { name: 'Compare two versions' }).click()
  const compare = page.locator('[data-version-compare]')
  await expect(compare.getByLabel('From')).toHaveValue('1')
  await expect(compare.getByLabel('To')).toHaveValue('3')
  await expect(compare.getByTestId('version-compare-changes').locator('li').filter({ hasText: 'Requirement' })).toHaveText([
    'Requirement SHOP-41 linked: partly verifies', 'Requirement SHOP-57 linked: verifies',
  ])
  await compare.getByLabel('From').selectOption({ label: 'v2 (release 2.3)' })
  await expect(compare.getByTestId('version-compare-changes').locator('li')).toHaveText([
    'Requirement SHOP-41: verifies → partly verifies', 'Requirement SHOP-57 linked: verifies',
    'Priority: critical → high', 'Tags: cart → cart, regression',
  ])
  await networkQuiet(page, api)
  expect(requestsTo(api, CASE_HISTORY_API).length, 'the comparison asks the server nothing').toBe(reads)
  expect(requestsTo(api, new RegExp('/diff$'))).toEqual([])
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-3 V6 a version someone else named first: their label and the reason, in words', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management', { labelTaken: true })
  await openCaseHistory(page)
  await caseCard(page, 2).getByRole('button', { name: 'Add label to v2' }).click()
  await caseCard(page, 2).getByLabel('Label for v2').fill('release 2.5')
  await caseCard(page, 2).getByRole('button', { name: 'Save label' }).click()
  await expect(caseCard(page, 2)).toContainText('release 2.3')
  await expect(page.getByText(LABEL_TAKEN), 'the reason stays on the page').toBeVisible()
  await expect(page.getByText('Request failed', { exact: false })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-3 a VIEWER reads the strategy history, the labels and the comparison, and is offered no change', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management?tab=strategy', { user: VIEWER })
  await expect(page.getByTestId('strategy-approval')).toContainText('Version 3 approved by')
  await page.getByRole('button', { name: 'History', exact: true }).click()
  await expect(page.locator('[data-strategy-history-version]')).toHaveCount(4)
  await expect(page.getByRole('button', { name: 'Restore this version' })).toHaveCount(0)
  await page.getByRole('tab', { name: /^Cases/ }).click()
  await openCaseHistory(page)
  await expect(caseCard(page, 3).locator('[data-version-label]')).toHaveText('release 2.4')
  await expect(page.getByRole('button', { name: /^Add label/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Compare two versions' })).toBeVisible()
  expect(world.writes).toEqual([])
  assertHermetic(api, errors)
})
