/**
 * TM-5 "test plan runs" (Plans › a plan), hermetic, 1440 × 900:
 *
 *  - Off for the project, a plan reads as before: no Runs view, no line about a run, and a run's address says that runs
 *    are off, once: the run's own project decides that, so the run is asked for.
 *  - On, the plan names the run its results belong to. Runs lists them newest first; Start a run → ONE
 *    `POST …/plans/{id}/runs` and the new run opens, empty, under its own address.
 *  - A test case opens beside the list at the version of the run. Its result follows from the steps; a failed step with
 *    another result needs a note; Save and next → ONE `POST …/results` and the next test case without a result.
 *    Earlier results stay listed.
 *  - Close and Reopen (with a reason). A closed run is read only. A run closed by someone else meanwhile refuses the
 *    result in the server's sentence, in the form, and nothing typed is lost.
 *  - Environments: a QA lead edits the project's list; a taken name is refused in the form. A start on two of them → ONE
 *    `POST …/runs` with both ids, and the plan shows the last of the two runs.
 *  - Assign (a QA lead's): the ticked test cases → ONE `POST …/assign`. A tester cannot record a test case that is
 *    assigned to someone else, and the page says whose it is.
 *  - Report has its own address: what is left over time, by suite, tester and environment, and the failed and blocked
 *    test cases, each of which opens in the run.
 *  - Files: chosen or dropped before a result is saved go on with it; a file the scanner refuses is named with the
 *    reason and the others stay. A picture is shown in the page and read once it is opened; the rest is downloaded.
 *  - A failed result → Create defect, filled in from the result, ONE `POST …/defects`; the same title again is refused
 *    in the form. An open defect can be linked instead, and taken off again. A result that passed offers neither.
 *  - Inbox › My executions lists what is assigned to the reader and opens the run at that test case.
 *  - A release's gate lists its test plan runs and says whether the policy counts them.
 *  - A TESTER records and is not offered Reopen; a VIEWER reads all of it and is offered nothing that changes anything.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `planRunsWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { USER } from '../visual/production/fixtures'
import { TM_PLAN_NAME, tmCaseTitle } from '../visual/production/fixtures-in-page-b'
import { inboxHandlers } from '../visual/production/fixtures-pages'
import { RELEASE, releasesHandlers } from '../visual/production/fixtures-releases'
import { ACTIVE_CASE, TESTER, VIEWER } from '../visual/production/fixtures-test-case-editing'
import {
  ENV,
  ENVIRONMENTS_API,
  DEFECT,
  FAILED_RESULT,
  FILE,
  heldBy,
  ITEM,
  malwareIn,
  MY_EXECUTIONS_API,
  noAssigning,
  PLAN_RUN_API,
  PLAN_RUNS_API,
  planRunsWorld,
  RUN_1,
  RUN_2,
  RUN_NEW,
  runClosed,
  TOM,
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

test('TM-5 off for the project: the plan reads as before, and a run\'s address says so', async ({ page }) => {
  const { api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, { off: true }, { test_case_lifecycle_v2: true })
  await expect(page.getByText('Test plan runs are off for this project')).toBeVisible()
  await expect(page.getByText('Test plan runs are off for this project.', { exact: true }), 'no toast beside it').toHaveCount(0)
  await page.getByRole('button', { name: 'All plans' }).click()
  await expect(page.getByRole('button', { name: 'New Plan' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Environments' })).toHaveCount(0)
  await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
  await expect(views(page).getByRole('button')).toHaveText([/^Test cases/, /^History/])
  await expect(page.locator('[data-plan-current-run]')).toHaveCount(0)
  await networkQuiet(page, api)
  expect(requestsTo(api, /\/plan-runs|\/runs$|\/environments/)).toEqual([
    `GET ${PLAN_RUN_API}/${RUN_2}`, `GET ${PLAN_RUN_API}/${RUN_2}/items?page=1&size=50`,
  ])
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

test('TM-5 environments: a taken name is refused in the form; a start on two of them → ONE create, two runs', async ({ page }) => {
  const { world, api, errors } = await open(page, PLANS)
  await page.getByRole('button', { name: 'Environments' }).click()
  const list = page.locator('[data-test-environments]')
  await expect(list.locator('[data-test-environment]')).toHaveText([/Chrome on Windows/, /Staging/])
  await list.getByLabel('Name').fill('staging')
  await list.getByRole('button', { name: 'Add' }).click()
  await expect(list.getByRole('alert')).toHaveText('This project already has an environment named "Staging".')
  await expect(page.getByText('This project already has an environment named "Staging".')).toHaveCount(1)
  await list.getByLabel('Name').fill('Production EU')
  await list.getByLabel('Type').selectOption('Production')
  await list.getByRole('button', { name: 'Add' }).click()
  await expect(list.locator('[data-test-environment]')).toHaveCount(3)
  await list.locator('[data-test-environment]').filter({ hasText: 'Production EU' }).getByRole('button', { name: 'Delete' }).click()
  await page.getByTestId('environment-delete').getByRole('button', { name: 'Delete environment' }).click()
  await expect(list.locator('[data-test-environment]')).toHaveCount(2)
  await page.getByRole('button', { name: 'Close', exact: true }).click()

  await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
  await views(page).getByRole('button', { name: 'Runs' }).click()
  await page.getByRole('button', { name: 'Start a run' }).click()
  await page.getByRole('checkbox', { name: /Chrome on Windows/ }).check()
  await page.getByRole('checkbox', { name: /Staging/ }).check()
  await page.getByRole('button', { name: 'Start 2 runs' }).click()
  // Both are listed, the last one is shown in the plan, and no run was opened over the others.
  const listed = page.locator('[data-plan-run-row]')
  await expect(listed).toHaveText([/^Run 4shown in the plan.*Staging/, /^Run 3.*Chrome on Windows/, /^Run 2/, /^Imported results/])
  await expect(page.getByText('2 runs started')).toBeVisible()
  expect(world.writes.slice(-1)).toEqual([{ line: `POST ${PLAN_RUNS_API}`, body: { environment_ids: [ENV.chrome, ENV.staging] } }])
  expect(world.writes.map((w) => w.line)).toEqual([
    `POST ${ENVIRONMENTS_API}`, `POST ${ENVIRONMENTS_API}`, expect.stringContaining(`DELETE ${ENVIRONMENTS_API}/`), `POST ${PLAN_RUNS_API}`,
  ])
  // Both runs in the report of either, and one click from it to the other.
  await listed.nth(0).getByRole('button', { name: 'Run 4' }).click()
  await page.locator('[data-plan-run-views]').getByRole('button', { name: 'Report' }).click()
  const together = page.locator('[data-run-report-section="environments"]')
  await expect(together.locator('[data-run-report-environment]')).toHaveText([/^StagingRun 4/, /^Chrome on WindowsRun 3/])
  await together.getByRole('button', { name: 'Run 3' }).click()
  await expect(page.locator('[data-plan-run]').getByRole('heading', { name: 'Run 3' })).toBeVisible()
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-5 assigning: the ticked test cases → ONE write; the list names the person and can be narrowed', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`)
  const row = (id: string) => page.locator(`[data-plan-run-item="${id}"]`)
  await expect(row(ITEM.second)).toContainText(TOM.name)
  await page.getByRole('button', { name: 'Assign', exact: true }).click()
  const bar = page.locator('[data-plan-run-assign]')
  await expect(bar.getByLabel('Assign', { exact: true })).toHaveValue('run')
  await page.getByLabel(`Tick ${tmCaseTitle(6)}`).check()
  await page.getByLabel(`Tick ${tmCaseTitle(3)}`).check()
  await expect(bar.getByLabel('Assign', { exact: true }).locator('option:checked')).toHaveText('2 ticked test cases')
  await expect(bar.getByRole('button', { name: 'Assign' })).toBeDisabled()
  await bar.getByLabel('To').selectOption(TOM.name)
  await bar.getByRole('button', { name: 'Assign' }).click()
  await expect(page.getByText(`2 test cases assigned to ${TOM.name}`)).toBeVisible()
  await expect(row(ITEM.third)).toContainText(TOM.name)
  expect(world.writes).toEqual([{
    line: `POST ${PLAN_RUN_API}/${RUN_2}/assign`, body: { assignee_id: TOM.id, scope: 'cases', run_item_ids: expect.arrayContaining([ITEM.third, ITEM.removed]) },
  }])
  await bar.getByRole('button', { name: 'Done' }).click()
  await page.getByLabel('Assigned to', { exact: true }).selectOption('Assigned to nobody')
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-5 a run closed while its test cases are assigned: the bar goes, and a message says why', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, { closedMeanwhile: true })
  await page.getByRole('button', { name: 'Assign', exact: true }).click()
  const bar = page.locator('[data-plan-run-assign]')
  await bar.getByLabel('To').selectOption(TOM.name)
  await bar.getByRole('button', { name: 'Assign' }).click()
  await expect(page.getByText(noAssigning('Run 2'))).toHaveCount(1)
  await expect(page.locator('[data-plan-run]').getByText('Closed', { exact: true }).first()).toBeVisible()
  await expect(bar).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Assign', exact: true })).toHaveCount(0)
  expect(world.writes).toHaveLength(1)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-5 a tester cannot record a test case that is assigned to someone else, and reads whose it is', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, { user: TESTER })
  await openCase(page, 2)
  await expect(pane(page)).toContainText(heldBy(TOM.name))
  await expect(pane(page).locator('[data-run-result-form]')).toHaveCount(0)
  await networkQuiet(page, api)
  await expect(page.getByRole('button', { name: 'Assign', exact: true })).toHaveCount(0)
  expect(requestsTo(api, /assign-options$/), 'only a QA lead reads who can be assigned').toEqual([])
  // One that nobody has is open to every tester.
  await openCase(page, 6)
  await expect(pane(page).locator('[data-run-result-form]')).toBeVisible()
  expect(world.writes).toEqual([])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-5 the report: its own address, every section, and a failed test case one click away; a VIEWER reads it', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}&view=report`, { user: VIEWER })
  const report = page.locator('[data-plan-run-report]')
  const part = (name: string) => report.locator(`[data-run-report-section="${name}"]`)
  await expect(report.locator('[data-chart-frame]')).toHaveAttribute('data-chart-state', 'ready')
  await expect(part('problems').locator('[data-run-report-problem]')).toHaveCount(2)
  await expect(part('problems')).toContainText('The total is off by one cent.')
  await expect(part('suites')).toContainText('Checkout')
  await expect(part('people').getByRole('row').filter({ hasText: TOM.name })).toHaveText(/Tom Becker110/)
  await expect(part('environments')).toContainText('Staging')
  await expect(report.getByRole('button', { name: 'Export results' })).toBeVisible()
  await part('people').getByRole('button', { name: TOM.name }).click()
  await expect(page).not.toHaveURL(/[?&]view=/)
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
  await page.locator('[data-plan-run-views]').getByRole('button', { name: 'Report' }).click()
  await part('problems').getByRole('button', { name: tmCaseTitle(6) }).click()
  await expect(pane(page)).toHaveAttribute('data-run-execution', ITEM.third)
  expect(world.writes).toEqual([])
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

const RESULTS_API = `${PLAN_RUN_API}/${RUN_2}/results`
const failedResult = (page: Page) => pane(page).locator('[data-run-result="3"]')
const upload = (name: string, mimeType = 'image/png') => ({ name, mimeType, buffer: Buffer.from('content') })

test('TM-5 files: they go on with the result, the scanner names what it refuses, a picture opens in the page', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`)
  await openCase(page, 6)
  const form = pane(page).locator('[data-run-result-form]')
  const chosen = form.getByRole('list', { name: 'Files to attach' }).getByRole('listitem')
  await form.locator('input[type="file"]').setInputFiles([upload('total.png'), upload('infected.png'), upload('setup.exe', 'application/octet-stream')])
  await expect(form).toContainText('"setup.exe" cannot be attached.')
  await expect(chosen).toHaveCount(2)
  // A file dropped on the form is added; one dropped beside it leaves the page where it is.
  await page.evaluate(() => {
    const drop = (target: Element, name: string) => {
      const data = new DataTransfer()
      data.items.add(new File(['10:00 total 41.99'], name, { type: 'text/plain' }))
      for (const type of ['dragenter', 'dragover', 'drop']) target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: data }))
    }
    drop(document.querySelector('[data-run-result-form]') as Element, 'checkout.log')
    drop(document.querySelector('h1') as Element, 'elsewhere.log')
  })
  await expect(chosen).toHaveCount(3)
  expect(world.writes, 'nothing is sent before the result is saved').toEqual([])

  await result(page).getByRole('button', { name: 'Failed' }).click()
  await pane(page).getByRole('button', { name: 'Save', exact: true }).click()
  const saved = pane(page).locator('[data-run-result]').first()
  await expect(saved).toContainText(malwareIn('infected.png'))
  await expect(page.getByText(malwareIn('infected.png'))).toHaveCount(1)
  await expect(saved.locator('[data-run-file]')).toHaveText([/total\.png/, /checkout\.log/])
  await expect(chosen).toHaveCount(0)
  expect(world.writes.map((w) => [w.line.replace(/results\/[0-9a-f-]+/, 'results/:id'), (w.body as { file?: string }).file])).toEqual([
    [`POST ${PLAN_RUN_API}/${RUN_2}/items/${ITEM.third}/results`, undefined],
    ...['total.png', 'infected.png', 'checkout.log'].map((name) => [`POST ${RESULTS_API}/:id/files`, name]),
  ])

  // Nothing is read before it is asked for: every read is in the audit log.
  const reads = () => requestsTo(api, /\/plan-runs\/[0-9a-f-]+\/files\//)
  await expect(failedResult(page)).toContainText('Not scanned')
  expect(reads()).toEqual([])
  await failedResult(page).getByRole('button', { name: 'basket-total.png', exact: true }).click()
  await expect(failedResult(page).getByRole('img', { name: 'basket-total.png' })).toBeVisible()
  await expect.poll(() => failedResult(page).getByRole('img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(480)
  await networkQuiet(page, api)
  expect(reads()).toEqual([`GET ${PLAN_RUN_API}/${RUN_2}/files/${FILE.shot}`])
  const downloads = page.waitForEvent('download')
  await failedResult(page).getByRole('button', { name: 'checkout-service-2026-09-18.log', exact: true }).click()
  expect((await downloads).suggestedFilename()).toBe('checkout-service-2026-09-18.log')

  await failedResult(page).getByRole('button', { name: 'Remove basket-total.png' }).click()
  await page.getByTestId('run-file-remove').getByRole('button', { name: 'Remove' }).click()
  await expect(failedResult(page).locator('[data-run-file]')).toHaveCount(1)
  expect(world.writes.slice(-1)[0].line).toBe(`DELETE ${PLAN_RUN_API}/${RUN_2}/files/${FILE.shot}`)
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-5 a defect from a failed result: filled in, refused once for the same title, linked and taken off', async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`)
  await openCase(page, ACTIVE_CASE)
  const offered = (n: number) => pane(page).locator(`[data-run-result="${n}"]`).getByRole('button', { name: /^(Create defect|Link a defect)$/ })
  await expect(offered(2), 'a result that passed has nothing to raise').toHaveCount(0)
  await expect(offered(1)).toHaveCount(2)
  await openCase(page, 6)
  const failed = failedResult(page)
  await expect(failed.locator(`[data-run-defect="${DEFECT.waits}"]`)).toContainText('Waiting for approval')
  await expect(failed.getByRole('link', { name: 'The total is off by one cent' })).toHaveAttribute('href', `/defects?defect=${DEFECT.waits}`)

  await failed.getByRole('button', { name: 'Create defect' }).click()
  const form = page.getByTestId('run-defect-form')
  await expect(form.getByLabel('Title')).toHaveValue(tmCaseTitle(6))
  await expect(form.getByLabel('Description')).toHaveValue(/2\. Compare the total with the receipt \(failed\)[\s\S]*Files on the result: basket-total\.png/)
  await expect(form).toContainText('It is added to the Defects page.')
  await form.getByLabel('File it in Jira too (project PAY)').check()
  await expect(form).toContainText('A QA lead approves it in Inbox › Approvals first. The Jira issue is filed then.')
  await form.getByLabel('Title').fill('The total is off by one cent')
  await form.getByRole('button', { name: 'Create defect' }).click()
  await expect(form.getByRole('alert')).toHaveText('This result already has an open defect with this title.')
  await expect(page.getByText('This result already has an open defect with this title.')).toHaveCount(1)
  await form.getByLabel('Title').fill('Rounding of the basket total')
  await form.getByRole('button', { name: 'Create defect' }).click()
  await expect(page.getByText('Defect created. It waits for a QA lead to approve it.')).toBeVisible()
  await expect(failed.locator('[data-run-defect]')).toHaveCount(2)
  expect(world.writes.slice(-1)).toEqual([{
    line: `POST ${RESULTS_API}/${FAILED_RESULT}/defects`,
    body: { title: 'Rounding of the basket total', description: expect.stringContaining('Test case:'), component: 'Checkout', severity: 'P2', file_in_jira: true },
  }])

  await failed.getByRole('button', { name: 'Link a defect' }).click()
  const link = page.getByTestId('run-defect-link')
  await expect(link.locator('[data-run-linkable]')).toHaveCount(2)
  await expect(link.locator(`[data-run-linkable="${DEFECT.filed}"]`)).toContainText('Linked to another result of this test case')
  await link.getByRole('searchbox', { name: 'Search open defects' }).fill('PAY-214')
  await link.getByRole('button', { name: 'Search' }).click()
  await expect(link.locator('[data-run-linkable]')).toHaveCount(1)
  await link.getByRole('button', { name: 'Link', exact: true }).click()
  const filed = failed.locator(`[data-run-defect="${DEFECT.filed}"]`)
  await expect(filed.getByRole('link', { name: 'PAY-214' })).toHaveAttribute('href', 'https://jira.example.com/browse/PAY-214')
  await filed.getByRole('button', { name: /^Take .* off the result$/ }).click()
  await page.getByTestId('run-defect-unlink').getByRole('button', { name: 'Take off' }).click()
  await expect(filed).toHaveCount(0)
  expect(world.writes.slice(-2)).toEqual([
    { line: `POST ${RESULTS_API}/${FAILED_RESULT}/defects/link`, body: { defect_id: DEFECT.filed } },
    { line: `DELETE ${RESULTS_API}/${FAILED_RESULT}/defects/${DEFECT.filed}`, body: null },
  ])
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test("TM-5 a TESTER's defect always waits for a QA lead, and what others added is not theirs to remove", async ({ page }) => {
  const { world, api, errors } = await open(page, `${PLANS}&planRun=${RUN_2}`, { user: TESTER })
  await openCase(page, 6)
  await expect(failedResult(page).getByRole('button', { name: /^(Remove|Take) / })).toHaveCount(0)
  await failedResult(page).locator('input[type="file"]').setInputFiles(upload('mine.png'))
  await expect(page.getByText('mine.png attached')).toBeVisible()
  await expect(failedResult(page).getByRole('button', { name: /^Remove / })).toHaveCount(1)
  await failedResult(page).getByRole('button', { name: 'Create defect' }).click()
  const form = page.getByTestId('run-defect-form')
  await expect(form).toContainText('A QA lead approves it in Inbox › Approvals first.')
  await form.getByLabel('Title').fill('Half typed')
  await page.getByRole('button', { name: tmCaseTitle(ACTIVE_CASE) }).click()
  await expect(page.getByTestId('run-result-discard')).toContainText('Discard the defect you have not created?')
  await page.getByTestId('run-result-discard').getByRole('button', { name: 'Keep editing' }).click()
  await form.getByRole('button', { name: 'Create defect' }).click()
  await expect(page.getByText('Defect created. It waits for a QA lead to approve it.')).toBeVisible()
  expect(world.writes.map((w) => w.line)).toEqual([`POST ${RESULTS_API}/${FAILED_RESULT}/files`, `POST ${RESULTS_API}/${FAILED_RESULT}/defects`])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-5 Inbox › My executions: what is assigned to me, and the run opens at that test case', async ({ page }) => {
  watchNativeDialogs(page)
  const world = planRunsWorld({ user: TESTER, mine: [ITEM.second, ITEM.third] })
  const { api, errors } = await openRollout(page, '/my-failures', {
    handlers: [...world.handlers, ...inboxHandlers()], ready: (p) => p.locator('[data-page-header] h1'), user: TESTER, flags: ON,
  })
  const tab = page.getByRole('tab', { name: /My executions/ })
  await expect(tab).toHaveText(/My executions\s*1/)
  await tab.click()
  await expect(page.getByRole('button', { name: tmCaseTitle(2) })).toBeVisible()
  await expect(page.getByRole('button', { name: tmCaseTitle(6) })).toHaveCount(0)
  await page.getByRole('radio', { name: 'All in open runs' }).click()
  await expect(page.getByRole('button', { name: tmCaseTitle(6) })).toBeVisible()
  expect(requestsTo(api, MY_EXECUTIONS_API).every((line) => line.includes('project_id='))).toBe(true)
  await page.getByRole('button', { name: tmCaseTitle(2) }).click()
  await expect(pane(page)).toHaveAttribute('data-run-execution', ITEM.second)
  await expect(page).toHaveURL(new RegExp(`planRun=${RUN_2}`))
  await pane(page).getByRole('button', { name: 'Pass all steps' }).click()
  await pane(page).getByRole('button', { name: 'Save', exact: true }).click()
  await expect(progress(page)).toHaveText('4 of 4 run: 2 passed, 1 failed, 1 blocked')
  await networkQuiet(page, api)
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

for (const blocking of [false, true]) {
  test(`TM-5 a release's gate lists its test plan runs: ${blocking ? 'they count' : 'for information'}`, async ({ page }) => {
    watchNativeDialogs(page)
    const { handlers } = releasesHandlers()
    const manualRuns = {
      enabled: true, blocking, truncated: false,
      runs: [{
        run_id: RUN_2, name: 'Run 2', number: 2, state: 'closed', plan_id: 'plan-1', plan_name: TM_PLAN_NAME, environment_name: 'Staging',
        closed_at: '2026-09-22T08:00:00Z', counts: { total: 4, not_run: 0, passed: 3, failed: 1, blocked: 0, skipped: 0 },
      }],
    }
    const { api, errors } = await openRollout(page, `/releases/${RELEASE.active}`, {
      handlers: [[/^\/api\/v1\/releases\/[^/]+\/manual-runs$/, () => manualRuns], ...handlers], ready: (p) => p.locator('[data-gate-panel]'),
    })
    const shown = page.locator('[data-gate-manual-runs]')
    await expect(shown).toContainText('4 of 4 run: 3 passed, 1 failed')
    await expect(shown).toContainText(blocking ? 'The gate policy counts them' : 'For information: the gate policy does not count them.')
    await expect(shown.getByRole('link', { name: `${TM_PLAN_NAME}, Run 2` })).toHaveAttribute('href', `${PLANS}&planRun=${RUN_2}`)
    await networkQuiet(page, api)
    assertHermetic(api, errors)
  })
}

test('TM-5 a TESTER records and cannot reopen', async ({ page }) => {
  const { api, errors } = await open(page, `${PLANS}&planRun=${RUN_1}`, { user: TESTER })
  await expect(page.locator('[data-plan-run] [data-run-state]')).toHaveText('Closed')
  await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
  await networkQuiet(page, api)
  await expect(page.getByRole('button', { name: 'Reopen' })).toHaveCount(0)
  await page.getByRole('button', { name: 'All plans' }).click()
  await page.getByRole('button', { name: 'Run 2', exact: true }).click()
  await openCase(page, 6)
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
  // The files and the defects of a result are there to read, and nothing to add or take off.
  await openCase(page, 6)
  await expect(failedResult(page).locator('[data-run-file]')).toHaveCount(2)
  await expect(failedResult(page).locator('[data-run-defect]')).toHaveCount(1)
  await networkQuiet(page, api)
  await expect(failedResult(page).getByRole('button', { name: /^(Attach files|Create defect|Link a defect|Remove .*|Take .*)$/ })).toHaveCount(0)
  await expect(failedResult(page).getByRole('button', { name: 'Download basket-total.png' })).toBeVisible()
  expect(world.writes).toEqual([])
  assertHermetic(api, errors)
})
