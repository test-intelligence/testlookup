import { expect, test } from '@playwright/test'
import { openProductionPage, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { NOW, PROJECT_ID } from '../visual/production/fixtures'
import { AUDIT_API, auditEntries, auditTrailWorld, entryId } from '../visual/production/fixtures-audit-trail'
import { retentionExportWorld } from '../visual/production/fixtures-retention-b'
import { usersInPageWorld, UM_USERS } from '../visual/production/fixtures-in-page-b'
import { ADMIN } from '../visual/production/fixtures-releases'

// Persisted value from projectStore.ts (importing the store would load Vite's
// browser-only API client in the Playwright Node process).
const ALL_PROJECTS_ID = 'all'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'America/Chicago', locale: 'en-US', reducedMotion: 'reduce' })

test('TL-20: retention preview states the complete UTC cutoff across years without executing a purge', async ({ page }) => {
  const world = retentionExportWorld({ role: 'ADMIN' })
  const path = `/api/v1/projects/${PROJECT_ID}/retention-policy/preview`
  const handler = world.handlers.find(([matcher, , method]) => matcher === path && method === 'POST')
  if (!handler) throw new Error('Retention fixture must implement the preview endpoint')
  const original = handler[1]
  const handlers: ApiHandlers = [
    [path, request => ({ ...original(request) as object, cutoffs: {
      raw_events: '2026-12-31T23:59:59-06:00', runs: '2025-12-29T21:13:00Z',
      artifacts: '2024-02-29T00:00:00Z', audit: '2019-12-31T15:13:00-06:00',
    } }), 'POST'],
    ...world.handlers,
  ]
  const { api, errors } = await openRollout(page, '/settings/retention', {
    handlers, user: world.user, ready: p => p.getByRole('heading', { name: 'Retention & purge', level: 1 }),
  })
  await page.getByRole('button', { name: 'Preview purge', exact: true }).click()
  for (const cutoff of ['2027-01-01 05:59:59 UTC', '2025-12-29 21:13:00 UTC', '2024-02-29 00:00:00 UTC', '2019-12-31 21:13:00 UTC']) {
    await expect(page.getByText(cutoff, { exact: true })).toBeVisible()
  }
  await networkQuiet(page, api)
  expect(requestsTo(api, path)).toHaveLength(1)
  expect(api.seen.filter(line => /^POST .*\/(purge|execute)(\?|$)/.test(line))).toEqual([])
  assertHermetic(api, errors)
})

test('TL-14: audit rows identify the record, name changed fields and distinguish missing historical details', async ({ page }) => {
  const world = auditTrailWorld()
  const items = auditEntries()
  items[0] = { ...items[0], reason: null }
  items[3] = { ...items[3], old_values: null, new_values: null, details: null }
  const { api, errors } = await openRollout(page, '/test-management?tab=audit', {
    handlers: [[AUDIT_API, () => ({ items, total: items.length, page: 1, pages: 1, size: 25 })], ...world.handlers],
    ready: p => p.locator('[data-audit-entry]').first(),
  })
  const changed = page.locator(`[data-audit-entry="${entryId(1)}"]`)
  await expect(changed).toContainText(items[0].entity_id)
  await expect(changed).toContainText('title')
  await expect(changed).toContainText('priority')
  await expect(page.locator(`[data-audit-entry="${entryId(4)}"]`)).toContainText('No change details recorded')
  await changed.getByRole('button', { name: 'Show old and new values' }).click()
  await expect(page.locator(`[data-audit-detail="${entryId(1)}"]`)).toContainText('Pay with a saved card')
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

for (const scope of [PROJECT_ID, ALL_PROJECTS_ID]) {
  test(`TL-21: project membership initializes from ${scope === PROJECT_ID ? 'the active project' : 'All Projects without sending the sentinel'}`, async ({ page }) => {
    const world = usersInPageWorld()
    const { api, errors } = await openProductionPage(page, '/users?tab=project-members', {
      handlers: world.handlers, user: ADMIN, me: ADMIN, projectId: scope, now: NOW, theme: 'signal',
      ready: p => p.getByLabel('Select Project:'),
    })
    const select = page.getByLabel('Select Project:')
    await expect(select).toHaveValue(scope === PROJECT_ID ? PROJECT_ID : '')
    await networkQuiet(page, api)
    const members = `/api/v1/projects/${PROJECT_ID}/members`
    if (scope === ALL_PROJECTS_ID) {
      expect(requestsTo(api, /\/members$/)).toEqual([])
      await select.selectOption(PROJECT_ID)
    }
    await expect(page.locator('tbody').getByText(UM_USERS.priya.full_name ?? '', { exact: true })).toBeVisible()
    await networkQuiet(page, api)
    expect(requestsTo(api, members).length).toBeGreaterThan(0)
    expect(api.seen.filter(line => /project_id=all(?:&|$)|\/projects\/all\//.test(line))).toEqual([])
    expect(world.writes).toEqual([])
    assertHermetic(api, errors)
  })
}
