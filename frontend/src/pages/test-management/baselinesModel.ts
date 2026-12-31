/**
 * TM-3 V3 — what the Baselines section says and sends (no React, no request):
 * the source a form describes, the words for what became of a frozen case, and
 * the server's case difference as the History tab's rows.
 */
import {
  RUNNABLE_STATES,
  type TestBaseline,
  type TestBaselineChange,
  type TestBaselineItemState,
  type TestBaselinePreview,
  type TestBaselineSource,
  type TestBaselineSourceKind,
  type TestCaseFieldDiff,
} from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import { statusLabel } from './caseStatusModel'
import { EMPTY, type FieldChange, type HistoryFieldKey } from './caseHistoryModel'

export const BASELINES_INTRO =
  'A baseline keeps a named set of test cases exactly as they are now. Editing a case later does not change it.'
export const BASELINES_OFF_TITLE = 'Baselines are off for this project'
export const BASELINES_OFF_TEXT = 'An admin can turn them on in Admin → System → Feature flags.'
export const BASELINES_NEED_PROJECT = 'Baselines belong to one project. Choose it in the top bar.'
export const BASELINES_EMPTY_TITLE = 'No baselines yet'
export const BASELINES_EMPTY_TEXT = 'Freeze the test cases a release is tested with, and read them later as they were.'
export const NOTHING_TO_FREEZE = 'No test case matches, so there is nothing to freeze.'
export const DIGEST_CHANGED =
  'The stored test cases no longer match the digest recorded when this baseline was made. They were changed outside TestLookup.'
/** A baseline that came with an imported project: its digest there. The one above is over this project's case ids. */
export const SOURCE_DIGEST_LABEL = 'Digest in the source project'
export const REASON_MIN = 3

export const count = (n: number, one: string, many = `${one}s`): string => `${formatNumber(n)} ${n === 1 ? one : many}`

// ── the form ────────────────────────────────────────────────────────────────

export const SOURCE_OPTIONS: ReadonlyArray<{ value: TestBaselineSourceKind; label: string }> = [
  { value: 'filter', label: 'Test cases by filter' },
  { value: 'suite', label: 'One suite' },
  { value: 'folder', label: 'One folder' },
  { value: 'plan', label: 'A test plan' },
]

/** "Choose the suite to see how many…" (the filters need no choice). */
export const SOURCE_WORDS: Record<TestBaselineSourceKind, string> = { filter: 'test cases', suite: 'suite', folder: 'folder', plan: 'plan' }

export interface BaselineSourceState {
  kind: TestBaselineSourceKind
  planId: string
  suite: string
  /** A folder's id (TM-6 L1). */
  folder: string
  subfolders: boolean
  statuses: string[]
  types: string[]
  priorities: string[]
  automation: string
  /** The project's own fields: `<key>:<value>`, as in the case list (TM-6 L3). */
  customFields: string[]
}

/** A release is usually tested with the cases that are ready to run, so those are chosen first. */
export const INITIAL_SOURCE: BaselineSourceState = {
  kind: 'filter', planId: '', suite: '', folder: '', subfolders: true, statuses: [...RUNNABLE_STATES], types: [], priorities: [], automation: '',
  customFields: [],
}

/** What the server is asked to freeze; null while the suite, the folder or the plan is not chosen. */
export function sourceOf(state: BaselineSourceState): TestBaselineSource | null {
  if (state.kind === 'plan') return state.planId ? { kind: 'plan', plan_id: state.planId } : null
  if ((state.kind === 'suite' && !state.suite) || (state.kind === 'folder' && !state.folder)) return null
  return {
    kind: state.kind,
    ...(state.kind === 'suite' ? { suite_name: state.suite } : {}),
    ...(state.kind === 'folder' ? { folder: state.folder, subfolders: state.subfolders } : {}),
    ...(state.statuses.length ? { status: state.statuses } : {}),
    ...(state.types.length ? { test_type: state.types } : {}),
    ...(state.priorities.length ? { priority: state.priorities } : {}),
    ...(state.automation ? { automation: state.automation } : {}),
    ...(state.customFields.length ? { custom_field: state.customFields } : {}),
  }
}

/** "42 test cases will be frozen: 40 approved, 2 active." */
export function previewLine(preview: TestBaselinePreview): string {
  if (preview.count === 0) return NOTHING_TO_FREEZE
  const statuses = Object.entries(preview.by_status)
    .sort(([a, n], [b, m]) => m - n || a.localeCompare(b))
    .map(([status, n]) => `${formatNumber(n)} ${status.replace(/_/g, ' ')}`)
  return `${count(preview.count, 'test case')} will be frozen: ${statuses.join(', ')}.`
}

