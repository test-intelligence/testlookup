/**
 * TM-1 I3, I7 — the copy and the rules of background imports, the list of
 * imports and undo (no React, no fetching). The components render these; the
 * tests import them, so one sentence lives in one place.
 */
import type { CaseImport, CaseImportStatus, CaseImportUndo, ImportMode } from '@/types/test-library'
import { formatCompactDateTime, formatNumber } from '@/utils/formatters'
import { countedAs, outcomeLabel, outcomesOf, rowCount, type OutcomeChip } from './importCasesModel'

/** What the direct import takes (`IMPORT_MAX_BYTES`): a larger file goes to the background at once. */
export const DIRECT_MAX_BYTES = 5 * 1024 * 1024
/** How often a job in progress is read again. */
export const IMPORT_POLL_MS = 2000
export const IMPORTS_PAGE = 10
export const IMPORT_ROWS_PAGE = 100

export const UPLOADING_TEXT = 'Uploading the file…'
export const WAITING_TEXT = 'Waiting to start…'
export const STOPPING_TEXT = 'Stopping…'
export const LEAVE_CHECK_TEXT = 'This file is large, so it is checked in the background. You can leave this page: the result waits here for 24 hours.'
export const LEAVE_IMPORT_TEXT = 'You can leave this page: the import goes on, and Earlier imports below says how it ended.'
export const CANCEL_CHECK_LABEL = 'Cancel the check'
export const CANCEL_IMPORT_LABEL = 'Cancel the import'
export const CANCEL_UNDO_LABEL = 'Cancel the undo'
export const DISCARD_LABEL = 'Discard'
export const REPORT_LABEL = 'Download the report'
export const EARLIER_TITLE = 'Earlier imports'
export const MORE_IMPORTS_LABEL = 'Show more imports'
export const MORE_ROWS_LABEL = 'Show more rows'
export const UNDO_LABEL = 'Undo'
export const UNDO_CONFIRM_LABEL = 'Undo the import'
export const UNDO_ADMIN_TEXT = 'Only an administrator can undo it: it set statuses too.'
export const ACTION_FAILED = 'That did not work. Try again.'
export const ROWS_FAILED = 'The rows could not be loaded. Try again.'

const cases = (n: number) => `${formatNumber(n)} test ${n === 1 ? 'case' : 'cases'}`

export function isLiveStatus(status: CaseImportStatus | null | undefined): boolean {
  return status === 'queued' || status === 'running'
}

/** The import, its check or its undo is in progress. */
export function isLive(job: CaseImport | null | undefined): boolean {
  return Boolean(job) && (isLiveStatus(job?.status) || isLiveStatus(job?.undo?.status))
}

export function modeOf(job: Pick<CaseImport, 'mode'>): ImportMode {
  return job.mode === 'upsert' ? 'upsert' : 'create'
}

/** How many cases an import changed. */
export function changedCount(job: Pick<CaseImport, 'summary'>): number {
  return (job.summary.created ?? 0) + (job.summary.updated ?? 0)
}

/** 0 to 100, or null while the size is not known (a check still counts the rows). */
export function percentDone(job: Pick<CaseImport, 'done_rows' | 'total_rows'>): number | null {
  if (!job.total_rows) return null
  return Math.min(100, Math.floor((job.done_rows / job.total_rows) * 100))
}

/** "12,400 rows checked" · "Importing: 12,400 of 50,000 rows" (scenarios, of a feature file). */
export function progressText(job: CaseImport): string {
  if (job.cancelling) return STOPPING_TEXT
  if (job.status === 'queued' && job.done_rows === 0) return WAITING_TEXT
  const counted = countedAs(job.format, job.file_name)
  if (job.kind === 'check') return `Checking the file: ${rowCount(job.done_rows, counted)} checked`
  return `Importing: ${formatNumber(job.done_rows)} of ${rowCount(job.total_rows ?? 0, counted)}`
}

/** Why a check or an import is not whole: "The import was cancelled. The 4,000 test cases already imported stay as they are." */
export function stoppedLine(job: Pick<CaseImport, 'status' | 'kind' | 'error'>): string | null {
  const cancelled = job.status === 'cancelled' ? `The ${job.kind === 'check' ? 'check' : 'import'} was cancelled.` : ''
  return [cancelled, job.error ?? ''].filter(Boolean).join(' ') || null
}

