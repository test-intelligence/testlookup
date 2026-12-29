/**
 * TM-8 W4 "delete a test plan" (Plans › a plan), hermetic, 1440 × 900:
 *
 *  - A QA lead's Delete asks in the page first; Cancel sends nothing. Delete plan → ONE `DELETE …/plans/{id}`, the plan
 *    leaves the list and the page says so.
 *  - A plan with a result in an earlier run is refused by the server: its sentence takes the question's place, the plan
 *    stays, and Archive plan → ONE `PATCH …/plans/{id}`.
 *  - A TESTER is offered no Delete.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `planDeleteWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, openRollout } from '../lib/rollout'
import { EMPTY_PLAN, HAS_RESULTS, PLAN_API, planDeleteWorld } from '../visual/production/fixtures-assistant-writes'
import { TM_PLAN_ID, TM_PLAN_NAME } from '../visual/production/fixtures-in-page-b'
import { LIBRARY_USERS } from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const plan = (page: Page, name: string) => page.getByRole('heading', { name, exact: true })
const deleteButton = (page: Page) => page.getByRole('button', { name: 'Delete', exact: true })

async function open(page: Page, role: 'QA_LEAD' | 'TESTER' = 'QA_LEAD') {
  watchNativeDialogs(page)
  const world = planDeleteWorld()
  const { api, errors } = await openRollout(page, '/test-management?tab=plans', {
    handlers: world.handlers, user: LIBRARY_USERS[role], flags: { test_case_lifecycle_v2: true },
    ready: (p) => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
  })
  return { world, api, errors }
}

test('a plan nobody recorded a result in is deleted, once it is confirmed', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await plan(page, EMPTY_PLAN.name).click()
  await deleteButton(page).click()
  const question = page.getByTestId('plan-delete')
  await expect(question).toContainText(`Delete ${EMPTY_PLAN.name}? Its runs and its history go with it. Its test cases stay.`)
  await question.getByRole('button', { name: 'Cancel' }).click()
  await expect(question).toHaveCount(0)
  expect(world.writes).toEqual([])

  await deleteButton(page).click()
  await question.getByRole('button', { name: 'Delete plan' }).click()
  await expect(page.getByText(`${EMPTY_PLAN.name} deleted`)).toBeVisible()
  await expect(plan(page, EMPTY_PLAN.name)).toHaveCount(0)
  await expect(plan(page, TM_PLAN_NAME)).toBeVisible()
  expect(world.writes.map((w) => w.line)).toEqual([`DELETE ${PLAN_API}/${EMPTY_PLAN.id}`])
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('a plan with results stays, says why, and can be archived from there', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await plan(page, TM_PLAN_NAME).click()
  await deleteButton(page).click()
  await page.getByTestId('plan-delete').getByRole('button', { name: 'Delete plan' }).click()
  const refused = page.getByTestId('plan-delete-refused')
  await expect(refused).toContainText(HAS_RESULTS)
  await expect(plan(page, TM_PLAN_NAME)).toBeVisible()

  await refused.getByRole('button', { name: 'Archive plan' }).click()
  await expect(page.getByText(`${TM_PLAN_NAME} archived`)).toBeVisible()
  await expect(refused).toHaveCount(0)
  expect(world.writes).toEqual([
    { line: `DELETE ${PLAN_API}/${TM_PLAN_ID}`, body: null },
    { line: `PATCH ${PLAN_API}/${TM_PLAN_ID}`, body: { status: 'archived' } },
  ])
  assertHermetic(api, errors)
})

test('a tester is offered no Delete', async ({ page }) => {
  const { api, errors } = await open(page, 'TESTER')
  await plan(page, EMPTY_PLAN.name).click()
  await expect(page.getByRole('button', { name: 'Clone' })).toBeVisible()
  await expect(deleteButton(page)).toHaveCount(0)
  assertHermetic(api, errors)
})
