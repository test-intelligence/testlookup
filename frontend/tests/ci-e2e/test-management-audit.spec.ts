/**
 * TM-4 A1 / A2, hermetic, desktop: the Audit tab of Test cases.
 *
 *  - a QA lead opens an entry and reads the old and the new value of each field, then follows its name to the case;
 *  - the filters go to the server, and an export that is too large for a direct file is written in the background: the
 *    tab starts it with the same filters, says when it is ready, and downloads it through a one-time link;
 *  - a tester reads the entries and is not offered the export.
 *
 * Fixtures: `auditTrailWorld()` (`fixtures-audit-trail.ts`).
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, expectNoHorizontalOverflow, networkQuiet, openRollout } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import {
  AUDIT_API, AUDIT_DIGEST, AUDIT_EXPORT_API, AUDIT_JOBS_API, AUDIT_TICKET_API, AUDIT_TICKET_LINK, auditTrailWorld, entryId,
} from '../visual/production/fixtures-audit-trail'
import { LIBRARY_USERS, tmCaseId, tmCaseTitle, type LibraryRole } from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

async function open(page: Page, role: LibraryRole = 'QA_LEAD') {
  const world = auditTrailWorld({ role })
  const opened = await openRollout(page, '/test-management?tab=audit', {
    handlers: world.handlers, user: LIBRARY_USERS[role], flags: { test_case_lifecycle_v2: true },
    ready: (p) => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
  })
  await expect(page.locator('[data-audit-entry]')).toHaveCount(4)
  return { world, ...opened }
}

test('an entry opens to its old and new values, and its name opens the case', async ({ page }) => {
  const { api, errors } = await open(page)
  const row = page.locator(`[data-audit-entry="${entryId(1)}"]`)
  await row.getByRole('button', { name: 'Show old and new values' }).click()
  const detail = page.locator(`[data-audit-detail="${entryId(1)}"]`)
  await expect(detail.locator('[data-audit-changes] > li')).toHaveCount(4)
  await expect(detail).toContainText('Pay with a saved card')
  await expect(detail).toContainText('checkout, smoke')
  await expect(detail).toContainText('Checkout asks for the code now')
  await expect(detail).not.toContainText('Is automated')
  await expectNoHorizontalOverflow(page, 'an opened audit entry')

  // A status from a file: from what, to what, and which file.
  await page.locator(`[data-audit-entry="${entryId(2)}"]`).click()
  await expect(detail).toHaveCount(0)
  await expect(page.locator(`[data-audit-detail="${entryId(2)}"]`)).toContainText('Draft to Active')
  // What is gone has nothing to open.
  await expect(page.locator(`[data-audit-entry="${entryId(4)}"] a`)).toHaveCount(0)

  await row.getByRole('link', { name: tmCaseTitle(0) }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(tmCaseId(0))
  await expect(page.locator('[data-case-panel]').getByRole('heading', { name: tmCaseTitle(0) })).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('a large export is written in the background with the filters of the list', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await page.getByLabel('Entity type').selectOption('test_case')
  await page.getByLabel('From').fill('2026-09-01')
  await expect(page.locator('[data-audit-entry]')).toHaveCount(3)

  // The one-time link is a file: the page stays where it is.
  await page.route((url) => url.pathname === AUDIT_TICKET_LINK.split('?')[0], (route) => route.fulfill({
    status: 200, body: 'id\r\n', headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="test-management-audit.csv"' },
  }))
  const saved = page.waitForEvent('download')
  await page.locator('[data-audit-export-format="csv"]').click()
  const status = page.locator('[data-audit-background]')
  await expect(status).toBeVisible()
  await expect(status.locator('[data-audit-sha256]')).toHaveText(AUDIT_DIGEST)
  await expect(status.locator('[data-audit-checkpoint]')).toContainText('Newest signed checkpoint: 17')
  expect((await saved).suggestedFilename()).toBe('test-management-audit.csv')

  const filters = { entity_type: 'test_case', from: '2026-09-01T00:00:00.000Z' }
  expect(world.writes).toEqual([
    { line: `POST ${AUDIT_JOBS_API}?project_id=${PROJECT_ID}`, body: { format: 'csv', ...filters } },
    { line: `POST ${AUDIT_TICKET_API}`, body: null },
  ])
  const queryOf = (path: string) => {
    const lines = world.reads.map((read) => read.line).filter((line) => line.startsWith(`GET ${path}?`))
    return Object.fromEntries(new URL(lines[lines.length - 1].slice(4), 'http://x').searchParams)
  }
  expect(queryOf(AUDIT_API)).toMatchObject({ ...filters, project_id: PROJECT_ID })
  expect(queryOf(AUDIT_EXPORT_API)).toEqual({ ...filters, project_id: PROJECT_ID, format: 'csv' })
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('a tester reads the entries and has no export', async ({ page }) => {
  const { api, errors } = await open(page, 'TESTER')
  await expect(page.locator('[data-audit-filters]')).toBeVisible()
  await expect(page.locator('[data-audit-export]')).toHaveCount(0)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
