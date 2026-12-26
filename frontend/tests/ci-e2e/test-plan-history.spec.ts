/**
 * TM-3 V1 "plan history and restore" and V4 "version pinning", hermetic, 1440 × 900:
 *
 *  - Plans › a plan › Test cases: the `Pinned to` column between Status and Ran against. `v1 · case now v2` with
 *    `Update to latest` for an item pinned to v1 of a case now at v2; the case's version alone for one that is
 *    current; `follows the case` with `Pin to v1` for an item from before pinning. The `v1` pin opens, under its row,
 *    `Steps to run (pinned v1)`: the steps v1 had, not the case's current ones. `Update to latest` → exactly
 *    `POST …/items/pin-latest` `{ item_ids: [<that item>] }` → the cell reads `v2`, the toast, and the plan is at v5.
 *  - Plans › a plan › History: nothing is read until the view opens; newest first; each card's change in words, who,
 *    the AI chip, the summary, the fields before → after and the cases a change named. `Show test cases` reads that
 *    version once. `Restore this version` reads the version and the plan's items, then asks IN the card what comes
 *    back (the first click sends no change); Cancel sends nothing; Restore → exactly `POST …/restore`
 *    `{ version: 2, expected_version: 4 }` → `Restored v2 as v5`, v5 `restored` at the top, the plan renamed back.
 *  - The refusals, as the person meets them: a stale restore (409) says the plan changed and offers Reload; a refused
 *    one (403) shows the server's sentence; a VIEWER reads the pins and the history and is offered no button that
 *    changes the plan.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `testPlanHistoryWorld()`
 * (`fixtures-test-plan-history.ts`, over `testCaseEditingWorld({ planItems: true })`).
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { USER } from '../visual/production/fixtures'
import { TM_PLAN_NAME, tmCaseTitle } from '../visual/production/fixtures-in-page-b'
import { ACTIVE_CASE, NOW_STEPS, OTHER_EDITOR, RAN_STEPS, VIEWER } from '../visual/production/fixtures-test-case-editing'
import {
  PLAN_HISTORY_API,
  PLAN_ITEMS_API,
  PLAN_NAME_V1,
  PLAN_PIN_API,
  PLAN_RESTORE_API,
  REMOVED_CASE,
  testPlanHistoryWorld,
  type TestPlanHistoryOptions,
} from '../visual/production/fixtures-test-plan-history'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const V2 = { test_case_lifecycle_v2: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const itemsTable = (p: Page) => p.locator('table').filter({ has: p.getByRole('columnheader', { name: 'Pinned to' }) })
const itemRow = (p: Page, i: number) => itemsTable(p).locator('tbody > tr:not([data-in-page-row])')
  .filter({ has: p.getByRole('cell', { name: tmCaseTitle(i), exact: true }) })
const views = (p: Page) => p.locator('[data-plan-views]')
const card = (p: Page, n: number) => p.locator(`[data-plan-history-version="${n}"]`)

async function open(page: Page, options: TestPlanHistoryOptions = {}, name = TM_PLAN_NAME) {
  const world = testPlanHistoryWorld(options)
  const opened_ = await openRollout(page, '/test-management?tab=plans', {
    handlers: world.handlers, ready: tmReady, user: options.user ?? USER, flags: V2,
  })
  await page.getByRole('heading', { name }).click()
  await expect(itemsTable(page)).toBeVisible()
  return { world, ...opened_ }
}

async function openHistory(page: Page) {
  await views(page).getByRole('button', { name: /^History/ }).click()
  await expect(page.locator('[data-plan-history-version]').first()).toBeVisible()
}

test('TM-3 V4 Pinned to: the three states, the pinned steps under the row, and Update to latest → ONE pin-latest POST', async ({ page }) => {
  watchNativeDialogs(page)
  const { world, api, errors } = await open(page)
  await expect(itemsTable(page).getByRole('columnheader')).toHaveText(['#', 'Test Case', 'Status', 'Pinned to', 'Ran against', 'Actions'])
  const pin = (i: number) => itemRow(page, i).getByRole('cell').nth(3)
  await expect(pin(ACTIVE_CASE), 'pinned to v1, the case at v2').toHaveText('v1 · case now v2Update to latest')
  await expect(pin(2), 'pinned to the version the case reads now: no button that moves it').toHaveText(/^v\d+$/)
  await expect(pin(6), 'from before pinning').toHaveText(/^follows the casePin to v\d+$/)
  // One pinned item is behind: Update all would say what the row's button says.
  await expect(page.locator('[data-plan-update-all]')).toHaveCount(0)

  // The steps a tester is to run: the pinned version's, not the case's current ones.
  await pin(ACTIVE_CASE).getByRole('button', { name: 'Pinned to v1' }).click()
  const below = itemRow(page, ACTIVE_CASE).locator('xpath=following-sibling::tr[1]')
  await expect(below.locator(':scope > td')).toHaveAttribute('colspan', '6')
  const steps = below.locator('[data-plan-item-steps="1"]')
  await expect(steps).toHaveAttribute('data-plan-item-steps-kind', 'pinned')
  await expect(steps).toContainText('Steps to run (pinned v1)')
  await expect(steps.locator('[data-plan-item-step]')).toHaveText(RAN_STEPS.map((s, i) => `#${i + 1} ${s.action}Expected: ${s.expected_result}`))
  await expect(steps, "not the case's current steps").not.toContainText(NOW_STEPS[1].action)
  await pin(ACTIVE_CASE).getByRole('button', { name: 'Pinned to v1' }).click()
  await expect(below.locator('[data-plan-item-steps]')).toHaveCount(0)
  await networkQuiet(page, api)
  expect(world.writes, 'reading the pins and the steps changes nothing').toEqual([])

  await pin(ACTIVE_CASE).getByRole('button', { name: 'Update to latest' }).click()
  await expect(page.getByText('Now on the latest version of its case', { exact: true })).toBeVisible()
  await expect(pin(ACTIVE_CASE)).toHaveText('v2')
  await networkQuiet(page, api)
  expect(world.writes).toEqual([{ line: `POST ${PLAN_PIN_API}`, body: { item_ids: [world.pinnedItemId] } }])
  await expect(views(page).getByRole('button', { name: /^History/ }), 'the plan is one version on').toHaveText('Historyv5')

  // The item from before pinning is pinned to what its case reads now, by its own button.
  await pin(6).getByRole('button', { name: /^Pin to v\d+$/ }).click()
  await expect(pin(6)).toHaveText(/^v\d+$/)
  await networkQuiet(page, api)
  expect(world.writes.slice(1)).toEqual([{ line: `POST ${PLAN_PIN_API}`, body: { item_ids: [world.unpinnedItemId] } }])
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-3 V1 History: read only when opened; each version in words; Show test cases; Restore v2 asks first, then ONE restore POST → v5', async ({ page }) => {
  watchNativeDialogs(page)
  const { world, api, errors } = await open(page)
  await networkQuiet(page, api)
  expect(requestsTo(api, PLAN_HISTORY_API), 'the history is read only with its view').toEqual([])
  await expect(views(page).getByRole('button')).toHaveText(['Test cases', 'Historyv4'])
  await openHistory(page)
  await expect(itemsTable(page), 'the history takes the place of the test cases').toHaveCount(0)

  const cards = page.locator('[data-plan-history-version]')
  expect(await cards.evaluateAll((els) => els.map((el) => el.getAttribute('data-plan-history-version'))), 'newest first').toEqual(['4', '3', '2', '1'])
  await expect(card(page, 4)).toContainText('v4 — test cases removed')
  await expect(card(page, 4)).toContainText(`by ${OTHER_EDITOR.name}`)
  await expect(card(page, 4)).toContainText('current')
  await expect(card(page, 4).locator('[data-plan-history-change="removed"]')).toHaveText(`Removed 1 test case: ${tmCaseTitle(REMOVED_CASE)} (v1)`)
  await expect(card(page, 4).getByRole('button', { name: 'Restore this version' }), 'no Restore on the current version').toHaveCount(0)

  await expect(card(page, 3)).toContainText('v3 — edited')
  await expect(card(page, 3)).toContainText('Scope widened after the audit')
  await expect(card(page, 3).getByTestId('plan-history-changes-v3').locator('li')).toHaveText([
    `Name: ${PLAN_NAME_V1} → ${TM_PLAN_NAME}`,
    'Status: Draft → Active',
  ])

  await expect(card(page, 2)).toContainText('v2 — test cases added')
  await expect(card(page, 2).locator('[data-history-source]')).toHaveText('AI')
  await expect(card(page, 2).locator('[data-plan-history-change="added"]')).toContainText('Added 4 test cases: ')
  await expect(card(page, 1)).toContainText('v1 — created')
  await expect(card(page, 1).locator('[data-history-changes]'), 'a creation changed nothing before it').toHaveCount(0)

  // The version's own test cases, read when asked for and once.
  await networkQuiet(page, api)
  expect(requestsTo(api, `${PLAN_HISTORY_API}/2`)).toEqual([])
  await card(page, 2).getByRole('button', { name: 'Show test cases' }).click()
  const listed = card(page, 2).locator('[data-plan-version-items="2"] [data-plan-version-item]')
  await expect(listed).toHaveCount(4)
  await expect(listed.first()).toHaveText(`#1 ${tmCaseTitle(ACTIVE_CASE)} · pinned v1`)
  await expect(listed.nth(2)).toHaveText(`#3 ${tmCaseTitle(6)} · follows the case`)
  await card(page, 2).getByRole('button', { name: 'Hide test cases' }).click()

  // Restore: the first click reads, then asks in the card; nothing is changed until Restore.
  await card(page, 2).getByRole('button', { name: 'Restore this version' }).click()
  const confirm = card(page, 2).getByTestId('plan-restore-confirm')
  await expect(confirm.locator('p > span')).toHaveText([
    "Restore v2 as a new version? The plan's name, description, objective, planned dates, owner and tags go back to v2; its status stays Active.",
    '1 test case is added.',
  ])
  await networkQuiet(page, api)
  expect(requestsTo(api, `${PLAN_HISTORY_API}/2`), 'the version was read once (Show test cases), not again').toHaveLength(1)
  expect(world.writes, 'the question sends no change').toEqual([])
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  await expect(confirm).toHaveCount(0)
  expect(world.writes, 'Cancel sends nothing').toEqual([])

  await card(page, 2).getByRole('button', { name: 'Restore this version' }).click()
  await card(page, 2).getByTestId('plan-restore-confirm').getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(page.getByText('Restored v2 as v5', { exact: true })).toBeVisible()
  await networkQuiet(page, api)
  expect(world.writes).toEqual([{ line: `POST ${PLAN_RESTORE_API}`, body: { version: 2, expected_version: 4 } }])
  await expect(card(page, 5)).toContainText('v5 — restored')
  await expect(card(page, 5)).toContainText('Restored from v2')
  await expect(card(page, 5)).toContainText('current')
  await expect(card(page, 4).getByRole('button', { name: 'Restore this version' }), 'v4 is now an older version').toBeVisible()
  await expect(page.getByRole('heading', { name: PLAN_NAME_V1 }), "the plan's name went back").toBeVisible()

  // Its test cases are v2's again.
  await views(page).getByRole('button', { name: 'Test cases' }).click()
  await expect(itemRow(page, REMOVED_CASE)).toBeVisible()
  await expect(itemsTable(page).locator('tbody > tr:not([data-in-page-row])')).toHaveCount(4)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-3 V1 a stale restore says the plan changed and offers Reload; a refused one shows the server sentence', async ({ page }) => {
  watchNativeDialogs(page)
  const { world, api, errors } = await open(page, { staleRestore: true })
  await openHistory(page)
  await card(page, 2).getByRole('button', { name: 'Restore this version' }).click()
  await card(page, 2).getByTestId('plan-restore-confirm').getByRole('button', { name: 'Restore', exact: true }).click()
  const alert = card(page, 2).getByRole('alert')
  await expect(alert).toContainText('This plan changed since you opened it.')
  await expect(card(page, 2).getByTestId('plan-restore-confirm')).toHaveCount(0)
  await expect(page.locator('[data-plan-history-version]'), 'nothing was restored').toHaveCount(4)
  expect(world.writes).toEqual([{ line: `POST ${PLAN_RESTORE_API}`, body: { version: 2, expected_version: 4 } }])
  const reads = requestsTo(api, PLAN_HISTORY_API).length
  await alert.getByRole('button', { name: 'Reload' }).click()
  await expect(alert).toHaveCount(0)
  await expect.poll(() => requestsTo(api, PLAN_HISTORY_API).length, 'Reload reads the history again').toBeGreaterThan(reads)
  await expect(page.getByText('Request failed', { exact: false }), 'never a bare status line').toHaveCount(0)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-3 V1 a restore the server refuses shows its sentence in the card', async ({ page }) => {
  watchNativeDialogs(page)
  const { api, errors } = await open(page, { restoreRefused: 'Requires TESTER or above' })
  await openHistory(page)
  await card(page, 2).getByRole('button', { name: 'Restore this version' }).click()
  await card(page, 2).getByTestId('plan-restore-confirm').getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(card(page, 2).getByRole('status')).toHaveText('Requires TESTER or above')
  await expect(page.getByText('Request failed', { exact: false })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-3 a VIEWER reads the pins and the history and is offered nothing that changes the plan', async ({ page }) => {
  watchNativeDialogs(page)
  const { world, api, errors } = await open(page, { user: VIEWER })
  await expect(itemRow(page, ACTIVE_CASE).getByRole('cell').nth(3)).toHaveText('v1 · case now v2')
  await expect(itemRow(page, 6).getByRole('cell').nth(3)).toHaveText('follows the case')
  await expect(page.getByRole('button', { name: 'Update to latest' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Pin to/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Link Suite', exact: true })).toHaveCount(0)
  // The pinned steps are a read: a viewer opens them.
  await itemRow(page, ACTIVE_CASE).getByRole('button', { name: 'Pinned to v1' }).click()
  await expect(page.locator('[data-plan-item-steps-kind="pinned"]')).toContainText('Steps to run (pinned v1)')

  await openHistory(page)
  await expect(page.locator('[data-plan-history-version]')).toHaveCount(4)
  await expect(page.getByRole('button', { name: 'Restore this version' })).toHaveCount(0)
  await card(page, 2).getByRole('button', { name: 'Show test cases' }).click()
  await expect(card(page, 2).locator('[data-plan-version-item]')).toHaveCount(4)
  await networkQuiet(page, api)
  expect(world.writes).toEqual([])
  expect(requestsTo(api, PLAN_ITEMS_API).length, 'the items were read').toBeGreaterThan(0)
  assertHermetic(api, errors)
})
