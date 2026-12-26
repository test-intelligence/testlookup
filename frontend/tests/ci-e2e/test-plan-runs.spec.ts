/**
 * TM-5 "test plan runs" (Plans › a plan), hermetic, 1440 × 900:
 *
 *  - Off for the project, a plan reads as before: no Runs view, no line about a run, and a run's address says that runs
 *    are off without a request.
 *  - On, the plan names the run its results belong to. Runs lists them newest first; Start a run → ONE
 *    `POST …/plans/{id}/runs` and the new run opens, empty, under its own address.
 *  - A test case opens beside the list at the version of the run. Its result follows from the steps; a failed step with
 *    another result needs a note; Save and next → ONE `POST …/results` and the next test case without a result.
 *    Earlier results stay listed.
 *  - Close and Reopen (with a reason). A closed run is read only. A run closed by someone else meanwhile refuses the
 *    result in the server's sentence, in the form, and nothing typed is lost.
 *  - A TESTER records and is not offered Reopen; a VIEWER reads all of it and is offered nothing that changes anything.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `planRunsWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { USER } from '../visual/production/fixtures'
import { TM_PLAN_NAME, tmCaseTitle } from '../visual/production/fixtures-in-page-b'
import { ACTIVE_CASE, TESTER, VIEWER } from '../visual/production/fixtures-test-case-editing'
import {
  ITEM,
  PLAN_RUN_API,
  PLAN_RUNS_API,
  planRunsWorld,
  RUN_1,
  RUN_2,
  RUN_NEW,
  runClosed,
  type PlanRunsOptions,
} from '../visual/production/fixtures-plan-runs'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_plan_runs: true }
const PLANS = '/test-management?tab=plans'
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const views = (p: Page) => p.locator('[data-plan-views]')
const pane = (p: Page) => p.locator('[data-run-execution]')
const step = (p: Page, n: number) => pane(p).getByRole('group', { name: `Step ${n}` })
const result = (p: Page) => pane(p).getByRole('group', { name: 'Result', exact: true })
const progress = (p: Page) => p.locator('[data-plan-run-progress]')

async function open(page: Page, path: string, options: PlanRunsOptions = {}, flags: Record<string, boolean> = ON) {
  watchNativeDialogs(page)
  const world = planRunsWorld(options)
  const opened = await openRollout(page, path, { handlers: world.handlers, ready: tmReady, user: options.user ?? USER, flags })
  return { world, ...opened }
}
const openCase = async (page: Page, caseIndex: number) => {
  await page.getByRole('button', { name: tmCaseTitle(caseIndex) }).click()
  await expect(pane(page).getByRole('heading', { name: 'Steps' })).toBeVisible()
}

test('TM-5 off for the project: the plan reads as before, and a run\'s address says so without a request', async ({ page }) => {
  const { api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, {}, { test_case_lifecycle_v2: true })
  await expect(page.getByText('Test plan runs are off for this project')).toBeVisible()
  await page.getByRole('button', { name: 'All plans' }).click()
  await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
  await expect(views(page).getByRole('button')).toHaveText([/^Test cases/, /^History/])
  await expect(page.locator('[data-plan-current-run]')).toHaveCount(0)
  await networkQuiet(page, api)
  expect(requestsTo(api, /\/plan-runs|\/runs$/)).toEqual([])
  assertHermetic(api, errors)
})

test('TM-5 the plan names its run; Start a run → ONE create, and the new run opens empty', async ({ page }) => {
  const { world, api, errors } = await open(page, PLANS)
  await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
  await expect(page.locator('[data-plan-current-run]')).toHaveText('Results of Run 2. Open it to record results step by step.')
  await views(page).getByRole('button', { name: 'Runs' }).click()
  const rows = page.locator('[data-plan-run-row]')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0)).toContainText('Run 2')
  await expect(rows.nth(0)).toContainText('shown in the plan')
  await expect(rows.nth(0)).toContainText('3 of 4 run: 1 passed, 1 failed, 1 blocked')
  await expect(rows.nth(1)).toContainText('Results from before test plan runs')

  await page.getByRole('button', { name: 'Start a run' }).click()
  await expect(page.locator('[data-plan-run-unfinished]')).toHaveText('Run 2 is still open: 1 test case has no result.')
  expect(world.writes, 'opening the form saves nothing').toEqual([])
  await page.getByLabel('Name (optional)').fill('Release candidate 2')
  await page.getByLabel('Build (optional)').fill('2.4.0-rc2')
  await page.getByRole('button', { name: 'Start run' }).click()
  await expect(page.locator(`[data-plan-run="${RUN_NEW}"]`)).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`planRun=${RUN_NEW}`))
  await expect(progress(page)).toHaveText('0 of 3 run')
  expect(world.writes).toEqual([{ line: `POST ${PLAN_RUNS_API}`, body: { name: 'Release candidate 2', build: '2.4.0-rc2' } }])

  // An empty run can be deleted, and the browser's Back does not lead to it.
  await page.getByRole('button', { name: 'Delete', exact: true }).click()
  await page.getByTestId('plan-run-delete').getByRole('button', { name: 'Delete run' }).click()
  await expect(rows).toHaveCount(2)
  await expect(page).not.toHaveURL(/planRun=/)
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-5 a result step by step: it follows from the steps, a failed step needs a note, and the next case opens', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`)
  await expect(progress(page)).toHaveText('3 of 4 run: 1 passed, 1 failed, 1 blocked')
  await openCase(page, ACTIVE_CASE)
  // The steps of the version the run was started with, and both earlier results.
  await expect(pane(page)).toContainText('v1, case now v2')
  await expect(pane(page).locator('[data-run-step="2"]')).toContainText('Add the blue mug')
  await expect(pane(page).locator('[data-run-result]')).toHaveCount(2)
  await expect(pane(page).locator('[data-run-result="1"]')).toContainText('Step 2: failed. The badge shows 0')

  await step(page, 2).getByRole('button', { name: 'Failed' }).click()
  await pane(page).getByLabel('Note for step 2').fill('The badge shows 0 again')
  await pane(page).getByRole('button', { name: 'Pass the other steps' }).click()
  await expect(pane(page).locator('[data-run-implied]')).toBeVisible()
  await result(page).getByRole('button', { name: 'Passed' }).click()
  await expect(pane(page).locator('[data-run-refusal]')).toContainText('A step failed.')
  await expect(pane(page).getByRole('button', { name: 'Save and next' })).toBeDisabled()
  // The same button again: the result follows from the steps, as before.
  await result(page).getByRole('button', { name: 'Passed' }).click()
  await pane(page).getByLabel('Minutes').fill('6')
  await pane(page).getByRole('button', { name: 'Save and next' }).click()

  await expect(pane(page)).toHaveAttribute('data-run-execution', ITEM.second)
  await expect(progress(page)).toHaveText('3 of 4 run: 2 failed, 1 blocked')
  expect(world.writes).toEqual([{
    line: `POST ${PLAN_RUN_API}/${RUN_2}/items/${ITEM.basket}/results`,
    body: { duration_minutes: 6, steps: [{ step_number: 1, status: 'passed' }, { step_number: 2, status: 'failed', note: 'The badge shows 0 again' }] },
  }])
  await pane(page).getByRole('button', { name: 'Pass all steps' }).click()
  await pane(page).getByRole('button', { name: 'Save and next' }).click()
  await expect(page.getByText('Every test case in this run has a result.')).toBeVisible()
  await expect(progress(page)).toHaveText('4 of 4 run: 1 passed, 2 failed, 1 blocked')
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-5 what is typed is asked about before it is left', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`)
  await openCase(page, 2)
  await pane(page).getByLabel('Notes').fill('Half typed')
  await page.getByRole('button', { name: tmCaseTitle(6) }).click()
  await page.getByTestId('run-result-discard').getByRole('button', { name: 'Keep editing' }).click()
  await expect(pane(page).getByLabel('Notes')).toHaveValue('Half typed')
  await page.getByRole('button', { name: tmCaseTitle(6) }).click()
  await page.getByTestId('run-result-discard').getByRole('button', { name: 'Discard' }).click()
  await expect(pane(page)).toHaveAttribute('data-run-execution', ITEM.third)
  expect(world.writes).toEqual([])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-5 a run closed by someone else: the refusal is said once, in the form, and what was typed stays', async ({ page }) => {
  const { api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, { closedMeanwhile: true })
  await openCase(page, 2)
  await result(page).getByRole('button', { name: 'Blocked' }).click()
  await pane(page).getByLabel('Notes').fill('The test shop is down')
  await pane(page).getByRole('button', { name: 'Save', exact: true }).click()
  await expect(pane(page).locator('[data-run-refusal]')).toHaveText(runClosed('Run 2'))
  await expect(page.getByText(runClosed('Run 2'))).toHaveCount(1)
  await expect(pane(page).getByLabel('Notes')).toHaveValue('The test shop is down')
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-5 Close says what has no result; Reopen asks why; the filters and the search read the run', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, { newCases: 1 })
  await expect(page.locator('[data-plan-run-new-cases]')).toContainText('1 test case was added to the plan after this run was started.')
  await page.getByRole('button', { name: 'Add to this run' }).click()
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(5)
  await expect(page.locator('[data-plan-run-new-cases]')).toHaveCount(0)
  await page.locator('[data-plan-run-filter="blocked"]').click()
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
  await expect(page.locator('[data-plan-run-item]')).toContainText('Taken out of the plan since')
  await page.getByRole('button', { name: 'All 5' }).click()
  await page.getByLabel('Search this run').fill('case 7')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)

  await page.getByRole('button', { name: 'Close run' }).click()
  const asked = page.getByTestId('plan-run-close')
  await expect(asked).toContainText('Close Run 2? 2 test cases have no result.')
  await asked.getByRole('button', { name: 'Close run' }).click()
  await expect(page.locator('[data-plan-run] [data-run-state]')).toHaveText('Closed')
  await expect(page.getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: tmCaseTitle(6) }).click()
  await expect(pane(page).locator('[data-run-step]').first()).toBeVisible()
  await expect(pane(page).locator('[data-run-result-form]')).toHaveCount(0)

  await page.getByRole('button', { name: 'Reopen', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Reopen run' })).toBeDisabled()
  await page.getByPlaceholder('Reason').fill('One more fix')
  await page.getByRole('button', { name: 'Reopen run' }).click()
  await expect(page.locator('[data-plan-run] [data-run-state]')).toHaveText('Open')
  await expect(pane(page).locator('[data-run-result-form]')).toBeVisible()
  expect(world.writes.map((w) => w.line)).toEqual([
    `POST ${PLAN_RUN_API}/${RUN_2}/add-new-cases`, `POST ${PLAN_RUN_API}/${RUN_2}/close`, `POST ${PLAN_RUN_API}/${RUN_2}/reopen`,
  ])
  expect(world.writes[2].body).toEqual({ reason: 'One more fix' })
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-5 a TESTER records and cannot reopen', async ({ page }) => {
  const { api, errors } = await open(page, `${PLANS}&planRun=${RUN_1}`, { user: TESTER })
  await expect(page.locator('[data-plan-run] [data-run-state]')).toHaveText('Closed')
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
  await networkQuiet(page, api)
  await expect(page.getByRole('button', { name: 'Reopen' })).toHaveCount(0)
  await page.getByRole('button', { name: 'All plans' }).click()
  await page.getByRole('button', { name: 'Run 2', exact: true }).click()
  await openCase(page, 2)
  await expect(pane(page).locator('[data-run-result-form]')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Close run' })).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-5 a VIEWER reads the runs and is offered nothing that changes them', async ({ page }) => {
  const { world, api, errors } = await open(page, PLANS, { user: VIEWER, newCases: 2 })
  await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
  await expect(page.locator('[data-plan-current-run]')).toHaveText('Results of Run 2.')
  await views(page).getByRole('button', { name: 'Runs' }).click()
  await expect(page.locator('[data-plan-run-row]')).toHaveCount(2)
  await networkQuiet(page, api)
  await expect(page.getByRole('button', { name: 'Start a run' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Run 2', exact: true }).click()
  await openCase(page, ACTIVE_CASE)
  await expect(pane(page).locator('[data-run-result]')).toHaveCount(2)
  await networkQuiet(page, api)
  await expect(page.getByRole('button', { name: /^(Edit|Close run|Reopen|Delete|Add to this run|Save|Save and next|Pass all steps)$/ })).toHaveCount(0)
  await expect(pane(page).locator('[data-run-result-form]')).toHaveCount(0)
  expect(world.writes).toEqual([])
  assertHermetic(api, errors)
})
