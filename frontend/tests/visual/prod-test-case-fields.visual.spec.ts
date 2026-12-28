/**
 * TM-6 custom fields and case templates, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `case-fields-page`: Settings › Test case fields, with a removed field and the templates;
 *  - `case-field-remove`: the question before a field that is used is removed;
 *  - `case-field-form` / `case-template-form`: the two forms;
 *  - `tm-case-create-template`: New Test Case filled in from a template;
 *  - `tm-field-filter` / `tm-field-filter-chips`: the list's filter by two fields, and a third one being chosen;
 *  - `tm-case-fields`: one test case with its values.
 *
 * Fixtures: `caseFieldsWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { opened } from '../lib/inPage'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion, type Theme } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { caseFieldsWorld, PRIYA } from './production/fixtures-case-fields'
import { tmCaseId } from './production/fixtures-in-page-b'
import { LIBRARY_USERS } from './production/fixtures-test-library'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_case_custom_fields: true }
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

async function open(page: Page, theme: Theme, path: string, title: string) {
  const world = caseFieldsWorld()
  const ready = (p: Page) => p.getByRole('heading', { name: title, level: 1 })
  const { api, errors } = await openRollout(page, path, { theme, handlers: world.handlers, ready, user: LIBRARY_USERS.QA_LEAD, flags: ON })
  const shot = async (name: string, selector: string) => {
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, name, theme, page.locator(selector))
  }
  return { api, errors, shot }
}

for (const theme of THEMES) {
  test(`the fields and templates of a project, and their forms — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme, '/settings/test-case-fields', 'Test case fields')
    await expect(page.locator('[data-case-field-row]')).toHaveCount(5)
    await expect(page.locator('[data-case-template-row]')).toHaveCount(2)
    await shot('case-fields-page', '[data-test-case-fields]')

    await page.getByRole('button', { name: 'Remove Browser' }).click()
    await shot('case-field-remove', '[data-testid="case-fields-panel"]')
    await page.getByRole('button', { name: 'Edit Platforms' }).click()
    await expect(page.getByTestId('case-field-form')).toBeVisible()
    await shot('case-field-form', '[data-testid="case-field-form"]')
    await page.getByTestId('case-field-form').getByRole('button', { name: 'Cancel' }).click()
    await page.getByRole('button', { name: 'Edit API check' }).click()
    await expect(page.getByTestId('case-template-form')).toBeVisible()
    await shot('case-template-form', '[data-testid="case-template-form"]')
    assertHermetic(api, errors)
  })

  test(`a new test case from a template — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme, '/test-management', 'Test Case Management')
    await page.getByRole('button', { name: 'New test case from catalog toolbar' }).click()
    const form = opened(page, 'New Test Case')
    await form.getByLabel('Title *').fill('Refund answers in time')
    await form.getByLabel('Template').selectOption({ label: 'API check' })
    await form.getByLabel('Signed off by').selectOption(PRIYA)
    await shot('tm-case-create-template', '[data-in-page="form"]')
    assertHermetic(api, errors)
  })

  test(`the list filtered by fields, and a test case with its values — ${theme}`, async ({ page }) => {
    const { api, errors, shot } = await open(page, theme, '/test-management?field=browser:Chrome&field=load_time:1..5', 'Test Case Management')
    await expect(page.locator('[data-primary] tbody tr[data-case-row]')).toHaveCount(1)
    await page.locator('[data-case-filter="fields"]').click()
    await page.getByRole('group', { name: 'Filter by custom field' }).getByLabel('Field', { exact: true }).selectOption('platforms')
    await shot('tm-field-filter', '[data-field-filter]')
    await shot('tm-field-filter-chips', '[data-cases-filter-note]')
    await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(0)}"]`).click()
    await expect(page.locator('[data-case-field="browser"]')).toBeVisible()
    await shot('tm-case-fields', '[data-case-panel]')
    assertHermetic(api, errors)
  })
}
