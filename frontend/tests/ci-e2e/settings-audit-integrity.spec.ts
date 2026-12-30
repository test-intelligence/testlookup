/**
 * TM-4 A4: "Check of the audit records" on `/settings/audit`, hermetic. An administrator checks the records: the card
 * waits for the worker's answer and names the period that lost records. Where no checkpoints are written, the card says
 * so and never that the records match.
 *
 * Harness: `tests/lib/production-pages.ts` (fail closed, pinned clock). Fixtures: `src/test/auditIntegrityMocks.ts`.
 */
import { expect, test, type Page } from '@playwright/test'
import { AUDIT_INTEGRITY_API, INTEGRITY_NEVER, integrityBroken } from '../../src/test/auditIntegrityMocks'
import { AUDIT_PROTECTION_API, PROTECTION_NEW } from '../../src/test/auditProtectionMocks'
import type { AuditIntegrity } from '../../src/types/auditIntegrity'
import { assertHermetic, openProductionPage, respond } from '../lib/production-pages'
import { expectNoHorizontalOverflow } from '../lib/rollout'
import { NOW, PROJECT_ID, USER } from '../visual/production/fixtures'
import { AUDIT_PAGE } from '../visual/production/fixtures-runs-failures'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US' })

const user = { ...USER, role: 'ADMIN' }

async function open(page: Page, first: AuditIntegrity) {
  let state = first
  let started = 0
  const opened = await openProductionPage(page, '/settings/audit', {
    theme: 'signal', now: NOW, me: user, user, projectId: PROJECT_ID,
    handlers: [
      [AUDIT_PROTECTION_API, () => PROTECTION_NEW],
      [AUDIT_INTEGRITY_API, () => {
        // The worker is done by the time the card reads again.
        if (state.running) state = integrityBroken(NOW.toISOString())
        return state
      }],
      [`${AUDIT_INTEGRITY_API}/check`, () => {
        started += 1
        state = { ...state, running: true, started_at: NOW.toISOString() }
        return respond(202, state)
      }, 'POST'],
      ...AUDIT_PAGE,
    ],
    ready: (p) => p.getByRole('heading', { level: 1, name: 'Audit Dashboard' }),
  })
  return { ...opened, card: page.locator('[data-audit-integrity]'), started: () => started }
}

test('an administrator checks the records and reads which period lost some', async ({ page }) => {
  const { api, errors, card, started } = await open(page, INTEGRITY_NEVER)
  await expect(card.locator('[data-integrity-state="plain"]')).toBeVisible()
  await card.getByRole('button', { name: 'Check now' }).click()
  await expect(card).toContainText('The check is running.')
  const records = card.locator('[data-integrity-table="test_case_audit_logs"]')
  await expect(records).toContainText('2 of 418 entries are missing.')
  await expect(card.locator('[data-integrity-state="warning"]')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Check now' })).toBeEnabled()
  expect(started()).toBe(1)
  await expectNoHorizontalOverflow(page, 'the check of the audit records')
  assertHermetic(api, errors)
})

test('without checkpoints the card says that nothing can be compared', async ({ page }) => {
  const { api, errors, card } = await open(page, { ...INTEGRITY_NEVER, sealing: false })
  await expect(card).toContainText('AUDIT_SEAL_ENABLED')
  await expect(card).not.toContainText('match')
  assertHermetic(api, errors)
})
