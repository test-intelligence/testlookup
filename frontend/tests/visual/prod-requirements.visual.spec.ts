/**
 * TM-7 requirements, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-requirements-list`: a requirement of every state, with what Jira says about them;
 *  - `tm-requirements-grid`: the same against their test cases;
 *  - `tm-requirement-detail`: a failed one, with its test cases and their results, asked about before it is retired;
 *  - `tm-requirement-form`: a new one;
 *  - `tm-requirement-lookup`: where keys are looked up, with the trackers that are not connected;
 *  - `tm-requirements-retired`: the retired ones, one asked about before it is deleted.
 *
 * Fixtures: `requirementsWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { USER } from './production/fixtures'
import { requirementsWorld } from './production/fixtures-requirements'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_baselines: true, test_plan_runs: true, test_case_requirement_traceability: true }
const LEAD = { ...USER, role: 'QA_LEAD' }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

for (const theme of THEMES) {
  test(`the requirements as a list and as a grid, one of them, the forms and the retired ones — ${theme}`, async ({ page }) => {
    const world = requirementsWorld({ jira: true, user: LEAD })
    const { api, errors } = await openRollout(page, '/test-management?tab=requirements', { theme, handlers: world.handlers, ready: tmReady, user: LEAD, flags: ON })
    const shot = async (name: string, selector: string) => {
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, name, theme, page.locator(selector))
    }
    await expect(page.locator('[data-requirement-row]')).toHaveCount(8)
    await shot('tm-requirements-list', '[data-requirements]')

    await page.getByRole('button', { name: 'Grid', exact: true }).click()
    await shot('tm-requirements-grid', '[data-requirement-grid]')
    await page.getByRole('button', { name: 'List', exact: true }).click()

    await page.getByRole('button', { name: 'Change', exact: true }).click()
    await shot('tm-requirement-lookup', '[data-requirement-lookup-form]')
    await page.getByRole('button', { name: 'Cancel' }).click()

    await page.getByRole('button', { name: 'SHOP-42', exact: true }).click()
    await expect(page.locator('[data-requirement-case]')).toHaveCount(3)
    await page.getByRole('button', { name: 'Retire', exact: true }).click()
    await shot('tm-requirement-detail', '[data-requirement-detail]')
    await page.getByRole('button', { name: 'All requirements' }).click()

    await page.getByRole('button', { name: 'Add requirement' }).click()
    await page.getByLabel('Key *').fill('SHOP-61')
    await page.getByRole('textbox', { name: 'Title' }).fill('A gift card pays a part of an order')
    await shot('tm-requirement-form', '[data-requirement-form]')
    await page.getByRole('button', { name: 'Cancel' }).click()

    await page.getByRole('button', { name: 'Retired', exact: true }).click()
    await page.locator('[data-retired-requirement="SHOP-12"]').getByRole('button', { name: 'Delete' }).click()
    await shot('tm-requirements-retired', '[data-requirements-retired]')
    assertHermetic(api, errors)
  })
}
