import type { AuditIntegrity } from '@/types/auditIntegrity'
import { getData, postData } from './http'

/** TM-4 A4: the check of the audit records against their signed checkpoints (instance ADMIN only). */
export const auditIntegrityService = {
  read: () => getData<AuditIntegrity>('/api/v1/admin/maintenance/audit-integrity'),

  /** Start a check in the worker, or join the one at work. The card shows a refusal, so the shared toast stays away. */
  check: () => postData<AuditIntegrity>('/api/v1/admin/maintenance/audit-integrity/check', {}, { suppressToast: true }),
}
