/**
 * TM-2 E4 — the background export's rules and copy (no React, no fetching).
 * `useCaseExportJob` and the Export menu render these; the tests import them,
 * so one sentence lives in one place.
 */
import type { CaseExportFilters, CaseExportJob, CaseExportKind } from '@/services/caseExportJobService'
import { formatCompactDateTime, formatNumber } from '@/utils/formatters'

/** How often a queued or running export is read again. */
export const CASE_EXPORT_POLL_MS = 2000

export const BACKGROUND_HEADING = 'Background export'
export const BACKGROUND_STARTED =
  'This export is too large to download directly, so it is being prepared in the background. The download starts when it is ready.'
/** The plain workbook is not written in the background: the all-fields one is, and the toast says so. */
export const BACKGROUND_STARTED_ALL_FIELDS = `${BACKGROUND_STARTED} The file is the "Excel, all fields" workbook.`
export const BACKGROUND_NEEDS_PROJECT =
  'This export is too large to download directly. Choose one project to export it in the background, or narrow the filters.'
export const BACKGROUND_BUSY_TEXT = 'An export is being prepared in the background'
export const BACKGROUND_PREPARING = 'Preparing the file. You can keep working; the download starts when it is ready.'
export const BACKGROUND_FAILED = 'The export failed. Start it again.'
export const BACKGROUND_START_FAILED = 'The export could not be started. Try again.'
export const BACKGROUND_DOWNLOAD_FAILED = 'The download could not be started. Try again.'
export const BACKGROUND_DOWNLOAD_LABEL = 'Download'

const LIST_FILTERS = ['status', 'test_type', 'priority', 'custom_field'] as const
const TEXT_FILTERS = ['search', 'owner', 'automation', 'requirement', 'folder', 'suite_name'] as const

/** The list read's params as a job's body: only the filters, lists as lists, nothing empty. */
export function caseExportFilters(params?: Record<string, unknown>): CaseExportFilters {
  const filters: CaseExportFilters = {}
  if (!params) return filters
  for (const name of LIST_FILTERS) {
    const given = params[name]
    const values = (Array.isArray(given) ? given : [given])
      .filter((value) => value != null && String(value).trim() !== '')
      .map(String)
    if (values.length) filters[name] = values
  }
  for (const name of TEXT_FILTERS) {
    const given = params[name]
    if (typeof given === 'string' && given.trim()) filters[name] = given
  }
  if (filters.folder && params.subfolders === false) filters.subfolders = false
  if (typeof params.ai_generated === 'boolean') filters.ai_generated = params.ai_generated
  return filters
}

/** The format a background export writes for a menu option (`excel`, the plain workbook, becomes all-fields). */
export function backgroundFormat(optionId: string): string {
  if (optionId === 'excel') return 'xlsx-v2'
  return optionId.startsWith('history-') ? optionId.slice('history-'.length) : optionId
}

/** The parts of a refusal's `detail` this flow acts on. */
export interface ExportRefusal {
  code: string | null
  message: string | null
  jobId: string | null
}

export function exportRefusal(detail: unknown): ExportRefusal {
  if (typeof detail === 'string') return { code: null, message: detail.trim() || null, jobId: null }
  const given = (detail ?? {}) as { code?: unknown; message?: unknown; job_id?: unknown }
  return {
    code: typeof given.code === 'string' ? given.code : null,
    message: typeof given.message === 'string' && given.message.trim() ? given.message.trim() : null,
    jobId: typeof given.job_id === 'string' ? given.job_id : null,
  }
}

export function isLive(job: Pick<CaseExportJob, 'status'> | null | undefined): boolean {
  return job?.status === 'queued' || job?.status === 'running'
}

/** A finished export whose file can still be downloaded. */
export function isReady(job: Pick<CaseExportJob, 'status' | 'file_name'> | null | undefined): boolean {
  return job?.status === 'succeeded' && Boolean(job.file_name)
}

/** The export the menu shows on return: one in progress first, else the newest finished or failed one. */
export function currentExport(jobs: readonly CaseExportJob[]): CaseExportJob | null {
  return jobs.find(isLive) ?? jobs.find((job) => isReady(job) || job.status === 'failed') ?? null
}

const NOUNS: Record<CaseExportKind, [string, string]> = {
  cases: ['case', 'cases'], history: ['version', 'versions'], audit: ['audit entry', 'audit entries'],
}

export function rowsText(job: Pick<CaseExportJob, 'kind' | 'row_count'>): string {
  const count = job.row_count ?? 0
  const [one, many] = NOUNS[job.kind] ?? NOUNS.cases
  return `${formatNumber(count)} ${count === 1 ? one : many}`
}

export function readyToast(job: Pick<CaseExportJob, 'kind' | 'row_count'>): string {
  return `The export is ready: ${rowsText(job)}. The download has started.`
}

/** `ready until Sep 18, 11:50` (local time); '' without a readable time. */
export function readyUntil(expiresAt: string | null): string {
  if (!expiresAt || Number.isNaN(new Date(expiresAt).getTime())) return ''
  return `ready until ${formatCompactDateTime(expiresAt)}`
}

/** The line under the heading; null when there is nothing to say (no export, or one that expired). */
export function statusLine(job: CaseExportJob | null): string | null {
  if (!job) return null
  if (isLive(job)) return BACKGROUND_PREPARING
  if (isReady(job)) return [rowsText(job), readyUntil(job.expires_at)].filter(Boolean).join(' · ')
  if (job.status === 'failed') return job.error?.trim() || BACKGROUND_FAILED
  return null
}
