import { expect, test } from '@playwright/test'

const gallery = new URL('../../../samples/email-reports/index.html', import.meta.url).href

for (const width of [320, 390, 1440]) {
  test(`the actual run emails fit a ${width}px comparison without scaling`, async ({ page }) => {
    await page.setViewportSize({ width, height: 880 })
    await page.goto(gallery)
    const selectors = page.getByRole('combobox')
    await expect(selectors.nth(0)).toHaveValue('viewer')
    await expect(selectors.nth(1)).toHaveValue('qa-lead')

    const frame = page.frameLocator('iframe').nth(0)
    const message = frame.locator('body')
    await expect(message).toContainText('90.0%')
    await expect(message).not.toContainText('test_discount_applied_once')
    await selectors.nth(0).selectOption('qa-lead')
    await expect(message).toContainText('test_discount_applied_once')
    await expect(message).toContainText('December Checkout')
    await expect(message).toContainText('Discount and payment retry regressions')

    const previewWidth = await page.locator('iframe').first().evaluate(el => el.clientWidth)
    const dimensions = await message.evaluate(() => ({
      viewport: window.innerWidth,
      document: document.documentElement.scrollWidth,
    }))
    expect(dimensions.viewport).toBe(previewWidth)
    expect(dimensions.document).toBeLessThanOrEqual(previewWidth)
    await page.getByText('Compare report sections', { exact: false }).click()
    await expect(page.getByText('Both roles receive the same sections')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}

test('the consolidated comparison opens the report for each selected role', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(gallery)
  await page.getByRole('link', { name: 'Multi-project summary' }).click()
  const viewer = page.frameLocator('iframe').first().locator('body')
  await expect(viewer).toContainText('Orders API')
  await expect(viewer).toContainText('91.8%')
  await expect(viewer).not.toContainText('Fulfillment')
  await page.getByRole('combobox').first().selectOption('qa-lead')
  await expect(viewer).toContainText('Fulfillment')
  await expect(viewer).toContainText('Checkout Web')
  await page.getByRole('link', { name: 'Open mixed-role email' }).click()
  await expect(page.locator('body')).toContainText('Orders API')
  await expect(page.locator('body')).toContainText('Payments')
  await expect(page.locator('body')).not.toContainText('Fulfillment')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
