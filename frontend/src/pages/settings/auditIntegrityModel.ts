/** The words of the "Audit records check" card on /settings/audit (TM-4 A4). */
import { serverReason } from '@/services/apiErrors'
import type { AuditIntegrity, AuditIntegrityProblem, AuditIntegrityTable } from '@/types/auditIntegrity'
import { formatCompactDateTime, formatNumber } from '@/utils/formatters'
import { TABLE_WORDS, type ProtectionTone } from './auditProtectionModel'

export const INTEGRITY_TEXT = {
  heading: 'Check of the audit records',
  explainer:
    'Every hour TestLookup signs a checkpoint over the new audit records. The check reads all records again and shows ' +
    'each period in which a record was changed, removed or added since.',
  off:
    'Signed checkpoints are off, so there is nothing to compare new audit records with. To turn them on, set ' +
    'AUDIT_SEAL_ENABLED=true for the API and the worker and restart both.',
  none: 'There are no signed checkpoints yet, so there is nothing to compare the records with.',
  check: 'Check now',
  checking: 'Checking…',
  running: 'The check is running. You can leave this page; the result stays here.',
  slow: 'The check has been running for more than two minutes. That is normal with many records. If it does not finish, check that the worker is running.',
  never: 'The audit records have not been checked yet.',
  loadError: 'The result of the last check could not be loaded. Reload the page to try again.',
  couldNotStart: 'The check could not be started. Try again.',
} as const

/** The line under a check at work. */
export function runningText(startedAt: string | null, now: number = Date.now()): string {
  const waited = startedAt ? now - new Date(startedAt).getTime() : 0
  return waited > 2 * 60_000 ? INTEGRITY_TEXT.slow : INTEGRITY_TEXT.running
}

export const tableWords = (table: string): string => {
  const words = TABLE_WORDS[table] ?? table
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** What the last check found, in one line. */
export function integrityLine(state: AuditIntegrity): { text: string; tone: ProtectionTone } {
  if (!state.last) return { text: INTEGRITY_TEXT.never, tone: 'plain' }
  if (state.last.intact && state.last.tables.every((table) => table.checkpoints === 0)) {
    return { text: INTEGRITY_TEXT.none, tone: 'plain' }
  }
  const when = state.last.checked_at ? ` Checked ${formatCompactDateTime(state.last.checked_at)}.` : ''
  if (state.last.intact) return { text: `All records match their checkpoints.${when}`, tone: 'good' }
  const problems = state.last.tables.reduce((sum, table) => sum + table.problem_count, 0)
  const found = problems === 1 ? '1 problem' : `${formatNumber(problems)} problems`
  return { text: `${found} found: some records no longer match their checkpoints.${when}`, tone: 'warning' }
}

export function tableLine(table: AuditIntegrityTable): string {
  if (table.checkpoints === 0) {
    return table.entries_not_yet_covered === 0 ? 'No records yet' : `${formatNumber(table.entries_not_yet_covered)} records, no checkpoint yet`
  }
  const newer = table.entries_not_yet_covered > 0 ? `, ${formatNumber(table.entries_not_yet_covered)} newer ones not covered yet` : ''
  const problems = table.problem_count === 1 ? '1 problem' : `${formatNumber(table.problem_count)} problems`
  return `${formatNumber(table.entries_covered)} records ${table.problem_count === 0 ? 'match' : `checked, ${problems}`}${newer}`
}

/** The period a problem is in: "Sep 18, 10:00 to Sep 18, 11:00". */
export function problemPeriod(problem: AuditIntegrityProblem): string {
  if (!problem.to) return `Checkpoint ${problem.seq}`
  const until = formatCompactDateTime(problem.to)
  return problem.from ? `${formatCompactDateTime(problem.from)} to ${until}` : `Until ${until}`
}

export const integrityRefusal = (error: unknown): string => serverReason(error) || INTEGRITY_TEXT.couldNotStart
