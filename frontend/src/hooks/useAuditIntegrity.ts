import useSWR, { unstable_serialize, useSWRConfig } from 'swr'

import { auditIntegrityService } from '@/services/auditIntegrityService'
import type { AuditIntegrity } from '@/types/auditIntegrity'

/** The answer's SWR key. */
export const AUDIT_INTEGRITY_KEY = ['audit-integrity'] as const
/** How often a check at work is read again. */
export const AUDIT_INTEGRITY_POLL_MS = 3000

/**
 * TM-4 A4: the last check of the audit records, for the card on /settings/audit. Read again only while a check is at
 * work; the interval is a number from the cached answer, as in `useDataUpgrades`.
 */
export function useAuditIntegrity() {
  const { cache } = useSWRConfig()
  const cached = cache.get(unstable_serialize(AUDIT_INTEGRITY_KEY))?.data as AuditIntegrity | undefined
  return useSWR<AuditIntegrity>(AUDIT_INTEGRITY_KEY, () => auditIntegrityService.read(), {
    refreshInterval: cached?.running ? AUDIT_INTEGRITY_POLL_MS : 0,
    revalidateOnFocus: false,
  })
}
