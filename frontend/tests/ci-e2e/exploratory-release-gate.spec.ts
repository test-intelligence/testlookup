import { expect, test } from '@playwright/test'
import { assertHermetic, networkQuiet, openRollout } from '../lib/rollout'
import { RELEASE, releasesHandlers } from '../visual/production/fixtures-releases'

test.describe.configure({ retries: 0 })

test('Evaluate gate names the failed test from the evaluation response (#1105)', async ({ page }) => {
  const { handlers } = releasesHandlers()
  const path = `/api/v1/releases/${RELEASE.active}/gate/evaluate`
  let evaluations = 0
  // Only the POST contains test_fail_1. A subsequent list refresh must not
  // be enough to pass this check for the message shown on evaluation.
  const { api, errors } = await openRollout(page, '/releases', {
    ready: p => p.getByRole('heading', { name: 'Releases', level: 1 }),
    handlers: [
      [path, () => {
        evaluations++
        return {
          release_id: RELEASE.active, verdict: 'NO_GO', recorded: true, decision_id: 'decision-1',
          blocking_reasons: ['Rel6Cond::64607f64368e3519 is FAILED'],
          blocking_reasons_display: ['test_fail_1 (Rel6Cond) is FAILED'],
        }
      }, 'POST'],
      ...handlers,
    ],
  })
  const card = page.getByRole('article', { name: /^2026\.11 / })
  await card.getByTestId('release-evaluate').click()
  await expect(page.getByText(/No-Go.*test_fail_1 \(Rel6Cond\) is FAILED/)).toBeVisible()
  await expect(page.getByText(/::[0-9a-f]{16}/i)).toHaveCount(0)
  await networkQuiet(page, api)
  expect(evaluations).toBe(1)
  assertHermetic(api, errors)
})
