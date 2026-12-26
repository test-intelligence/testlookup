/**
 * TM-3 V2 / V5 / V6 baselines, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-strategy-header`: the header card: version, label, who approved which version, and that the text has changed;
 *  - `tm-strategy-history`: the four versions newest first, entries added and removed, the approved version marked;
 *  - `tm-strategy-restore-confirm`: v1's card with its text shown and the question Restore asks;
 *  - `tm-case-versions`: a case's History with a labelled version, the Add label form open, the requirements changed per
 *    version, and two versions compared above the cards.
 *
 * Fixtures: `strategyHistoryWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { USER } from './production/fixtures'
import { tmCaseId } from './production/fixtures-in-page-b'
import { HISTORY_CASE } from './production/fixtures-test-case-editing'
import { strategyHistoryWorld } from './production/fixtures-strategy-history'

test.use(PINNED_TALL)

const V2 = { test_case_lifecycle_v2: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

for (const theme of THEMES) {
  test(`a strategy's header, its history, and what Restore asks — ${theme}`, async ({ page }) => {
    const world = strategyHistoryWorld()
    const { api, errors } = await openRollout(page, '/test-management?tab=strategy', { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: V2 })
    await expect(page.getByTestId('strategy-approval')).toBeVisible()
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-strategy-header', theme, page.locator('.card').filter({ has: page.getByTestId('strategy-approval') }))

    await page.getByRole('button', { name: 'History', exact: true }).click()
    await expect(page.locator('[data-strategy-history-version]')).toHaveCount(4)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-strategy-history', theme, page.locator('[data-strategy-history]'))

    const oldest = page.locator('[data-strategy-history-version="1"]')
    await oldest.getByRole('button', { name: 'Show the text' }).click()
    await oldest.getByRole('button', { name: 'Restore this version' }).click()
    await expect(oldest.getByTestId('strategy-restore-confirm')).toBeVisible()
    await blur(page)
    await visualRegion(page, 'tm-strategy-restore-confirm', theme, oldest)
    assertHermetic(api, errors)
  })

  test(`a case's versions: a label, the Add label form, requirements, two versions compared — ${theme}`, async ({ page }) => {
    const world = strategyHistoryWorld()
    const { api, errors } = await openRollout(page, '/test-management', { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: V2 })
    await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(HISTORY_CASE)}"]:not([data-in-page-row])`).click()
    const pane = page.locator('[data-case-panel]')
    await pane.getByRole('button', { name: 'History', exact: true }).click()
    await expect(pane.locator('[data-history-version]')).toHaveCount(3)
    await pane.getByRole('button', { name: 'Compare two versions' }).click()
    await pane.getByRole('button', { name: 'Add label to v2' }).click()
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-case-versions', theme, pane.locator('[data-case-history]'))
    assertHermetic(api, errors)
  })
}
