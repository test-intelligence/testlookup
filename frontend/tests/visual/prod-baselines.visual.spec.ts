/**
 * TM-3 V3 baselines, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-baselines-list`: two baselines newest first, the older one replaced;
 *  - `tm-baseline-create`: the form with the number of test cases it will freeze;
 *  - `tm-baseline-detail`: one baseline with a changed, a deprecated and a missing test case, a difference open;
 *  - `tm-baseline-compare`: what changed between the two, a difference open.
 *
 * Fixtures: `baselinesWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { USER } from './production/fixtures'
import { baselinesWorld } from './production/fixtures-baselines'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_baselines: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

for (const theme of THEMES) {
  test(`the baselines, the form, one of them and two compared — ${theme}`, async ({ page }) => {
    const world = baselinesWorld()
    const { api, errors } = await openRollout(page, '/test-management?tab=baselines', { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: ON })
    const shot = async (name: string, selector: string) => {
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, name, theme, page.locator(selector))
    }
    await expect(page.locator('[data-baseline-row]')).toHaveCount(2)
    await shot('tm-baselines-list', '[data-baselines]')

    await page.getByRole('button', { name: 'New baseline' }).click()
    await page.getByLabel('Name *').fill('Release 2.5')
    await expect(page.locator('[data-baseline-preview]')).toContainText('will be frozen')
    await shot('tm-baseline-create', '[data-baseline-form]')
    await page.getByRole('button', { name: 'Cancel' }).click()

    await page.getByRole('button', { name: 'Release 2.4', exact: true }).click()
    await page.getByRole('button', { name: 'Show changes' }).first().click()
    await expect(page.getByTestId('baseline-case-diff')).toBeVisible()
    await shot('tm-baseline-detail', '[data-baseline-detail]')

    await page.getByRole('button', { name: 'Compare', exact: true }).click()
    await page.getByRole('button', { name: 'Show changes' }).click()
    await expect(page.getByTestId('baseline-case-diff')).toBeVisible()
    await shot('tm-baseline-compare', '[data-baseline-compare]')
    assertHermetic(api, errors)
  })
}
