/**
 * The records of test management and a file that updates its cases, every theme, each region at `PINNED_TALL`, blurred:
 *
 *  - `tm-audit-entry`: the Audit tab with its filters and one entry open, the old and new value of each field under it;
 *  - `tm-import-changes`: the Import preview of a file that updates cases (an administrator), one row open;
 *  - `audit-integrity-problem`: Settings › Audit, a check that found a period in which records are missing.
 *
 * Fixtures: `production/fixtures-audit-trail.ts`, `src/test/auditIntegrityMocks.ts`. Baselines come from
 * `visual-baselines.yml` on Linux, never from a local run.
 */
import { expect, test, type Page } from '@playwright/test'
import { AUDIT_INTEGRITY_API, integrityBroken } from '../../src/test/auditIntegrityMocks'
import { AUDIT_PROTECTION_API, protectionOn } from '../../src/test/auditProtectionMocks'
import { assertHermetic, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { networkQuiet, openRollout } from '../lib/rollout'
import { isoAgo } from './production/fixtures'
import { auditTrailWorld, entryId, importUpdateDryRun } from './production/fixtures-audit-trail'
import { AUDIT_PAGE } from './production/fixtures-runs-failures'
import { IMPORT_FILE_NAME, importCsv, importWorld, LIBRARY_USERS } from './production/fixtures-test-library'

test.use(PINNED_TALL)

const heading = (name: string) => (p: Page) => p.getByRole('heading', { level: 1, name, exact: true })
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())

for (const theme of THEMES) {
  test(`an audit entry with its old and new values — ${theme}`, async ({ page }) => {
    const { api, errors } = await openRollout(page, '/test-management?tab=audit', {
      theme, handlers: auditTrailWorld().handlers, ready: heading('Test Case Management'), user: LIBRARY_USERS.QA_LEAD,
      flags: { test_case_lifecycle_v2: true },
    })
    await page.locator(`[data-audit-entry="${entryId(1)}"]`).click()
    await expect(page.locator('[data-audit-changes] > li')).toHaveCount(4)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-audit-entry', theme, page.locator('[data-audit-filters]').locator('xpath=..'))
    assertHermetic(api, errors)
  })

  test(`a file that updates cases, one row open — ${theme}`, async ({ page }) => {
    const world = importWorld({ role: 'ADMIN', dryRun: importUpdateDryRun() })
    const { api, errors } = await openRollout(page, '/test-management', {
      theme, handlers: world.handlers, ready: heading('Test Case Management'), user: LIBRARY_USERS.ADMIN,
    })
    await page.getByRole('button', { name: 'Import', exact: true }).click()
    const section = page.locator('[data-tm-import]')
    await section.getByRole('radio', { name: /^Update existing cases/ }).check()
    await section.getByRole('checkbox', { name: /^Set the status from the file/ }).check()
    await section.locator('input[type="file"]').setInputFiles({ name: IMPORT_FILE_NAME, mimeType: 'text/csv', buffer: Buffer.from(importCsv(), 'utf8') })
    await expect(section.locator('[data-import-row]')).toHaveCount(5)
    await section.locator('[data-import-row="2"] [data-import-changes-toggle]').click()
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'tm-import-changes', theme, section)
    assertHermetic(api, errors)
  })

  test(`a check that found missing audit records — ${theme}`, async ({ page }) => {
    const { api, errors } = await openRollout(page, '/settings/audit', {
      theme, ready: heading('Audit Dashboard'), user: LIBRARY_USERS.ADMIN,
      handlers: [
        [AUDIT_PROTECTION_API, () => protectionOn(isoAgo(2))],
        [AUDIT_INTEGRITY_API, () => integrityBroken(isoAgo(0, 1))],
        ...AUDIT_PAGE,
      ],
    })
    const card = page.locator('[data-audit-integrity]')
    await expect(card.locator('[data-integrity-state="warning"]')).toBeVisible()
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'audit-integrity-problem', theme, card)
    assertHermetic(api, errors)
  })
}