// ── a baseline ──────────────────────────────────────────────────────────────

/** "Plan Sprint 12 (v4)", "Suite Checkout", "Status: approved". */
export function sourceText(baseline: Pick<TestBaseline, 'source_kind' | 'source_label' | 'source_plan_version'>): string {
  const label = baseline.source_label?.trim() || 'Not recorded'
  if (baseline.source_kind === 'plan') {
    return `Plan ${label}${baseline.source_plan_version ? ` (v${baseline.source_plan_version})` : ''}`
  }
  return baseline.source_kind === 'suite' ? `Suite ${label}` : label
}

export const STATE_LABELS: Record<TestBaselineItemState, string> = {
  unchanged: 'Unchanged',
  changed: 'Changed since',
  retired: 'Deprecated or archived',
  missing: 'No longer in the project',
}
export const ITEM_STATES: readonly TestBaselineItemState[] = ['unchanged', 'changed', 'retired', 'missing']

/** What a row says about the case today. */
export function sinceThen(item: { state: TestBaselineItemState; case_version: number; current_version?: number | null; current_status?: string | null }): string {
  if (item.state === 'missing') return STATE_LABELS.missing
  const newer = item.current_version && item.current_version !== item.case_version ? `v${item.current_version} now` : ''
  if (item.state === 'retired') return [statusLabel(item.current_status ?? 'retired'), newer].filter(Boolean).join(', ')
  return item.state === 'changed' ? newer || STATE_LABELS.changed : STATE_LABELS.unchanged
}

export const CHANGE_LABELS: Record<TestBaselineChange, string> = {
  added: 'Added', removed: 'Removed', changed: 'Changed', unchanged: 'Unchanged',
}
export const CHANGES: readonly TestBaselineChange[] = ['added', 'removed', 'changed', 'unchanged']

/** "v1 → v3", "v2" for a case only one of the two holds. */
export function versionsText(item: { from_version?: number | null; to_version?: number | null }): string {
  if (item.from_version && item.to_version && item.from_version !== item.to_version) return `v${item.from_version} → v${item.to_version}`
  return `v${item.to_version ?? item.from_version}`
}

// ── the server's difference between two versions of a case ──────────────────

const LONG_TEXT = 60

function valueText(field: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return field === 'assignee_id' || field === 'owner' ? 'Unassigned' : EMPTY
  if (Array.isArray(value)) return value.length ? value.join(', ') : EMPTY
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (field === 'status') return statusLabel(String(value))
  if (field === 'assignee_id') return `user ${String(value).slice(0, 8)}`
  if (field === 'estimated_duration_minutes') return `${String(value)} min`
  return String(value)
}
const side = (value: string | null | undefined): string => (value?.trim() ? value : EMPTY)

/** `GET /cases/{id}/diff`, or an import row's changes, as the rows `CaseChangeList` draws. */
export function toFieldChanges(changes: readonly TestCaseFieldDiff[]): FieldChange[] {
  return changes.map((change) => {
    const base = { key: change.field as HistoryFieldKey, label: change.label }
    if (change.steps) {
      return {
        ...base,
        steps: change.steps.map((step) => ({
          position: step.position, kind: step.kind, before: side(step.before), after: side(step.after),
          ...(step.part ? { part: step.part === 'expected_result' ? 'expected' as const : 'action' as const } : {}),
        })),
        ...(change.shared_steps ? {
          sharedSteps: change.shared_steps.map((one) => ({ name: one.name, before: one.before ?? null, after: one.after ?? null })),
        } : {}),
      }
    }
    if (change.parameters) {
      return {
        ...base,
        parameters: change.parameters.map((p) => ({ name: p.name, kind: p.kind, before: side(p.before), after: side(p.after) })),
      }
    }
    if (change.requirement_links) {
      return {
        ...base,
        requirements: change.requirement_links.map((link) => ({
          requirement: link.requirement_key, kind: link.kind,
          before: link.before ?? undefined, after: link.after ?? undefined,
        })),
      }
    }
    if (change.files) return { ...base, files: change.files.map((one) => ({ name: one.file_name, kind: one.kind })) }
    if (change.custom_fields) {
      return {
        ...base,
        customFields: change.custom_fields.map((one) => ({ key: one.key, name: one.name, before: side(one.before), after: side(one.after) })),
      }
    }
    const before = valueText(change.field, change.before)
    const after = valueText(change.field, change.after)
    return { ...base, before, after, ...(before.length > LONG_TEXT || after.length > LONG_TEXT ? { long: true } : {}) }
  })
}
