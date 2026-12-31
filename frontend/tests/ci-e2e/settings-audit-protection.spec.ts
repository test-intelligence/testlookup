/**
 * TM-4 A6: "Protection in the database" on `/settings/audit`, hermetic. An administrator turns it on, and off again
 * with a reason; a refusal is shown in the card; a QA lead sees no card and the page asks nothing for one.
 *
 * Harness: `tests/lib/production-pages.ts` (fail closed, pinned clock). Fixtures: `src/test/auditProtectionMocks.ts`.
 */
import { expect, test, type Page } from '@playwright/test'
import { watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, openProductionPage, respond, type ApiHandlers } from '../lib/production-pages'
import { expectNoHorizontalOverflow, networkQuiet, requestsTo } from '../lib/rollout'
import { AUDIT_PROTECTION_API, PROTECTION_NEW } from '../../src/test/auditProtectionMocks'
import type { AuditProtection } from '../../src/types/auditProtection'
import { NOW, PROJECT_ID } from '../visual/production/fixtures'
import { AUDIT_PAGE } from '../visual/production/fixtures-runs-failures'
import { ADMIN, QA_LEAD } from '../visual/production/fixtures-search'

test.use({ viewport: { width: 1280, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const BUSY = 'The audit tables are in use right now. Nothing was changed. Try again in a moment.'

async function open(page: Page, user: typeof ADMIN = ADMIN) {
  watchNativeDialogs(page)
  let state: AuditProtection = PROTECTION_NEW
  let busy = false
  const sent: unknown[] = []
  const handlers: ApiHandlers = [
    [AUDIT_PROTECTION_API, () => state],
    [
      AUDIT_PROTECTION_API,
      (request) => {
        const body = request.route.request().postDataJSON() as { enabled: boolean; reason: string | null }
        sent.push(body)
        if (busy) return respond(409, { detail: BUSY })
        state = { ...state, status: body.enabled ? 'on' : 'off', changed_at: NOW.toISOString(), changed_by: 'Ada Admin', reason: body.reason }
        return state
      },
      'PUT',
    ],
    ...AUDIT_PAGE,
  ]
  const opened = await openProductionPage(page, '/settings/audit', {
    theme: 'signal', now: NOW, me: user, user, projectId: PROJECT_ID, handlers,
    ready: (p) => p.getByRole('heading', { level: 1, name: 'Audit dashboard' }),
  })
  return { ...opened, sent, card: page.locator('[data-audit-protection]'), setBusy: (value: boolean) => { busy = value } }
}

test('an administrator turns the protection on, and off again with a reason', async ({ page }) => {
  const { api, errors, sent, card, setBusy } = await open(page)
  const state = card.locator('[data-protection-state]')
  await expect(state).toHaveText('Off.')
  await card.getByRole('button', { name: 'Turn on' }).click()
  await expect(state).toHaveText(/^On\. Turned on Sep 18, \d\d:\d\d by Ada Admin\.$/)

  await card.getByRole('button', { name: 'Turn off' }).click()
  const form = card.getByRole('region', { name: 'Turn off the protection' })
  const confirm = form.getByRole('button', { name: 'Turn off' })
  await expect(confirm).toBeDisabled()
  await form.getByRole('textbox').fill('Repair of a wrong import')
  await expectNoHorizontalOverflow(page)

  setBusy(true)
  await confirm.click()
  await expect(card.getByRole('alert')).toHaveText(BUSY)
  await expect(page.getByText(/status code/)).toHaveCount(0)
  await expect(state).toHaveText(/^On\./)
  setBusy(false)
  await confirm.click()
  await expect(state).toHaveText(/^Off\. Turned off Sep 18, \d\d:\d\d by Ada Admin: Repair of a wrong import$/)
  await expect(form).toHaveCount(0)
  await expect(card.getByRole('alert')).toHaveCount(0)
  const off = { enabled: false, reason: 'Repair of a wrong import' }
  expect(sent).toEqual([{ enabled: true, reason: null }, off, off])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('a QA lead sees no card, and the page asks nothing for it', async ({ page }) => {
  const { api, errors, card } = await open(page, QA_LEAD)
  await networkQuiet(page, api)
  await expect(card).toHaveCount(0)
  expect(requestsTo(api, AUDIT_PROTECTION_API)).toEqual([])
  assertHermetic(api, errors)
})
