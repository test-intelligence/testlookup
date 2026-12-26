/**
 * TM-5 test plan runs, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-plan-runs`: a plan's runs, the open one shown in the plan and the closed one with older results, and the form
 *    of the next run over them;
 *  - `tm-plan-run`: one run with a result of every kind, and test cases it does not have yet;
 *  - `tm-plan-run-result`: a test case of it with a step passed and one failed, the result that follows, and what was
 *    recorded before;
 *  - `tm-plan-run-reopen`: a closed run and the reason it is reopened for.
 *
 * Fixtures: `planRunsWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { USER } from './production/fixtures'
import { TM_PLAN_NAME, tmCaseTitle } from './production/fixtures-in-page-b'
import { ACTIVE_CASE } from './production/fixtures-test-case-editing'
import { planRunsWorld } from './production/fixtures-plan-runs'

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

    await page.getByRole('button', { name: 'All plans' }).click()
    await page.getByRole('button', { name: 'Imported results' }).click()
    await page.getByRole('button', { name: 'Reopen', exact: true }).click()
    await expect(page.locator('[data-plan-run-item]')).toHaveCount(1)
    await shot('tm-plan-run-reopen', '[data-plan-run]')
    assertHermetic(api, errors)
  })
}
