/**
 * The `/settings` index (UX redesign P5): one line per page, its name and what
 * it is for. Both cut with an ellipsis when they run out of room, which JSDOM
 * cannot measure. The P5 baselines showed "Jira, Splunk, OCP, Slack, Te…" in
 * CI's DejaVu Sans: the name column was 192 px, the name 201.
 *
 * At 1280 and 1440 px, as a QA lead (every group), no name and no description
 * is cut, and the index never scrolls sideways.
 *
 * Hermetic and fail closed (`production-pages.ts`): every request is mocked.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, expectNoHorizontalOverflow, networkQuiet, openRollout } from '../lib/rollout'
import { LAYOUT } from '../visual/production/fixtures'

/** Every truncated text in the index whose content is wider than its box. */
async function cutTexts(page: Page): Promise<string[]> {
  return page.locator('[data-settings-index] a > span').evaluateAll((spans) =>
    spans.filter((s) => s.scrollWidth > s.clientWidth).map((s) => `${s.textContent} (${s.scrollWidth} > ${s.clientWidth})`),
  )
}

for (const width of [1280, 1440]) {
  test(`at ${width} px, every settings page's name and purpose fit on their line`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const { api, errors } = await openRollout(page, '/settings', {
      handlers: LAYOUT,
      ready: (p) => p.locator('[data-settings-index]'),
    })
    await networkQuiet(page, api)
    // The fonts the cut is measured in, not the fallback before they load.
    await page.evaluate(() => document.fonts.ready)
    // Not vacuous: all seven groups, every page's two texts.
    const items = page.locator('[data-settings-index-item]')
    expect(await items.count()).toBeGreaterThan(20)
    expect(await page.locator('[data-settings-index] a > span').count()).toBe((await items.count()) * 2)
    expect(await cutTexts(page)).toEqual([])
    await expectNoHorizontalOverflow(page, `/settings at ${width} px`)
    assertHermetic(api, errors)
  })
}

// Issue 999: "Typing 'keys' in the settings filter leaves only the key pages."
test('the filter: "keys" leaves My API keys and Streaming API keys; no match offers to clear it', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  const { api, errors } = await openRollout(page, '/settings', { handlers: LAYOUT, ready: (p) => p.locator('[data-settings-index]') })
  await networkQuiet(page, api)
  const items = page.locator('[data-settings-index-item]')
  const everything = await items.count()
  expect(everything).toBeGreaterThan(20)

  const filter = page.getByRole('searchbox', { name: 'Filter settings pages' })
  await filter.fill('keys')
  await expect(items.locator('span:first-child')).toHaveText(['My API keys', 'Streaming API keys'])
  await expect(page.locator('[data-settings-index] section h2')).toHaveText(['Account', 'Project'])
  await expect(page.locator('[data-settings-filter-count]')).toHaveText('2 pages')

  await filter.fill('zzqx')
  await expect(items).toHaveCount(0)
  await expect(page.locator('[data-settings-filter-empty]')).toContainText('No settings page matches “zzqx”.')
  await page.locator('[data-settings-filter-empty]').getByRole('button', { name: 'Clear the filter' }).click()
  await expect(filter).toHaveValue('')
  await expect(items).toHaveCount(everything)
  await expectNoHorizontalOverflow(page, '/settings filter')
  assertHermetic(api, errors)
})

test('a group closes from its heading and stays closed for the session (a reload), not for the next one', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  const { api, errors } = await openRollout(page, '/settings', { handlers: LAYOUT, ready: (p) => p.locator('[data-settings-index]') })
  await networkQuiet(page, api)
  const group = page.locator('[data-settings-group="integrations"]')
  const head = group.getByRole('button', { name: 'Integrations' })
  await expect(head).toHaveAttribute('aria-expanded', 'true')
  const pages = await group.locator('[data-settings-index-item]').count()
  expect(pages).toBeGreaterThan(1)

  await head.click()
  await expect(head).toHaveAttribute('aria-expanded', 'false')
  await expect(group.locator('[data-settings-index-item]')).toHaveCount(0)
  await expect(group.locator('[data-settings-group-count]')).toHaveText(`${pages} pages`)
  // The other groups keep their lists.
  await expect(page.locator('[data-settings-group="project"] [data-settings-index-item]').first()).toBeVisible()

  await page.reload()
  await expect(page.locator('[data-settings-index]')).toBeVisible()
  await expect(head).toHaveAttribute('aria-expanded', 'false')
  // Kept in the session's storage only.
  expect(await page.evaluate(() => [sessionStorage.getItem('tl.settings.closed-groups'), localStorage.getItem('tl.settings.closed-groups')])).toEqual(['["integrations"]', null])
  await head.click()
  await expect(group.locator('[data-settings-index-item]')).toHaveCount(pages)
  assertHermetic(api, errors)
})

