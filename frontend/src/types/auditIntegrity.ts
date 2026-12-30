/** TM-4 A4: the audit records against their signed checkpoints (`GET /api/v1/admin/maintenance/audit-integrity`). */
export interface AuditIntegrityProblem {
  /** The checkpoint that no longer matches. */
  seq: number
  problem: string
  /** What is wrong, in the server's words. */
  message: string
  from: string | null
  to: string | null
}

export interface AuditIntegrityTable {
  table: string
  checkpoints: number
  entries_covered: number
  /** Newer than the last checkpoint: there is nothing to compare them with yet. */
  entries_not_yet_covered: number
  covered_through: string | null
  problem_count: number
  /** The first 100. */
  problems: AuditIntegrityProblem[]
}

export interface AuditIntegrity {
  /** Whether new records get signed checkpoints (`AUDIT_SEAL_ENABLED`, off by default). */
  sealing: boolean
  running: boolean
  started_at: string | null
  /** Why the newest check has no answer. */
  error: string | null
  last: { checked_at: string | null; intact: boolean; tables: AuditIntegrityTable[] } | null
}
