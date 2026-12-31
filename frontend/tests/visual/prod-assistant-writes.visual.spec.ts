/**
 * TM-8, every theme, each region the container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-plan-delete`: an open test plan and the question before it is deleted;
 *  - `tm-plan-delete-refused`: the server's reason why a plan with results stays, with Archive plan;
 *  - `mcp-approval-case-edit`: an assistant's edit of a test case: the request in one sentence, who asked, the time left,
 *    and the before and after table.
 *
 * Fixtures: `planDeleteWorld()`, `approvalWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a
 * local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import {
  APPROVAL_ID, APPROVAL_SENTENCE, approvalWorld, EMPTY_PLAN, planDeleteWorld,
} from './production/fixtures-assistant-writes'
import { TM_PLAN_NAME } from './production/fixtures-in-page-b'
import { LIBRARY_USERS } from './production/fixtures-test-library'

test.use(PINNED_TALL)

const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

for (const theme of THEMES) {
  test(`deleting a test plan, asked and refused — ${theme}`, async ({ page }) => {
    const world = planDeleteWorld()
    const { api, errors } = await openRollout(page, '/test-management?tab=plans', {
      theme, handlers: world.handlers, user: LIBRARY_USERS.QA_LEAD, flags: { test_case_lifecycle_v2: true },
      ready: (p) => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
    })
    const card = (name: string) => page.locator('.card').filter({ has: page.getByRole('heading', { name, exact: true }) })
    const ask = async (name: string) => {
      await page.getByRole('heading', { name, exact: true }).click()
      await card(name).getByRole('button', { name: 'Delete', exact: true }).click()
      await expect(card(name).getByTestId('plan-delete')).toBeVisible()
    }
    await ask(EMPTY_PLAN.name)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-plan-delete', theme, card(EMPTY_PLAN.name))

    await ask(TM_PLAN_NAME)
    await card(TM_PLAN_NAME).getByRole('button', { name: 'Delete plan' }).click()
    await expect(card(TM_PLAN_NAME).getByTestId('plan-delete-refused')).toBeVisible()
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-plan-delete-refused', theme, card(TM_PLAN_NAME))
    assertHermetic(api, errors)
  })

  test(`an assistant's edit of a test case waits for approval — ${theme}`, async ({ page }) => {
    const { api, errors } = await openRollout(page, `/mcp-approvals/${APPROVAL_ID}`, {
      theme, handlers: approvalWorld().handlers, ready: (p) => p.getByRole('heading', { name: APPROVAL_SENTENCE, level: 1 }),
    })
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'mcp-approval-case-edit', theme, page.locator('[data-mcp-write-approval]'))
    assertHermetic(api, errors)
  })
}
