/**
 * TM-4 A1 / A2 — the Audit tab's filters, what one entry changed, and the
 * export copy (no React, no fetching). The tab (`AuditTab`) renders these; its
 * test imports them.
 *
 * The vocabularies below are what the product WRITES to the test-management
 * audit trail (`audit_event` callers and the suite sync). They only fill the
 * filter lists: the table shows whatever action a row carries, in its own
 * words. A backend test reads these two lists and fails when the product
 * writes a word that is not in them
 * (backend/tests/regression/test_test_management_writes_are_audited.py).
 */
import type { AuditExportFormat, AuditExportManifest, AuditLogFilters } from '@/services/testManagementService'
import type { CaseExportJob, CaseExportKind } from '@/services/caseExportJobService'
import type { AuditLinkKind, AuditLogEntry } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'

export const AUDIT_ENTITY_TYPES = [
  'test_case', 'test_plan', 'test_plan_item', 'test_strategy', 'automation_case',
  'test_suite', 'suite_membership', 'suite_owner', 'suite_review', 'duplicate_candidate',
  'test_baseline', 'test_plan_run', 'test_plan_run_item', 'test_environment', 'requirement', 'test_case_folder',
  'test_case_field', 'test_case_template', 'shared_steps', 'project',
] as const

export const AUDIT_ACTIONS = [
  'created', 'updated', 'imported', 'status_imported', 'commented',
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
  'The digest is computed over the entries as JSON, in file order. The JSON file is signed: testlookup audit verify-export checks it on any computer, without TestLookup.'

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

/** The background exports this tab shows. */
export const AUDIT_KINDS: readonly CaseExportKind[] = ['audit']

/** What a finished background export says about its file, as the headers of a direct one do. */
export function jobManifest(job: CaseExportJob): AuditExportManifest {
  const seal = job.manifest?.seal
  return {
    rows: job.row_count,
    sha256: job.manifest?.sha256 ?? null,
    sealSeq: seal?.seq != null ? String(seal.seq) : null,
    sealHash: seal?.hash ?? null,
  }
}

export const AUDIT_EXPORT_FORMATS: readonly { id: AuditExportFormat; label: string; mime: string }[] = [
  { id: 'csv', label: 'CSV', mime: 'text/csv;charset=utf-8' },
  { id: 'json', label: 'JSON', mime: 'application/json' },
]

/** The address of each kind of thing, and whether it only opens with that project chosen. */
const LINKS: Record<AuditLinkKind, { to: (id: string) => string; oneProject?: true }> = {
  case: { to: (id) => `tab=cases&case=${id}` },
  plan: { to: (id) => `tab=plans&plan=${id}` },
  run: { to: (id) => `tab=plans&planRun=${id}` },
  requirement: { to: (id) => `tab=requirements&req=${id}`, oneProject: true },
  shared_steps: { to: (id) => `tab=shared-steps&shared=${id}`, oneProject: true },
  baseline: { to: (id) => `tab=baselines&baseline=${id}`, oneProject: true },
  folder: { to: (id) => `tab=cases&folder=${id}`, oneProject: true },
  suite: { to: (id) => `tab=suites&suite=${id}` },
  strategy: { to: () => 'tab=strategy', oneProject: true },
}

/** Where the entry's case, plan, run (and so on) opens; null when there is nothing to open. */
export function auditLink(entry: AuditLogEntry, projectId: string | null): string | null {
  const link = entry.link_kind ? LINKS[entry.link_kind] : undefined
  if (!link || !entry.link_id || (link.oneProject && !projectId)) return null
  return `/test-management?${link.to(encodeURIComponent(entry.link_id))}`
}

/** One value of an entry as a person reads it: text as it is, a list of words with commas, anything else as JSON. */
export function auditValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '(empty)'
  if (typeof value === 'string') return value
  if (typeof value === 'number') return String(value)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (Array.isArray(value)) {
    if (value.length === 0) return '(empty)'
    if (value.every((item) => typeof item === 'string' || typeof item === 'number')) return value.join(', ')
  }
  return JSON.stringify(value, null, 2)
}

export interface AuditChange {
  key: string
  label: string
  /** Absent: the entry keeps no value of that side. */
  before?: string
  after?: string
  long: boolean
}

/** What the entry says changed, field by field. A field that reads the same on both sides is left out. */
export function auditChanges(entry: AuditLogEntry): AuditChange[] {
  const old = entry.old_values ?? {}
  const next = entry.new_values ?? {}
  return [...new Set([...Object.keys(old), ...Object.keys(next)])].flatMap((key) => {
    const before = key in old ? auditValue(old[key]) : undefined
    const after = key in next ? auditValue(next[key]) : undefined
    if (before === after) return []
    const long = [before, after].some((text) => (text?.length ?? 0) > 60 || text?.includes('\n'))
    return [{ key, label: auditWord(key), before, after, long }]
  })
}

/** The Details of a row: why, else what was noted, else which fields changed. An entry without any of them says so. */
export function auditSummary(entry: AuditLogEntry): string {
  if (entry.reason || entry.details) return entry.reason || entry.details || ''
  const fields = auditChanges(entry).map((change) => change.key.replace(/_/g, ' '))
  return fields.length ? `Changed fields: ${fields.join(', ')}` : 'No change details recorded'
}

/** "Draft to Active"; null for an entry that changed no status. */
export function auditTransition(entry: AuditLogEntry): string | null {
  if (!entry.transition_to || entry.transition_from === entry.transition_to) return null
  return entry.transition_from ? `${auditWord(entry.transition_from)} to ${auditWord(entry.transition_to)}` : auditWord(entry.transition_to)
}

/** What the change was signed in with; null when the entry does not say. */
export function auditCredential(kind: string | null | undefined): string | null {
  return kind === 'api_key' ? 'An API key' : kind === 'session' ? 'A signed-in session' : null
}

export const AUDIT_NO_VALUES = 'This entry keeps no old or new values.'