export function undoProgressText(undo: CaseImportUndo): string {
  if (undo.cancelling) return STOPPING_TEXT
  if (undo.status === 'queued' && undo.done_rows === 0) return WAITING_TEXT
  return `Undoing: ${formatNumber(undo.done_rows)} of ${cases(undo.total_rows ?? 0)}`
}

/** The chips over a background import's rows: the counts are the server's, the rows come page by page. */
export function summaryChips(job: Pick<CaseImport, 'summary' | 'mode'>, applied: boolean): OutcomeChip[] {
  const counts = job.summary as unknown as Record<string, number | undefined>
  const chips: OutcomeChip[] = [
    { id: 'all', label: 'All', count: job.summary.rows },
    ...outcomesOf(applied, modeOf(job)).map((id) => ({ id, label: outcomeLabel(id), count: counts[id] ?? 0 })),
  ]
  if (job.summary.skipped > 0) chips.push({ id: 'skipped', label: outcomeLabel('skipped'), count: job.summary.skipped })
  return chips
}

/** The Result cell: "17 added · 2 updated · 3 not imported" (what is zero is left out, but never everything). */
export function importResult(job: Pick<CaseImport, 'summary'>): string {
  const { summary } = job
  const created = summary.created ?? 0
  const updated = summary.updated ?? 0
  const unchanged = summary.unchanged ?? 0
  const rest = Math.max(0, summary.rows - created - updated - unchanged)
  const parts = [
    created || !updated ? `${formatNumber(created)} added` : '',
    updated ? `${formatNumber(updated)} updated` : '',
    unchanged ? `${formatNumber(unchanged)} unchanged` : '',
    rest ? `${formatNumber(rest)} not imported` : '',
  ]
  return parts.filter(Boolean).join(' · ')
}

/** "Undone Sep 18, 12:10 by Lena Marsh: 17 deprecated, 2 restored, 1 left as it is"; null while one is in progress or none was started. */
export function undoneLine(undo: CaseImportUndo | null): string | null {
  if (!undo || isLiveStatus(undo.status)) return null
  const head = undo.status === 'succeeded' ? 'Undone' : undo.status === 'cancelled' ? 'Undo cancelled' : 'Undo stopped'
  const by = undo.requested_by ? ` by ${undo.requested_by}` : ''
  const parts = [`${formatNumber(undo.deprecated)} deprecated`, `${formatNumber(undo.restored)} restored`]
  if (undo.skipped > 0) parts.push(`${formatNumber(undo.skipped)} left as ${undo.skipped === 1 ? 'it is' : 'they are'}`)
  return `${head} ${formatCompactDateTime(undo.finished_at ?? undo.requested_at)}${by}: ${parts.join(', ')}`
}

/** What the undo will do, in the question before it. */
export function undoQuestion(job: Pick<CaseImport, 'summary'>): string {
  const created = job.summary.created ?? 0
  const updated = job.summary.updated ?? 0
  const parts: string[] = []
  if (created > 0) parts.push(`The ${cases(created)} it added ${created === 1 ? 'is' : 'are'} deprecated.`)
  if (updated > 0) parts.push(`The ${cases(updated)} it updated ${updated === 1 ? 'goes' : 'go'} back to the earlier version.`)
  parts.push('A test case that was changed after the import stays as it is.')
  return parts.join(' ')
}

export function undoToast(undo: CaseImportUndo): string {
  const parts = [`${cases(undo.deprecated)} deprecated`, `${formatNumber(undo.restored)} restored`]
  return `The import was undone: ${parts.join(', ')}`
}

export function reportFileName(job: Pick<CaseImport, 'file_name'>): string {
  return `import-report-${job.file_name.replace(/\.[^.]+$/, '').replace(/[^\w.-]+/g, '-') || 'import'}.csv`
}

/** The `code` of a structured refusal (`{ code, message }`), else null. */
export function refusalCode(error: unknown): string | null {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null | undefined)?.response?.data?.detail
  const code = detail && typeof detail === 'object' ? (detail as { code?: unknown }).code : null
  return typeof code === 'string' ? code : null
}
