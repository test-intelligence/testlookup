/**
 * TM-5 test plan runs, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-plan-runs`: a plan's runs, the open one shown in the plan and the closed one with older results, and the form
 *    of the next run over them;
 *  - `tm-plan-run`: one run with a result of every kind, and test cases it does not have yet;
 *  - `tm-plan-run-result`: a test case of it with a step passed and one failed, the result that follows, and what was
 *    recorded before;
 *  - `tm-plan-run-files`: a failed result with a screenshot opened in the page, a log, the defect it has, and the open
 *    defects it can be linked to;
 *  - `tm-plan-run-defect`: the form of a new defect, filled in from the result;
 *  - `tm-plan-run-reopen`: a closed run and the reason it is reopened for;
 *  - `tm-plan-run-assign`: the run's list while its test cases are assigned, two of them ticked;
 *  - `tm-plan-run-report`: a run's report, with its chart and every section;
 *  - `tm-environments`: the project's environments, one of them asked about before it is deleted;
 *  - `inbox-my-executions`: the Inbox tab with the test cases assigned to the reader;
 *  - `releases-gate-manual-runs`: a release's test plan runs in its gate, counted by the policy.
 *
 * Fixtures: `planRunsWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { USER } from './production/fixtures'
import { TM_PLAN_NAME, tmCaseTitle } from './production/fixtures-in-page-b'
import { ACTIVE_CASE } from './production/fixtures-test-case-editing'
import { ITEM, planRunsWorld, RUN_1, RUN_2, TOM } from './production/fixtures-plan-runs'
import { inboxHandlers } from './production/fixtures-pages'
import { RELEASE, releasesHandlers } from './production/fixtures-releases'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_plan_runs: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

for (const theme of THEMES) {
  test(`a plan's runs, one of them, a result step by step and a closed run — ${theme}`, async ({ page }) => {
    const world = planRunsWorld({ newCases: 2 })
    const { api, errors } = await openRollout(page, '/test-management?tab=plans', { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: ON })
    const shot = async (name: string, selector: string) => {
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, name, theme, page.locator(selector))
    }
    await page.getByRole('heading', { name: TM_PLAN_NAME }).click()
    await page.locator('[data-plan-views]').getByRole('button', { name: 'Runs' }).click()
    await page.getByRole('button', { name: 'Start a run' }).click()
    await expect(page.locator('[data-plan-run-row]')).toHaveCount(2)
    await shot('tm-plan-runs', '[data-plan-runs]')
    await page.getByRole('button', { name: 'Cancel' }).click()

    await page.getByRole('button', { name: 'Run 2', exact: true }).click()
    await expect(page.locator('[data-plan-run-item]')).toHaveCount(4)
    await shot('tm-plan-run', '[data-plan-run]')

    await page.getByRole('button', { name: tmCaseTitle(ACTIVE_CASE) }).click()
    const pane = page.locator('[data-run-execution]')
    await pane.getByRole('group', { name: 'Step 1' }).getByRole('button', { name: 'Passed' }).click()
    await pane.getByRole('group', { name: 'Step 2' }).getByRole('button', { name: 'Failed' }).click()
    await pane.getByLabel('Note for step 2').fill('The badge shows 0')
    await shot('tm-plan-run-result', '[data-run-execution]')
    await pane.getByRole('button', { name: 'Close test case' }).click()
    await page.getByTestId('run-result-discard').getByRole('button', { name: 'Discard' }).click()

    await page.getByRole('button', { name: tmCaseTitle(6) }).click()
    const failed = pane.locator('[data-run-result="3"]')
    await failed.getByRole('button', { name: 'basket-total.png', exact: true }).click()
    await expect(failed.getByRole('img', { name: 'basket-total.png' })).toBeVisible()
    await failed.getByRole('button', { name: 'Link a defect' }).click()
    await expect(failed.locator('[data-run-linkable]')).toHaveCount(2)
    await shot('tm-plan-run-files', '[data-run-result="3"]')
    await page.getByTestId('run-defect-link').getByRole('button', { name: 'Close' }).click()
    await failed.getByRole('button', { name: 'basket-total.png', exact: true }).click()
    await failed.getByRole('button', { name: 'Create defect' }).click()
    await failed.getByLabel('File it in Jira too (project PAY)').check()
    await shot('tm-plan-run-defect', '[data-run-result="3"]')
    await failed.getByRole('button', { name: 'Cancel' }).click()

    await page.getByRole('button', { name: 'All plans' }).click()
    await page.getByRole('button', { name: 'Imported results' }).click()
    await page.getByRole('button', { name: 'Reopen', exact: true }).click()
    await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
    await shot('tm-plan-run-reopen', '[data-plan-run]')
    assertHermetic(api, errors)
  })

  test(`assigning test cases, the report of a run and the environments — ${theme}`, async ({ page }) => {
    const world = planRunsWorld({ mine: [ITEM.basket] })
    const { api, errors } = await openRollout(page, `/test-management?tab=plans&planRun=${RUN_2}`, {
      theme, handlers: world.handlers, ready: tmReady, user: USER, flags: ON,
    })
    const shot = async (name: string, selector: string) => {
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, name, theme, page.locator(selector))
    }
    await page.getByRole('button', { name: 'Assign', exact: true }).click()
    await page.getByLabel(`Tick ${tmCaseTitle(6)}`).check()
    await page.getByLabel(`Tick ${tmCaseTitle(3)}`).check()
    await page.locator('[data-plan-run-assign]').getByLabel('To').selectOption(TOM.name)
    await shot('tm-plan-run-assign', '[data-plan-run]')

    await page.locator('[data-plan-run-views]').getByRole('button', { name: 'Report' }).click()
    await expect(page.locator('[data-plan-run-report] [data-chart-frame]')).toHaveAttribute('data-chart-state', 'ready')
    await shot('tm-plan-run-report', '[data-plan-run-report]')

    await page.getByRole('button', { name: 'All plans' }).click()
    await page.getByRole('button', { name: 'Environments' }).click()
    await page.locator('[data-test-environment]').filter({ hasText: 'Staging' }).getByRole('button', { name: 'Delete' }).click()
    await shot('tm-environments', '[data-test-environments]')
    assertHermetic(api, errors)
  })

  test(`my executions in the Inbox — ${theme}`, async ({ page }) => {
    const world = planRunsWorld({ mine: [ITEM.second, ITEM.third] })
    const { api, errors } = await openRollout(page, '/my-failures?tab=executions', {
      theme, handlers: [...world.handlers, ...inboxHandlers()], ready: (p) => p.locator('[data-page-header] h1'), flags: ON,
    })
    await page.getByRole('radio', { name: 'All in open runs' }).click()
    await expect(page.locator('[data-my-executions] tbody tr')).toHaveCount(2)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'inbox-my-executions', theme, page.getByRole('region', { name: 'My executions' }))
    assertHermetic(api, errors)
  })

  test(`a release's test plan runs in its gate — ${theme}`, async ({ page }) => {
    const { handlers } = releasesHandlers()
    const counts = { total: 24, not_run: 0, passed: 21, failed: 2, blocked: 1, skipped: 0 }
    const row = { plan_id: 'plan-1', plan_name: TM_PLAN_NAME, closed_at: '2026-09-18T08:00:00Z', state: 'closed', counts }
    const runs = [
      { ...row, run_id: RUN_2, name: 'Run 2', number: 2, environment_name: 'Staging' },
      { ...row, run_id: RUN_1, name: 'Run 1', number: 1, environment_name: 'Chrome on Windows', state: 'open', closed_at: null, counts: { ...counts, not_run: 6, passed: 18, failed: 0, blocked: 0 } },
    ]
    const { api, errors } = await openRollout(page, `/releases/${RELEASE.active}`, {
      theme, handlers: [[/^\/api\/v1\/releases\/[^/]+\/manual-runs$/, () => ({ enabled: true, blocking: true, truncated: false, runs })], ...handlers],
      ready: (p) => p.locator('[data-gate-panel]'),
    })
    await expect(page.locator('[data-gate-manual-runs] li')).toHaveCount(2)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'releases-gate-manual-runs', theme, page.locator('[data-gate-manual-runs]'))
    assertHermetic(api, errors)
  })
}
