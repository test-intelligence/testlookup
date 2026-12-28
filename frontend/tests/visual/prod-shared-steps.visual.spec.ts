/**
 * TM-6 shared steps and files on a test case, every theme, each region the in-page container itself, blurred, at
 * `PINNED_TALL`:
 *
 *  - `shared-steps-list` / `shared-steps-detail`: the project's shared steps, and one of them with the test cases that
 *    have them, one version opened;
 *  - `shared-steps-form`: a change of them that makes a new version;
 *  - `tm-case-shared-steps`: a test case with shared steps at an older version, and its files, a picture opened;
 *  - `tm-case-edit-shared-steps`: the steps and the files in its form.
 *
 * Fixtures: `sharedStepsWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { opened } from '../lib/inPage'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion, type Theme } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { SHARED, sharedStepsWorld } from './production/fixtures-shared-steps'
import { LIBRARY_USERS, tmCaseId } from './production/fixtures-test-library'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_case_shared_steps: true, test_case_files: true }
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

async function open(page: Page, theme: Theme, path: string) {
  const world = sharedStepsWorld()
  const ready = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
  const { api, errors } = await openRollout(page, path, { theme, handlers: world.handlers, ready, user: LIBRARY_USERS.QA_LEAD, flags: ON })
  const shot = async (name: string, selector: string) => {
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, name, theme, page.locator(selector))
  }
  return { api, errors, shot }
}

for (const theme of THEMES) {
  test(`the shared steps of a project, one of them, and its form — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme, '/test-management?tab=shared-steps')
    await expect(page.locator('[data-shared-row]')).toHaveCount(3)
    await shot('shared-steps-list', '[data-shared-steps-tab]')

    await page.locator(`[data-shared-row="${SHARED.signIn}"]`).click()
    await expect(page.locator('[data-shared-case]')).toHaveCount(4)
    await page.locator('[data-shared-version="2"]').getByRole('button', { name: 'v2' }).click()
    await shot('shared-steps-detail', '[data-shared-steps-detail]')

    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await opened(page, 'Edit Sign in').getByRole('button', { name: 'Remove step 4' }).click()
    await shot('shared-steps-form', '[data-in-page="form"]')
    assertHermetic(api, errors)
  })

  test(`a test case with shared steps and files, and its form — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme, `/test-management?case=${tmCaseId(0)}`)
    const panel = page.locator('[data-case-panel]')
    await panel.getByRole('button', { name: 'cart-with-two-items.png', exact: true }).click()
    await expect(panel.getByRole('img', { name: 'cart-with-two-items.png' })).toBeVisible()
    await shot('tm-case-shared-steps', '[data-case-panel]')

    await panel.getByRole('button', { name: 'Edit', exact: true }).click()
    await expect(panel.locator('[data-edit-shared]')).toHaveCount(2)
    await shot('tm-case-edit-shared-steps', '[data-case-panel]')
    assertHermetic(api, errors)
  })
}
