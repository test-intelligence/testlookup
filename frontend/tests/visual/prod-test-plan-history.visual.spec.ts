/**
 * TM-3 V1 / V4 "plan history and version pinning" baselines, every theme, each region the in-page container itself,
 * blurred, at `PINNED_TALL` (1280 × 4000, nothing scrolled, as `visualRegion` requires):
 *
 *  - `tm-plan-pinned-steps`: a plan's items with the Pinned to column in its three states (pinned and behind with
 *    Update to latest, pinned and current, follows the case with Pin to) and the pinned version's steps open under
 *    its row;
 *  - `tm-plan-history`: the History view: four versions newest first, the field changes before → after, the cases a
 *    change named, the AI chip, and one version's test cases listed;
 *  - `tm-plan-restore-confirm`: one version's card with the question Restore asks before it changes anything.
 *
 * The CHANGED region `tm-plan-item-version` (the same table, the Ran against steps open) is shot, unedited, by
 * `prod-test-case-editing.visual.spec.ts`: a baseline's path is its region name alone, so a second spec shooting it
 * would be a second writer of the same file.
 *
 * Fixtures: `testPlanHistoryWorld()` (`production/fixtures-test-plan-history.ts`). Harness: `tests/lib/rollout.ts`
 * (fail closed, pinned clock). Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { textLines } from '../lib/inPageGeometry'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { USER } from './production/fixtures'
import { TM_PLAN_NAME, tmCaseTitle } from './production/fixtures-in-page-b'
import { ACTIVE_CASE } from './production/fixtures-test-case-editing'
import { testPlanHistoryWorld } from './production/fixtures-test-plan-history'

test.use(PINNED_TALL)

const V2 = { test_case_lifecycle_v2: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test cases', level: 1 })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
const itemsTable = (p: Page) => p.locator('table').filter({ has: p.getByRole('columnheader', { name: 'Pinned to' }) })
const card = (p: Page, n: number) => p.locator(`[data-plan-history-version="${n}"]`)

async function openPlan(page: Page, theme: (typeof THEMES)[number]) {
  const world = testPlanHistoryWorld()
  const opened_ = await openRollout(page, '/test-management?tab=plans', { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: V2 })
  await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
  await expect(itemsTable(page)).toBeVisible()
  return { world, ...opened_ }
}

async function openHistory(page: Page) {
  await page.locator('[data-plan-views]').getByRole('button', { name: /^History/ }).click()
  await expect(page.locator('[data-plan-history-version]')).toHaveCount(4)
}

for (const theme of THEMES) {
  test(`a plan's items with the version each is pinned to, the pinned steps open — ${theme}`, async ({ page }) => {
    const { api, errors } = await openPlan(page, theme)
    const row = itemsTable(page).locator('tbody > tr:not([data-in-page-row])')
      .filter({ has: page.getByRole('cell', { name: tmCaseTitle(ACTIVE_CASE), exact: true }) })
    await row.getByRole('button', { name: 'Pinned to v1' }).click()
    await expect(itemsTable(page).locator('[data-plan-item-steps-kind="pinned"] [data-plan-item-step]')).toHaveCount(2)
    await blur(page)
    await networkQuiet(page, api)
    // Each row's one action is drawn on one line ("Record / result" on two made every row taller on CI's font).
    const record = itemsTable(page).getByRole('button', { name: 'Record result', exact: true })
    await expect(record).toHaveCount(3)
    for (const button of await record.all()) expect(await textLines(button), 'Record result is one line').toBe(1)
    await visualRegion(page, 'tm-plan-pinned-steps', theme, itemsTable(page))
    assertHermetic(api, errors)
  })

  test(`a plan's history, one version's test cases listed — ${theme}`, async ({ page }) => {
    const { api, errors } = await openPlan(page, theme)
    await openHistory(page)
    await card(page, 2).getByRole('button', { name: 'Show test cases' }).click()
    await expect(card(page, 2).locator('[data-plan-version-item]')).toHaveCount(4)
    await blur(page)
    await networkQuiet(page, api)
    await visualRegion(page, 'tm-plan-history', theme, page.locator('[data-plan-history]'))
    assertHermetic(api, errors)
  })

  test(`what Restore asks before it changes the plan — ${theme}`, async ({ page }) => {
    const { world, api, errors } = await openPlan(page, theme)
    await openHistory(page)
    await card(page, 2).getByRole('button', { name: 'Restore this version' }).click()
    await expect(card(page, 2).getByTestId('plan-restore-confirm')).toBeVisible()
    await blur(page)
    await networkQuiet(page, api)
    await visualRegion(page, 'tm-plan-restore-confirm', theme, card(page, 2))
    expect(world.writes, 'the question changes nothing').toEqual([])
    assertHermetic(api, errors)
  })
}
