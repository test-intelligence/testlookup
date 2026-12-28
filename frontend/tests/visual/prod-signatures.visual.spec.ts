/**
 * TM-4 A5 electronic signatures, every theme, each region the in-page container itself, blurred, at `PINNED_TALL`:
 *
 *  - `tm-signature-approve`: the approval of a test case with what it means and the password;
 *  - `tm-signature-run-close`: closing a run, with the results that are signed and the server's refusal;
 *  - `tm-signatures`: a closed run with its signatures, the newest on content that changed since, the older from before a reopening.
 *
 * Fixtures: `signaturesWorld()`. Baselines come from `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { opened } from '../lib/inPage'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion, type MockedApi, type Theme } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { isoAgo, USER } from './production/fixtures'
import { tmCaseId } from './production/fixtures-in-page-b'
import { planRunsWorld, RUN_1, RUN_2 } from './production/fixtures-plan-runs'
import { RIGHT, signature, signaturesWorld } from './production/fixtures-signatures'
import { OWN_CASE, testCaseEditingWorld } from './production/fixtures-test-case-editing'

test.use(PINNED_TALL)

const ON = { test_case_lifecycle_v2: true, test_plan_runs: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })

async function shot(page: Page, api: MockedApi, name: string, theme: Theme, selector: string) {
  await networkQuiet(page, api)
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
  await visualRegion(page, name, theme, page.locator(selector))
}

for (const theme of THEMES) {
  test(`signing the approval of a test case — ${theme}`, async ({ page }) => {
    const world = signaturesWorld(testCaseEditingWorld({ lifecycleV2: true }))
    const { api, errors } = await openRollout(page, '/test-management', { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: ON })
    await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(OWN_CASE)}"]:not([data-in-page-row])`).click()
    const pane = page.locator('[data-case-panel]')
    await pane.getByRole('button', { name: 'Request review', exact: true }).click()
    await pane.getByRole('button', { name: 'Approve my case…' }).click()
    const form = opened(page, 'Approve my case')
    await form.getByLabel('Reason').fill('Covered by the checkout walkthrough')
    await form.getByLabel('Meaning').selectOption({ label: 'Approved' })
    await form.getByLabel('Password', { exact: true }).fill(RIGHT)
    await expect(page.getByText('Moved to Review requested', { exact: true })).toHaveCount(0, { timeout: 10_000 })
    await networkQuiet(page, api)
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
    await visualRegion(page, 'tm-signature-approve', theme, form)
    assertHermetic(api, errors)
  })

  test(`closing a run with a signature, and a signed run — ${theme}`, async ({ page }) => {
    const world = signaturesWorld(planRunsWorld(), {
      resultMeanwhile: true,
      signed: { [RUN_1]: [
        signature({ action: 'close', meaning: 'verified', signer_name: 'Lena Lead', signed_at: isoAgo(4), content_matches: false }),
        signature({ action: 'close', meaning: 'reviewed', method: 'totp', signer_name: 'Lena Lead', signed_at: isoAgo(9), content_matches: null }),
      ] },
    })
    const { api, errors } = await openRollout(page, `/test-management?tab=plans&planRun=${RUN_2}`, { theme, handlers: world.handlers, ready: tmReady, user: USER, flags: ON })
    await page.getByRole('button', { name: 'Close run' }).click()
    const form = page.getByTestId('plan-run-close')
    await form.getByLabel('Meaning').selectOption({ label: 'Verified' })
    await form.getByLabel('Password', { exact: true }).fill(RIGHT)
    await form.getByRole('button', { name: 'Sign and close run' }).click()
    await expect(form.getByRole('alert')).toBeVisible()
    await shot(page, api, 'tm-signature-run-close', theme, '[data-testid="plan-run-close"]')

    await page.goto(`/test-management?tab=plans&planRun=${RUN_1}`)
    await expect(page.locator('[data-signature]')).toHaveCount(2)
    await shot(page, api, 'tm-signatures', theme, '[data-plan-run]')
    assertHermetic(api, errors)
  })
}
