/**
 * TM-6 folders and clones, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-folders`: the tree beside the list, a folder chosen, what is below it open;
 *  - `tm-folder-delete`: the column asking before a folder with others in it is deleted;
 *  - `tm-folder-set-up`: what "Create from suites" is about to do;
 *  - `tm-case-cloned`: a cloned test case, with its folder and where it came from.
 *
 * Fixtures: `foldersWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { opened } from '../lib/inPage'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion, type Theme } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { tmCaseId, tmCaseTitle } from './production/fixtures-in-page-b'
import { foldersWorld, type FoldersOptions } from './production/fixtures-folders'
import { LIBRARY_USERS } from './production/fixtures-test-library'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_case_folders: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

async function open(page: Page, theme: Theme, options: FoldersOptions = {}) {
  const world = foldersWorld(options)
  const { api, errors } = await openRollout(page, '/test-management', { theme, handlers: world.handlers, ready: tmReady, user: LIBRARY_USERS.QA_ENGINEER, flags: ON })
  const shot = async (name: string, selector: string) => {
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, name, theme, page.locator(selector))
  }
  return { api, errors, shot }
}

for (const theme of THEMES) {
  test(`the folder tree beside the list, a deletion asked about, and a cloned test case — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme)
    await page.getByRole('button', { name: 'Open Accounts' }).click()
    await page.getByRole('button', { name: 'Open Checkout' }).click()
    await page.getByRole('button', { name: 'Open Payments' }).click()
    await page.locator('[data-folder-row="Checkout/Payments"]').click()
    await expect(page.locator('[data-primary] tbody tr[data-case-row]')).toHaveCount(3)
    await shot('tm-folders', '[data-with-folders]')

    await page.getByRole('button', { name: 'Delete Payments' }).click()
    await shot('tm-folder-delete', '[data-folder-tree]')
    await page.locator('[data-folder-form]').getByRole('button', { name: 'Cancel' }).click()

    await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(0)}"]`).click()
    await page.getByRole('button', { name: 'Clone' }).click()
    await expect(page.locator('[data-case-panel]').getByRole('heading', { name: `Copy of ${tmCaseTitle(0)}` })).toBeVisible()
    await expect(page.locator('[data-cloned-from]')).toBeVisible()
    await shot('tm-case-cloned', '[data-case-panel]')
    assertHermetic(api, errors)
  })

  test(`the report before folders are made from the suites — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme, { none: true })
    await page.getByRole('button', { name: 'Create from suites' }).click()
    await expect(opened(page, 'Create folders from what your test cases have').getByRole('row')).toHaveCount(3)
    await shot('tm-folder-set-up', '[data-folder-set-up]')
    assertHermetic(api, errors)
  })
}
