/** TM-4 A6: the database's protection of the audit records (`GET /api/v1/settings/audit-protection`). */
export interface AuditProtection {
  /** `incomplete`: the database protects some of the tables and not the others. */
  status: 'on' | 'off' | 'incomplete'
  /** With `incomplete`, the tables without protection. */
  unprotected: string[]
  /** An administrator turned it on, and it was switched off in the database since. */
  lifted: boolean
  /** The last change in TestLookup. */
  changed_at: string | null
  changed_by: string | null
  reason: string | null
}
