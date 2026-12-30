/** TM-4 A4: answers of `/admin/maintenance/audit-integrity`, shared by the vitests and the browser specs. */
import type { AuditIntegrity, AuditIntegrityProblem, AuditIntegrityTable } from '@/types/auditIntegrity'

export const AUDIT_INTEGRITY_API = '/api/v1/admin/maintenance/audit-integrity'

/** No check has run yet. */
export const INTEGRITY_NEVER: AuditIntegrity = { sealing: true, running: false, started_at: null, error: null, last: null }

export const integrityTable = (table: string, over: Partial<AuditIntegrityTable> = {}): AuditIntegrityTable => ({
  table, checkpoints: 12, entries_covered: 1204, entries_not_yet_covered: 3, covered_through: null,
  problem_count: over.problems?.length ?? 0, problems: [], ...over,
})

export const integrityChecked = (at: string, tables: AuditIntegrityTable[]): AuditIntegrity => ({
  ...INTEGRITY_NEVER,
  last: { checked_at: at, intact: tables.every((table) => table.problem_count === 0), tables },
})

/** Every table matches. */
export const integrityGood = (at: string): AuditIntegrity =>
  integrityChecked(at, [
    integrityTable('settings_audit_log'),
    integrityTable('access_audit_logs', { entries_covered: 88, entries_not_yet_covered: 0 }),
    integrityTable('test_case_audit_logs', { entries_covered: 18240 }),
    integrityTable('identity_events'),
    integrityTable('test_signatures', { checkpoints: 0, entries_covered: 0, entries_not_yet_covered: 0 }),
  ])

export const MISSING: AuditIntegrityProblem = {
  seq: 7, problem: 'rows_missing', message: '2 of 418 entries are missing.',
  from: '2026-09-17T09:00:00Z', to: '2026-09-17T10:00:00Z',
}

/** Two records of test management were deleted in the database. */
export const integrityBroken = (at: string): AuditIntegrity =>
  integrityChecked(at, [
    integrityTable('settings_audit_log'),
    integrityTable('test_case_audit_logs', { entries_covered: 18240, problems: [MISSING] }),
  ])
