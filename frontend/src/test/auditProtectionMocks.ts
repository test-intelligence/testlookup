/** TM-4 A6: answers of `/settings/audit-protection`, shared by the vitests and the browser specs. */
import type { AuditProtection } from '@/types/auditProtection'

export const AUDIT_PROTECTION_API = '/api/v1/settings/audit-protection'

/** A new installation, or one that was just upgraded. */
export const PROTECTION_NEW: AuditProtection = {
  status: 'off', unprotected: [], lifted: false, changed_at: null, changed_by: null, reason: null,
}

export const protectionOn = (at: string, by = 'Ada Admin'): AuditProtection => ({
  ...PROTECTION_NEW, status: 'on', changed_at: at, changed_by: by,
})

/** Turned on here, then switched off for two tables in the database. */
export const protectionLifted = (at: string): AuditProtection => ({
  ...protectionOn(at), status: 'incomplete', lifted: true, unprotected: ['test_case_audit_logs', 'test_case_versions'],
})
