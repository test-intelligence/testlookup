import type { AuditProtection } from '@/types/auditProtection'
import { getData, putData } from './http'

/** TM-4 A6: the database's protection of the audit records (instance ADMIN only; a change needs a signed-in person). */
export const auditProtectionService = {
  read: () => getData<AuditProtection>('/api/v1/settings/audit-protection'),

  /** The card shows a refusal as the server's sentence, so the shared toast stays away. */
  turn: (enabled: boolean, reason?: string) =>
    putData<AuditProtection>('/api/v1/settings/audit-protection', { enabled, reason: reason ?? null }, { suppressToast: true }),
}
