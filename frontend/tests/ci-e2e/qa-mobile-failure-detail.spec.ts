import { expect, test } from '@playwright/test'
import { assertHermetic, networkQuiet, openRollout } from '../lib/rollout'
import { RUN_ID } from '../visual/production/fixtures'
import { runAnalysisWorld } from '../visual/production/fixtures-in-page'

test.use({ viewport: { width: 390, height: 844 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

test('TL-22: failure detail stays inside a phone viewport before and after expansion', async ({ page }) => {
  const world = runAnalysisWorld()
  const { api, errors } = await openRollout(page, `/runs/${RUN_ID}?tab=tests`, {
    handlers: world.handlers,
    ready: p => p.locator('[data-primary] table'),
  })
  const ids = await page.locator('[data-test-row]').evaluateAll(rows => rows.map(row => row.getAttribute('data-test-row')))
  const failure = ids.map(id => world.tests.find(t => t.id === id)).find(t => t && ['FAILED', 'BROKEN'].includes(String(t.status)))!
  expect(failure).toBeTruthy()
  await page.locator(`[data-test-row="${failure.id}"]`).click()
  const panel = page.getByRole('complementary', { name: String(failure.test_name), exact: true })
  await expect(panel).toBeVisible()
  for (const expanded of [false, true]) {
    if (expanded) await panel.getByRole('button', { name: 'Expand to full width' }).click()
    const bounds = await panel.boundingBox()
    expect(bounds).not.toBeNull()
    expect(bounds!.x).toBeGreaterThanOrEqual(0)
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390)
    const heading = await panel.getByRole('heading', { name: String(failure.test_name), exact: true }).evaluate(el => ({ width: el.clientWidth, content: el.scrollWidth }))
    expect(heading.content).toBeLessThanOrEqual(heading.width)
    const main = await page.locator('main').evaluate(el => ({
      left: el.scrollLeft, width: el.clientWidth, content: el.scrollWidth,
    }))
    expect(main.left).toBe(0)
    expect(main.content).toBeLessThanOrEqual(main.width)
  }
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
