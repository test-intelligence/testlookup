/**
 * TM-3 V3 "baselines" (More › Baselines), hermetic, 1440 × 900:
 *
 *  - Off for the project, More has no Baselines entry, and a link to the section says that they are off and asks the
 *    server nothing. On, the list is newest first, with what replaced an older one.
 *  - New baseline counts the test cases first (`POST …/preview`, nothing saved); Create → ONE `POST …/baselines` with
 *    the name and the source, and the new baseline opens. A taken name is said in the form, which stays open.
 *  - One baseline: how many test cases changed since, the list by that, and for a changed case the difference between
 *    the frozen version and today's. Its address opens it again.
 *  - Compare: from the baseline it replaced, what was added, removed and changed, with each case's difference.
 *  - Delete needs a QA lead and a reason. A VIEWER reads all of it and is offered nothing that changes anything.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `baselinesWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID, USER } from '../visual/production/fixtures'
import { tmCaseId } from '../visual/production/fixtures-in-page-b'
import { VIEWER } from '../visual/production/fixtures-test-case-editing'
import {
  BASELINE_23,
  BASELINE_24,
  BASELINE_NEW,
  BASELINES_API,
  baselinesWorld,
  NAME_TAKEN,
  type BaselinesOptions,
} from '../visual/production/fixtures-baselines'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_baselines: true }
const SECTION = '/test-management?tab=baselines'
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const preview = (p: Page) => p.locator('[data-baseline-preview]')

async function open(page: Page, path: string, options: BaselinesOptions = {}, flags: Record<string, boolean> = ON) {
  watchNativeDialogs(page)
  const world = baselinesWorld(options)
  const opened = await openRollout(page, path, { handlers: world.handlers, ready: tmReady, user: options.user ?? USER, flags })
  return { world, ...opened }
}

test('TM-3 V3 off for the project: no entry under More, and a link says so without a request', async ({ page }) => {
  const { api, errors } = await open(page, SECTION, {}, { test_case_lifecycle_v2: true })
  await expect(page.getByText('Baselines are off for this project')).toBeVisible()
  await networkQuiet(page, api)
  expect(requestsTo(api, new RegExp(BASELINES_API))).toEqual([])
  await page.locator('[data-more-tab]').click()
  await expect(page.getByRole('menuitem', { name: 'Audit log' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Baselines' })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-3 V3 the list, New baseline → a count, then ONE create, and the new one opens', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management')
  await page.locator('[data-more-tab]').click()
  await page.getByRole('menuitem', { name: 'Baselines' }).click()
  const rows = page.locator('[data-baseline-row]')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0)).toContainText('Release 2.4')
  await expect(rows.nth(1)).toContainText('Replaced by Release 2.4')
  await expect(rows.nth(1)).toContainText('Plan Release 2.3 regression (v3)')

  await page.getByRole('button', { name: 'New baseline' }).click()
  await expect(preview(page)).toHaveText('5 test cases will be frozen: 4 approved, 1 active.')
  const create = page.getByRole('button', { name: 'Create baseline' })
  await expect(create, 'a name is asked for').toBeDisabled()
  expect(world.writes, 'counting saves nothing').toEqual([])
  await page.getByLabel('Name *').fill('Release 2.4')
  await create.click()
  await expect(page.getByRole('alert')).toHaveText(NAME_TAKEN)
  await page.getByLabel('Name *').fill('Release 2.5')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.getByLabel('Replaces (optional)').selectOption({ label: 'Release 2.4' })
  await create.click()

  await expect(page.locator(`[data-baseline-detail="${BASELINE_NEW}"]`)).toBeVisible()
  await expect(page.getByText('5 test cases frozen in Release 2.5')).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`baseline=${BASELINE_NEW}`))
  expect(world.writes.map((w) => w.line)).toEqual([`POST ${BASELINES_API}`, `POST ${BASELINES_API}`])
  expect(world.writes[1].body).toEqual({
    project_id: PROJECT_ID, name: 'Release 2.5', supersedes_id: BASELINE_24, source: { kind: 'filter', status: ['approved', 'active'] },
  })
  await page.getByRole('button', { name: 'All baselines' }).click()
  await expect(rows).toHaveCount(3)
  await expect(rows.nth(1)).toContainText('Replaced by Release 2.5')
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-3 V3 one baseline by its address: what changed since, by state, with the difference of a changed case', async ({ page }) => {
  const { world, api, errors } = await open(page, `${SECTION}&baseline=${BASELINE_24}`)
  const states = page.locator('[data-baseline-states] button[aria-pressed]')
  await expect(states).toHaveText(['All 5', 'Unchanged 2', 'Changed since 1', 'Deprecated or archived 1', 'No longer in the project 1'])
  const row = (n: number) => page.locator(`[data-baseline-item="${tmCaseId(n)}"]`)
  await expect(row(1)).toContainText('v2')
  await expect(row(1)).toContainText('v4 now')
  await expect(row(3)).toContainText('Deprecated, v2 now')
  await expect(row(5)).toContainText('No longer in the project')
  await expect(row(5).getByRole('link'), 'a case that left has no page').toHaveCount(0)
  await expect(row(2).getByRole('button', { name: 'Show changes' })).toHaveCount(0)

  await row(1).getByRole('button', { name: 'Show changes' }).click()
  const diff = page.getByTestId('baseline-case-diff')
  await expect(diff).toContainText('SHOP-41')
  await expect(diff).toContainText('The order is confirmed and charged once')
  expect(requestsTo(api, `/api/v1/test-management/cases/${tmCaseId(1)}/diff`)).toHaveLength(1)

  await states.filter({ hasText: 'Changed since' }).click()
  await expect(page.locator('[data-baseline-item]')).toHaveCount(1)
  await states.filter({ hasText: 'All' }).click()
  await page.getByLabel('Search this baseline').fill('refund')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.locator('[data-baseline-item]')).toHaveCount(1)
  await expect(row(2)).toBeVisible()

  await page.getByRole('button', { name: 'Release 2.3' }).click()
  await expect(page.locator(`[data-baseline-detail="${BASELINE_23}"]`)).toBeVisible()
  await expect(page.locator('[data-baseline-replaced]')).toHaveText('Replaced by Release 2.4')
  await expect(page.getByRole('button', { name: 'Replace', exact: true }), 'it was replaced already').toHaveCount(0)
  expect(world.writes).toEqual([])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-3 V3 Compare opens on the baseline it replaced; the counts filter the list', async ({ page }) => {
  const { api, errors } = await open(page, `${SECTION}&baseline=${BASELINE_24}`)
  await page.getByRole('button', { name: 'Compare', exact: true }).click()
  await expect(page.getByLabel('From')).toHaveValue(BASELINE_23)
  await expect(page.getByLabel('To')).toHaveValue(BASELINE_24)
  const changes = page.locator('[data-baseline-changes] button')
  await expect(changes).toHaveText(['All differences 4', 'Added 2', 'Removed 1', 'Changed 1', 'Unchanged 2'])
  const rows = page.locator('[data-baseline-compared]')
  await expect(rows).toHaveCount(4)
  await changes.filter({ hasText: /^Changed/ }).click()
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('v1 → v2')
  await rows.getByRole('button', { name: 'Show changes' }).click()
  await expect(page.getByTestId('baseline-case-diff')).toBeVisible()
  await page.getByRole('button', { name: 'Swap' }).click()
  await expect(page.getByLabel('From')).toHaveValue(BASELINE_24)
  await expect(rows).toHaveCount(4)
  await page.getByLabel('To').selectOption({ label: 'Release 2.4' })
  await expect(page.getByText('Choose two different baselines.')).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-3 V3 Delete asks for a reason, sends it once, and the row is gone', async ({ page }) => {
  const { world, api, errors } = await open(page, `${SECTION}&baseline=${BASELINE_23}`)
  await page.getByRole('button', { name: 'Delete', exact: true }).click()
  const confirm = page.locator('[data-baseline-delete]')
  const go = confirm.getByRole('button', { name: 'Delete baseline' })
  await expect(go).toBeDisabled()
  await confirm.getByRole('textbox').fill('  a ')
  await expect(go, 'a reason of one letter says nothing').toBeDisabled()
  await confirm.getByRole('textbox').fill('Taken from the wrong plan')
  await go.click()
  await expect(page.locator('[data-baseline-row]')).toHaveCount(1)
  expect(world.writes).toEqual([{ line: `DELETE ${BASELINES_API}/${BASELINE_23}`, body: { reason: 'Taken from the wrong plan' } }])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-3 V3 a viewer reads and compares, and is offered no change', async ({ page }) => {
  const { world, api, errors } = await open(page, SECTION, { user: VIEWER })
  await expect(page.locator('[data-baseline-row]')).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'New baseline' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Release 2.4', exact: true }).click()
  await expect(page.locator('[data-baseline-items]')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Compare', exact: true })).toBeVisible()
  for (const name of ['Replace', 'Delete']) await expect(page.getByRole('button', { name, exact: true })).toHaveCount(0)
  expect(world.writes).toEqual([])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
