/**
 * TM-4 A1 / A2 — the Audit tab's filters and export copy (no React, no
 * fetching). The tab (`AuditTab`) renders these; its test imports them.
 *
 * The vocabularies below are what the product WRITES to the test-management
 * audit trail (`audit_event` callers and the suite sync). They only fill the
 * filter lists: the table shows whatever action a row carries, in its own
 * words. A backend test reads these two lists and fails when the product
 * writes a word that is not in them
 * (backend/tests/regression/test_test_management_writes_are_audited.py).
 */
import type { AuditExportFormat, AuditExportManifest, AuditLogFilters } from '@/services/testManagementService'
import { formatNumber } from '@/utils/formatters'

export const AUDIT_ENTITY_TYPES = [
  'test_case', 'test_plan', 'test_plan_item', 'test_strategy', 'automation_case',
  'test_suite', 'suite_membership', 'suite_owner', 'suite_review', 'duplicate_candidate',
  'test_baseline', 'test_plan_run', 'test_plan_run_item', 'test_environment', 'requirement', 'test_case_folder',
  'test_case_field', 'test_case_template', 'shared_steps', 'project',
] as const

export const AUDIT_ACTIONS = [
  'created', 'updated', 'imported', 'commented',
  'request_review', 'claim_review', 'withdraw_review', 'unclaim', 'approve', 'reject', 'request_changes',
  'activate', 'flag_stale', 'revise', 'deprecate', 'reinstate', 'archive', 'retired',
  'ai_generated', 'ai_reviewed', 'generation_accepted', 'generation_rejected', 'dismiss_stale',
  'generated_test_requested', 'pytest_delivery_authorized',
  'added', 'removed', 'executed', 'repinned', 'restored', 'version_labelled',
  'requirement_linked', 'requirement_unlinked', 'requirement_look_up_changed', 'superseded',
  'promote', 'confirm_retirement', 'unlink_managed_case', 'sync_deleted',
  'cases_added', 'closed', 'reopened', 'file_attached', 'file_removed',
  'defect_created', 'defect_linked', 'defect_unlinked',
  'signed', 'signatures_required', 'signatures_not_required',
  'deleted', 'set_default', 'moved', 'renamed', 'reordered', 'assigned', 'cleared', 'reviewed', 'merged', 'dismissed',
] as const

/** The server refuses more than 20 actions in one filter. */
export const AUDIT_MAX_ACTIONS = 20

/** `request_review` → "Request review"; an unknown value is humanised the same way. */
export function auditWord(value: string): string {
  const text = value.replace(/_/g, ' ').trim()
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : value
}

export const AUDIT_ACTION_OPTIONS = AUDIT_ACTIONS.map((value) => ({ value, label: auditWord(value) }))

export interface AuditFilterState {
  entityType: string
  actions: string[]
  actorId: string
  /** `YYYY-MM-DD` as a date input writes it; '' = no bound. */
  fromDate: string
  toDate: string
}

export const EMPTY_AUDIT_FILTERS: AuditFilterState = { entityType: '', actions: [], actorId: '', fromDate: '', toDate: '' }

export const AUDIT_RANGE_TEXT = 'From must not be later than To.'
export const AUDIT_EXPORT_FAILED = 'The audit trail could not be exported. Try again.'
export const AUDIT_EXPORT_NEEDS_PROJECT = 'Choose one project to export its audit trail.'
export const AUDIT_EXPORT_HELP =
  'The file holds every entry the filters select. Each download is recorded in the settings audit log.'
export const AUDIT_DIGEST_HELP =
  'The digest is computed over the entries as JSON, in file order. A CSV cell that starts like a formula is written inert, so check a digest against the JSON file.'

export function hasAuditFilters(state: AuditFilterState): boolean {
  return Boolean(state.entityType || state.actions.length || state.actorId || state.fromDate || state.toDate)
}

/** Local midnight of `YYYY-MM-DD`, moved by `addDays`; null for anything a date input would not write. */
function localDay(value: string, addDays = 0): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (!match) return null
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + addDays)
  return Number.isNaN(date.getTime()) ? null : date
}

/** True when both days are set and From is after To (the request is not sent; the tab says why). */
export function rangeIsInvalid(state: AuditFilterState): boolean {
  const from = localDay(state.fromDate)
  const to = localDay(state.toDate)
  return Boolean(from && to && from.getTime() > to.getTime())
}

/**
 * The filters as the API reads them. Both days are whole LOCAL days: `from` is
 * the start of the From day (inclusive) and `to` the start of the day AFTER
 * the To day (the API's `to` is exclusive), so "To 24 Dec" includes the 24th.
 */
export function auditQuery(state: AuditFilterState): AuditLogFilters {
  const from = localDay(state.fromDate)
  const to = localDay(state.toDate, 1)
  return {
    ...(state.entityType ? { entity_type: state.entityType } : {}),
    ...(state.actions.length ? { action: state.actions } : {}),
    ...(state.actorId ? { actor_id: state.actorId } : {}),
    ...(from ? { from: from.toISOString() } : {}),
    ...(to ? { to: to.toISOString() } : {}),
  }
}

/** "1,204 entries exported to test-management-audit.csv." (a count the browser could not read is left out). */
export function exportedLine(manifest: AuditExportManifest, fileName: string): string {
  if (manifest.rows === null) return `The audit trail was exported to ${fileName}.`
  return `${formatNumber(manifest.rows)} ${manifest.rows === 1 ? 'entry' : 'entries'} exported to ${fileName}.`
}

/** "Signed checkpoint 17" with its hash, or that the audit table has none yet (null when the headers were unreadable). */
export function checkpointLine(manifest: AuditExportManifest): string | null {
  if (manifest.sha256 === null) return null
  if (!manifest.sealSeq) return 'No signed checkpoint covers the audit table yet.'
  return `Newest signed checkpoint: ${manifest.sealSeq}${manifest.sealHash ? ` (${manifest.sealHash})` : ''}`
}

export const AUDIT_EXPORT_FORMATS: readonly { id: AuditExportFormat; label: string; mime: string }[] = [
  { id: 'csv', label: 'CSV', mime: 'text/csv;charset=utf-8' },
  { id: 'json', label: 'JSON', mime: 'application/json' },
]
