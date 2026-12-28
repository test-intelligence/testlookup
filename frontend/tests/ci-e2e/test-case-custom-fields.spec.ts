/**
 * TM-6 L3 "custom fields" and L5 "case templates", hermetic, 1440 × 900:
 *
 *  - Off for the project: no Fields button, no Template list, and nothing is asked.
 *  - Settings › Test case fields: a QA lead adds a choice, changes the order, removes a field that is used (its values
 *    stay) and brings it back; a QA engineer changes the templates and only reads the fields; a tester reads both.
 *  - New Test Case starts from a template, says which required field is missing, and sends the values.
 *  - The list is filtered by a field: in the address, in chips, and in the exports. A link with a field the project no
 *    longer has is asked without it.
 *  - A test case shows its values; the edit sends the changed ones alone; the bulk bar sets one field on many.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `caseFieldsWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, opened, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, expectNoHorizontalOverflow, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import {
  CASE_FIELDS_API, CASE_TEMPLATES_API, caseFieldsWorld, CASES_BULK_API, NAME_REMOVED, NEW_CASE, PRIYA, type CaseFieldsOptions,
} from '../visual/production/fixtures-case-fields'
import { tmCaseId } from '../visual/production/fixtures-in-page-b'
import { CASES_API, EXPORT_V2_API, LIBRARY_USERS } from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_case_custom_fields: true }
const SETTINGS = '/settings/test-case-fields'
const heading = (name: string) => (p: Page) => p.getByRole('heading', { name, level: 1 })
const caseRows = (page: Page) => page.locator('[data-primary] tbody tr[data-case-row]:not([data-in-page-row])')
const caseRow = (page: Page, n: number) => page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(n)}"]:not([data-in-page-row])`)
const pane = (page: Page) => page.locator('[data-case-panel]')
const fieldRow = (page: Page, key: string) => page.locator(`[data-case-field-row="${key}"]`)

async function open(page: Page, path: string, options: CaseFieldsOptions = {}, flags: Record<string, boolean> = ON) {
  watchNativeDialogs(page)
  const world = caseFieldsWorld(options)
  const ready = heading(path.startsWith('/settings') ? 'Test case fields' : 'Test Case Management')
  const result = await openRollout(page, path, { handlers: world.handlers, ready, user: LIBRARY_USERS[options.role ?? 'QA_LEAD'], flags })
  const lastList = () => {
    const urls = requestsTo(result.api, CASES_API).filter((line) => line.startsWith('GET'))
    return new URL(urls[urls.length - 1].replace(/^\S+ /, ''), 'http://x').searchParams
  }
  return { world, lastList, ...result }
}

test('TM-6 custom fields off for the project: nothing of them is shown or asked', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management?field=browser:Chrome', {}, { test_case_lifecycle_v2: true })
  await expect(caseRows(page)).toHaveCount(8)
  await expect(page.locator('[data-case-filter="fields"]')).toHaveCount(0)
  await page.getByRole('button', { name: 'New test case from catalog toolbar' }).click()
  await expect(page.getByLabel('Title *')).toBeVisible()
  await expect(page.getByLabel('Template')).toHaveCount(0)
  expect(requestsTo(api, new RegExp(CASE_FIELDS_API))).toEqual([])
  expect(requestsTo(api, new RegExp(CASE_TEMPLATES_API))).toEqual([])
  assertHermetic(api, errors)
})

test('TM-6 a QA lead adds, orders, removes and brings back the fields', async ({ page }) => {
  const { world, api, errors } = await open(page, SETTINGS)
  await expect(page.locator('[data-case-field-row]')).toHaveCount(5)
  await expect(fieldRow(page, 'browser')).toContainText('Single choice')
  await expect(fieldRow(page, 'browser').getByRole('cell').nth(2)).toHaveText('5')

  await page.getByRole('button', { name: 'Add field' }).click()
  const form = opened(page, 'Add field')
  await form.getByLabel('Name', { exact: true }).fill('Region')
  await form.getByRole('button', { name: 'Add field' }).click()
  await expect(form.getByRole('alert')).toHaveText(NAME_REMOVED)
  await form.getByLabel('Name', { exact: true }).fill('Risk')
  await form.getByLabel('Type', { exact: true }).selectOption('single_choice')
  await form.getByLabel('Options').fill('Low\nHigh')
  await form.getByRole('button', { name: 'Add field' }).click()
  await expect(fieldRow(page, 'risk')).toContainText('Low, High')

  await page.getByRole('button', { name: 'Move Risk up' }).click()
  await expect(page.locator('[data-case-field-row]').nth(4)).toContainText('Risk')

  await page.getByRole('button', { name: 'Remove Browser' }).click()
  await expect(page.getByRole('group', { name: /^Remove Browser\?/ })).toContainText('5 test cases keep their values')
  await page.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(fieldRow(page, 'browser')).toHaveCount(0)
  await page.getByRole('button', { name: 'Bring back Browser' }).click()
  await expect(fieldRow(page, 'browser')).toHaveCount(1)
  expect(world.writes.map((one) => one.path.replace(/[0-9a-f]{8}-[0-9a-f-]+$/, 'id'))).toEqual([
    `POST ${CASE_FIELDS_API}`, `POST ${CASE_FIELDS_API}`, `PUT ${CASE_FIELDS_API}/order`, `DELETE ${CASE_FIELDS_API}/id`, `PATCH ${CASE_FIELDS_API}/id`,
  ])
  expect(world.writes[1].body).toEqual({ project_id: PROJECT_ID, name: 'Risk', type: 'single_choice', required: false, options: ['Low', 'High'] })
  await expectNoOverlay(page)
  await expectNoHorizontalOverflow(page, 'the fields page')
  assertHermetic(api, errors)
})

test('TM-6 a QA engineer keeps the templates and reads the fields; a tester reads both', async ({ page }) => {
  const { world, api, errors } = await open(page, SETTINGS, { role: 'QA_ENGINEER' })
  await expect(page.locator('[data-case-field-row]')).toHaveCount(5)
  await expect(page.getByTestId('case-fields-panel').getByRole('button')).toHaveCount(0)
  await page.getByRole('button', { name: 'Add template' }).click()
  const form = opened(page, 'Add template')
  await form.getByLabel('Name', { exact: true }).fill('Payment check')
  await form.getByLabel('Priority').selectOption('critical')
  await form.getByLabel('Step 1 action').fill('Pay')
  await form.getByLabel('Web').check()
  await form.getByRole('button', { name: 'Add template' }).click()
  await expect(page.locator('[data-case-template-row="Payment check"]')).toContainText('Priority, 1 step, Platforms')
  expect(world.writes).toHaveLength(1)
  assertHermetic(api, errors)
})

test('TM-6 a tester reads the fields and the templates', async ({ page }) => {
  const { api, errors } = await open(page, SETTINGS, { role: 'TESTER' })
  await expect(page.locator('[data-case-field-row]')).toHaveCount(5)
  await expect(page.locator('[data-case-template-row]')).toHaveCount(2)
  await expect(page.getByTestId('case-fields-panel').getByRole('button')).toHaveCount(0)
  await expect(page.getByTestId('case-templates-panel').getByRole('button')).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-6 a new test case starts from a template', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management', { role: 'TESTER' })
  await page.getByRole('button', { name: 'New test case from catalog toolbar' }).click()
  const form = opened(page, 'New Test Case')
  await form.getByLabel('Title *').fill('Refund answers in time')
  await form.getByLabel('Template').selectOption({ label: 'Smoke check' })
  await expect(form.getByLabel('Test Type')).toHaveValue('smoke')
  await form.getByRole('button', { name: 'Create Test Case' }).click()
  await expect(page.getByText('Browser is required.')).toBeVisible()
  await form.getByLabel('Template').selectOption({ label: 'API check' })
  await expect(form.getByLabel('Test Type')).toHaveValue('integration')
  await expect(form.getByLabel('Browser *')).toHaveValue('Chrome')
  await form.getByLabel('Signed off by').selectOption(PRIYA)
  await form.getByRole('button', { name: 'Create Test Case' }).click()
  await expect(page.locator(`tr[data-case-row="${NEW_CASE}"]`)).toBeVisible()
  expect(world.writes).toHaveLength(1)
  expect(world.writes[0].body).toMatchObject({
    title: 'Refund answers in time', test_type: 'integration', priority: 'high', tags: ['api'], preconditions: 'The service is running.',
    custom_fields: { browser: 'Chrome', load_time: 2, signed_off_by: PRIYA },
  })
  assertHermetic(api, errors)
})

test('TM-6 the list and the exports are filtered by a field', async ({ page }) => {
  const { lastList, api, errors } = await open(page, '/test-management')
  await expect(caseRows(page)).toHaveCount(8)
  await page.locator('[data-case-filter="fields"]').click()
  const filter = page.getByRole('group', { name: 'Filter by custom field' })
  await filter.getByLabel('Field', { exact: true }).selectOption('browser')
  await filter.getByLabel('Browser is').selectOption('Chrome')
  await filter.getByRole('button', { name: 'Add filter' }).click()
  await expect(caseRows(page)).toHaveCount(3)
  await expect(page).toHaveURL(/field=browser%3AChrome/)
  await filter.getByLabel('Field', { exact: true }).selectOption('load_time')
  await filter.getByLabel('Load time from').fill('1')
  await filter.getByLabel('Load time to').fill('5')
  await filter.getByRole('button', { name: 'Add filter' }).click()
  await expect(caseRows(page)).toHaveCount(1)
  expect(lastList().getAll('custom_field')).toEqual(['browser:Chrome', 'load_time:1..5'])
  await expect(page.locator('[data-field-chip]')).toHaveText(['Browser: Chrome×', 'Load time: 1 to 5×'])
  await expectNoHorizontalOverflow(page, 'the list with its field filter')

  await page.getByRole('button', { name: /^Export/ }).click()
  await Promise.all([page.waitForEvent('download'), page.getByRole('menuitem', { name: /CSV/ }).first().click()])
  const [asked] = requestsTo(api, EXPORT_V2_API)
  expect(new URL(asked.replace(/^\S+ /, ''), 'http://x').searchParams.getAll('custom_field')).toEqual(['browser:Chrome', 'load_time:1..5'])

  await page.getByRole('button', { name: 'Remove the filter Browser: Chrome' }).click()
  await expect(caseRows(page)).toHaveCount(2)
  assertHermetic(api, errors)
})

test('TM-6 a link with a field the project does not have opens without it', async ({ page }) => {
  const { lastList, api, errors } = await open(page, '/test-management?field=region:EU&field=browser:Firefox')
  await expect(caseRows(page)).toHaveCount(1)
  await expect(page).not.toHaveURL(/region/)
  await networkQuiet(page, api)
  expect(requestsTo(api, CASES_API).filter((line) => line.includes('region'))).toEqual([])
  expect(lastList().getAll('custom_field')).toEqual(['browser:Firefox'])
  assertHermetic(api, errors)
})

test('TM-6 a test case shows its values, is edited, and many are set at once', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management', { role: 'QA_ENGINEER' })
  await caseRow(page, 0).click()
  await expect(pane(page).locator('[data-case-field="platforms"]')).toContainText('Web, iOS')
  await expect(pane(page).locator('[data-case-field="signed_off_by"]')).toContainText('Priya Nair')
  await pane(page).getByRole('button', { name: 'Edit', exact: true }).click()
  const form = opened(page, 'Edit test case')
  await form.getByLabel('Android').check()
  await form.getByLabel('Load time').fill('')
  await form.getByRole('button', { name: 'Save changes' }).click()
  await expect(pane(page).locator('[data-case-field="platforms"]')).toContainText('Web, iOS, Android')
  await expect(pane(page).locator('[data-case-field="load_time"]')).toHaveCount(0)
  expect(world.writes[0].body).toEqual({ expected_version: 1, custom_fields: { platforms: ['Web', 'iOS', 'Android'], load_time: null } })

  await page.goto('/test-management')
  await expect(caseRows(page)).toHaveCount(8)
  await caseRow(page, 5).getByRole('checkbox').check()
  await caseRow(page, 6).getByRole('checkbox').check()
  const bar = page.getByRole('toolbar', { name: 'Bulk edit' })
  await bar.getByLabel('Action').selectOption('set_field')
  await bar.getByLabel('Field', { exact: true }).selectOption('browser')
  await bar.getByLabel('Browser', { exact: true }).selectOption('Firefox')
  await expectNoHorizontalOverflow(page, 'the bulk bar with a field')
  await bar.getByRole('button', { name: 'Apply' }).click()
  await expect.poll(() => world.writes.length).toBe(2)
  expect(world.writes[1]).toMatchObject({ path: `POST ${CASES_BULK_API}` })
  expect(world.writes[1].body).toMatchObject({ action: 'set_field', field: 'browser', value: 'Firefox', case_ids: [tmCaseId(5), tmCaseId(6)] })
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})
