import useSWR from 'swr'

import { auditProtectionService } from '@/services/auditProtectionService'
import type { AuditProtection } from '@/types/auditProtection'

/** The state's SWR key. */
export const AUDIT_PROTECTION_KEY = ['audit-protection'] as const

/** TM-4 A6: whether the database refuses changes to audit records, for the card on /settings/audit. */
export function useAuditProtection() {
  return useSWR<AuditProtection>(AUDIT_PROTECTION_KEY, () => auditProtectionService.read())
}
