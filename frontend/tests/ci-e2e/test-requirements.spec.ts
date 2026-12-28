/**
 * TM-7 "requirements" (More › Requirements), hermetic, 1440 × 900:
 *
 *  - Off for the project, More has no Requirements entry, and a link to the section says so and asks the server nothing.
 *  - The list: each requirement with what its links say (Covered …) and what closed test plan runs say (Verified,
 *    Failed …); by result, by release, by baseline, by a search. The grid shows the same against the test cases.
 *  - One requirement at an address of its own: its text, what Jira says, its test cases with their last results, each a
 *    way to the test case and to the run.
 *  - Add → ONE `POST …/requirements`; a taken key is said in the form. Edit never sends the key. Retire asks first, takes
 *    it out of the list, and Retired gives it back.
 *  - The look-up: a tracker that is not connected cannot be chosen; Jira is, and its titles appear without a reload.
 *  - A tester reads all of it and is offered nothing that changes anything. With test plan runs off only the links count.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `requirementsWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { USER } from '../visual/production/fixtures'
import { BASELINE_23 } from '../visual/production/fixtures-baselines'
import { tmCaseId } from '../visual/production/fixtures-in-page-b'
import { RUN_2 } from '../visual/production/fixtures-plan-runs'
import {
  keyTaken, LOOKUP_API, MATRIX_API, RELEASE_24, REQUIREMENTS_API, requirementsWorld, RUNS_ARE_OFF, type RequirementsOptions,
} from '../visual/production/fixtures-requirements'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_baselines: true, test_plan_runs: true, test_case_requirement_traceability: true }
const SECTION = '/test-management?tab=requirements'
const LEAD = { ...USER, role: 'QA_LEAD' }
const TESTER = { ...USER, role: 'TESTER' }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const row = (page: Page, key: string) => page.locator(`[data-requirement-row="${key}"]`)

async function open(page: Page, path: string, options: RequirementsOptions = {}, flags: Record<string, boolean> = ON) {
  watchNativeDialogs(page)
  const user = options.user ?? LEAD
  const world = requirementsWorld({ ...options, user })
  const opened = await openRollout(page, path, { handlers: world.handlers, ready: tmReady, user, flags })
  const lastAsked = () => {
    const urls = requestsTo(opened.api, new RegExp(MATRIX_API))
    return new URL(urls[urls.length - 1].replace(/^\S+ /, ''), 'http://x').searchParams
  }
  return { world, lastAsked, ...opened }
}

test('TM-7 off for the project: no entry under More, and a link says so without a request', async ({ page }) => {
  const { api, errors } = await open(page, SECTION, {}, { test_case_lifecycle_v2: true, test_baselines: true })
  await expect(page.getByText('Requirements are off for this project')).toBeVisible()
  await networkQuiet(page, api)
  expect(requestsTo(api, /test-management\/(traceability|requirements)/)).toEqual([])
  await page.locator('[data-more-tab]').click()
  await expect(page.getByRole('menuitem', { name: 'Baselines' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Requirements' })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-7 the list says what the links and the results say, by result, release, baseline and search', async ({ page }) => {
  const { lastAsked, api, errors } = await open(page, '/test-management')
  await page.locator('[data-more-tab]').click()
  await page.getByRole('menuitem', { name: 'Requirements' }).click()
  await expect(page.locator('[data-requirement-row]')).toHaveCount(8)
  for (const [key, covered, result] of [
    ['SHOP-41', 'Covered', 'Verified'], ['SHOP-42', 'Covered', 'Failed'], ['SHOP-43', 'Covered', 'Blocked'], ['SHOP-44', 'Partly covered', 'Partly verified'],
    ['SHOP-50', 'Covered', 'Not run'], ['SHOP-51', 'Related only', 'Not covered'], ['REQ-PAY-09', 'No test case', 'Not covered'],
  ]) {
    await expect(row(page, key).getByText(covered, { exact: true })).toBeVisible()
    await expect(row(page, key).getByText(result, { exact: true })).toBeVisible()
  }
  await expect(row(page, 'SHOP-42')).toContainText('3 (1 related)')
  await expect(row(page, 'SHOP-42')).toContainText('1 failed, 1 passed')
  await expect(page.locator('[data-requirement-scope]')).toHaveText('From 3 closed test plan runs.')

  await page.locator('[data-requirement-result="failed"]').click()
  await expect(page.locator('[data-requirement-row]')).toHaveCount(1)
  await page.getByRole('button', { name: 'All 8' }).click()
  await page.getByLabel('Release', { exact: true }).selectOption({ label: 'Release 2.4' })
  await expect(page.locator('[data-requirement-scope]')).toHaveText('From 1 closed test plan run of Release 2.4.')
  expect(lastAsked().get('release_id')).toBe(RELEASE_24)
  await page.getByLabel('Test cases of').selectOption({ label: 'Baseline: Release 2.3' })
  await expect(page.locator('[data-requirement-unrecorded]')).toContainText('2 test cases of this baseline were saved before')
  expect(lastAsked().get('baseline_id')).toBe(BASELINE_23)
  await page.getByLabel('Search requirements').fill('refund')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.locator('[data-requirement-row]')).toHaveCount(1)
  await expect(row(page, 'SHOP-42')).toBeVisible()
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-7 the grid shows the same against the test cases, and opens both', async ({ page }) => {
  const { api, errors } = await open(page, SECTION)
  await page.getByRole('button', { name: 'Grid', exact: true }).click()
  const marks = (key: string) => page.locator(`[data-grid-row="${key}"] [data-grid-mark]`)
  await expect(marks('SHOP-42')).toHaveCount(3)
  expect(await marks('SHOP-42').evaluateAll((all) => all.map((one) => one.getAttribute('data-grid-mark')).sort())).toEqual(['failed', 'passed', 'related'])
  await expect(marks('SHOP-60')).toHaveCount(0)
  await page.locator('[data-grid-row="SHOP-42"]').getByRole('button').click()
  await expect(page.locator('[data-requirement-detail="SHOP-42"]')).toBeVisible()
  await page.goBack()
  await expect(page.locator('[data-requirement-grid]')).toBeVisible()
  await page.getByTitle('Refund an order in two parts', { exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`tab=cases&case=${tmCaseId(2)}`))
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-7 one requirement at its own address, with its test cases and the runs they were recorded in', async ({ page }) => {
  const { api, errors } = await open(page, `${SECTION}&req=SHOP-42`, { jira: true })
  const detail = page.locator('[data-requirement-detail="SHOP-42"]')
  await expect(detail.getByRole('heading', { name: 'An order can be refunded in parts' })).toBeVisible()
  await expect(detail.getByText('In progress')).toBeVisible()
  await expect(detail.getByRole('link', { name: 'Open in Jira' })).toHaveAttribute('href', 'https://jira.example.com/browse/SHOP-42')
  const first = detail.locator('[data-requirement-case]').first()
  await expect(first).toContainText('Failed')
  await expect(first.getByRole('link', { name: /Sprint 42 regression 2, Staging/ })).toHaveAttribute('href', `/test-management?tab=plans&planRun=${RUN_2}`)
  await expect(first.getByRole('link', { name: 'Refund an order in two parts' })).toHaveAttribute('href', `/test-management?tab=cases&case=${tmCaseId(2)}`)
  await expect(first, 'without a release only the newest result counts').not.toContainText('environments')

  await detail.getByRole('button', { name: 'All requirements' }).click()
  await page.getByLabel('Release', { exact: true }).selectOption({ label: 'Release 2.4' })
  await page.getByRole('button', { name: 'SHOP-42', exact: true }).click()
  await expect(first).toContainText('the worst of 2 environments')
  await expect(detail.locator('[data-requirement-scope]')).toHaveText('From 1 closed test plan run of Release 2.4.')
  assertHermetic(api, errors)
})

test('TM-7 add, edit, retire and restore: one write each, a taken key is said in the form', async ({ page }) => {
  const { world, api, errors } = await open(page, SECTION)
  await page.getByRole('button', { name: 'Add requirement' }).click()
  const form = page.locator('[data-requirement-form]')
  await form.getByLabel('Key *').fill('shop-41')
  await form.getByRole('button', { name: 'Add requirement' }).click()
  await expect(form.getByRole('alert')).toHaveText(keyTaken('SHOP-41'))
  await form.getByLabel('Key *').fill('SHOP-61')
  await form.getByRole('textbox', { name: 'Title' }).fill('Gift cards pay a part')
  await form.getByRole('button', { name: 'Add requirement' }).click()
  await expect(page.locator('[data-requirement-detail="SHOP-61"]')).toBeVisible()
  await expect(page).toHaveURL(/req=SHOP-61/)

  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await expect(form.getByLabel('Key *')).toHaveAttribute('readonly', '')
  await form.getByLabel('Description').fill('Any part, down to one cent.')
  await form.getByRole('button', { name: 'Save' }).click()
  await expect(form, 'the form closes once it is saved').toHaveCount(0)
  await expect(page.getByText('Any part, down to one cent.')).toBeVisible()

  world.writes.length = 0
  await page.getByRole('button', { name: 'Retire', exact: true }).click()
  await networkQuiet(page, api)
  expect(world.writes, 'the first click only asks').toEqual([])
  await page.locator('[data-inline-confirm-action]').click()
  await expect(page.locator('[data-requirement-row]')).toHaveCount(8)
  await expect(row(page, 'SHOP-61')).toHaveCount(0)
  await page.getByRole('button', { name: 'Retired', exact: true }).click()
  await page.locator('[data-retired-requirement="SHOP-61"]').getByRole('button', { name: 'Restore' }).click()
  await expect(page.locator('[data-retired-requirement="SHOP-61"]')).toHaveCount(0)
  await page.getByRole('button', { name: 'All requirements' }).click()
  await expect(row(page, 'SHOP-61')).toBeVisible()
  expect(world.writes).toHaveLength(2)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-7 the look-up: what is not connected cannot be chosen, and the titles of Jira appear by themselves', async ({ page }) => {
  const { world, api, errors } = await open(page, SECTION)
  await expect(row(page, 'SHOP-42')).not.toContainText('Jira')
  await page.getByRole('button', { name: 'Look up in a tracker' }).click()
  await expect(page.getByLabel(/^GitHub/)).toBeDisabled()
  await expect(page.getByText('This project has no GitHub connection that is switched on.')).toBeVisible()
  await page.getByLabel('Jira', { exact: true }).check()
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(row(page, 'SHOP-42')).toContainText('Jira: In progress', { timeout: 15_000 })
  await expect(page.locator('[data-requirement-lookup="jira"]')).toContainText('Titles and status come from Jira: 3 found, 4 not found')
  expect(world.writes).toHaveLength(1)
  expect(requestsTo(api, new RegExp(LOOKUP_API)).length).toBeGreaterThan(1)
  assertHermetic(api, errors)
})

test('TM-7 a tester reads and changes nothing; with test plan runs off only the links count', async ({ page }) => {
  const { api, errors } = await open(page, SECTION, { user: TESTER, linksOnly: true })
  await expect(page.getByText(RUNS_ARE_OFF)).toBeVisible()
  await expect(page.locator('[data-requirement-row]')).toHaveCount(8)
  await expect(page.locator('[data-requirement-result]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Add requirement' })).toHaveCount(0)
  await expect(page.locator('[data-requirement-lookup]')).toHaveCount(0)
  await page.getByRole('button', { name: 'SHOP-41', exact: true }).click()
  await expect(page.locator('[data-requirement-detail="SHOP-41"]')).toBeVisible()
  await expect(page.getByRole('button', { name: /^(Edit|Retire|Delete)$/ })).toHaveCount(0)
  await networkQuiet(page, api)
  expect(requestsTo(api, new RegExp(`(POST|PUT|PATCH|DELETE) .*(${REQUIREMENTS_API}|traceability)`))).toEqual([])
  assertHermetic(api, errors)
})
