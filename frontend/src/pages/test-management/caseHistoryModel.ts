/**
 * What changed between two versions of a test case (W28 TCM-04): the History
 * tab's "What changed" rows and its "Compare with current" block. Pure: no
 * React, no request.
 *
 * Steps are compared by position (added / removed / the action or the
 * expected result changed). A masked parameter's value is never printed: the
 * server sends it as null, and any change touching one reads "masked value
 * changed". An empty or missing value prints as "—".
 *
 * `GET /cases/{id}/diff` answers the same question for the API
 * (backend/app/services/test_case_version_diff.py). Both are tested on
 * `__fixtures__/caseVersionDiffs.json`.
 */
import type { CaseField, CustomFieldValue, CustomFieldValues, SharedStepUse, TestCaseFile } from '@/types/test-library'
import type { ManagedTestCase, TestCaseParameter, TestCaseVersion, TestCaseVersionLink, TestStep } from '@/types/test-management'
import { statusLabel } from './caseStatusModel'
import { FIELDS_LABEL, shownValue } from './customFieldModel'

export type HistoryFieldKey =
  | 'title' | 'status' | 'assignee_id' | 'description' | 'objective' | 'preconditions' | 'steps' | 'expected_result'
  | 'parameters' | 'test_data' | 'requirement_links' | 'test_type' | 'priority' | 'severity' | 'feature_area' | 'suite_name' | 'tags'
  | 'estimated_duration_minutes' | 'is_automated' | 'automation_status' | 'custom_fields' | 'file_ids' | 'external_ref'

/** The restorable fields + status + owner, labelled, in reading order. */
export const HISTORY_FIELDS: Array<{ key: HistoryFieldKey; label: string }> = [
  { key: 'title', label: 'Title' },
  { key: 'status', label: 'Status' },
  { key: 'assignee_id', label: 'Owner' },
  { key: 'description', label: 'Description' },
  { key: 'objective', label: 'Objective' },
  { key: 'preconditions', label: 'Preconditions' },
  { key: 'steps', label: 'Steps' },
  { key: 'expected_result', label: 'Expected result' },
  { key: 'parameters', label: 'Parameters' },
  { key: 'test_data', label: 'Test data' },
  { key: 'requirement_links', label: 'Requirements' },
  { key: 'test_type', label: 'Test type' },
  { key: 'priority', label: 'Priority' },
  { key: 'severity', label: 'Severity' },
  { key: 'feature_area', label: 'Feature area' },
  { key: 'suite_name', label: 'Suite' },
  { key: 'tags', label: 'Tags' },
  { key: 'estimated_duration_minutes', label: 'Estimated duration' },
  { key: 'is_automated', label: 'Automated' },
  { key: 'automation_status', label: 'Automation status' },
  { key: 'custom_fields', label: FIELDS_LABEL },
  { key: 'file_ids', label: 'Files' },
  { key: 'external_ref', label: 'External ref' },
]

const LABELS = new Map<string, string>(HISTORY_FIELDS.map((f) => [f.key, f.label]))

/** Long text: shown stacked, before over after, never side by side. */
const LONG_FIELDS: ReadonlySet<HistoryFieldKey> = new Set<HistoryFieldKey>([
  'description', 'objective', 'preconditions', 'expected_result', 'test_data',
])
const LONG_TEXT = 60

export const EMPTY = '—'

export interface StepChange {
  /** 1-based position in the list. */
  position: number
  kind: 'added' | 'removed' | 'changed'
  /** For `changed`: which part of the step. */
  part?: 'action' | 'expected'
  /** `changed`: both sides; `added`: after (the action); `removed`: before (the action). */
  before?: string
  after?: string
}

export interface ParameterChange {
  name: string
  /** `masked`: a change that touches a masked value; its values are never carried. */
  kind: 'added' | 'removed' | 'changed' | 'masked'
  before?: string
  after?: string
}

/** A requirement linked, unlinked, or linked in another way, since the version before (TM-3 V5). */
export interface RequirementChange {
  requirement: string
  kind: 'added' | 'removed' | 'changed'
  /** The link types. */
  before?: string
  after?: string
}

/** Another value of one of the project's own fields (TM-6 L3), as text. */
export interface CustomFieldChange {
  key: string
  name: string
  before: string
  after: string
}

/** Shared steps that came (`before` null), went (`after` null) or are at another version (TM-6 L2). */
export interface SharedStepsChange {
  name: string
  before: number | null
  after: number | null
}

/** A file put on the test case or taken off (TM-6 L4). */
export interface FileChange {
  name: string
  kind: 'added' | 'removed'
}

export interface FieldChange {
  key: HistoryFieldKey
  label: string
  /** Display text ("—" when empty) for a plain field; absent for steps / parameters. */
  before?: string
  after?: string
  /** Stack before over after. */
  long?: boolean
  steps?: StepChange[]
  /** With `steps`, which is empty when the text is the same. */
  sharedSteps?: SharedStepsChange[]
  files?: FileChange[]
  parameters?: ParameterChange[]
  requirements?: RequirementChange[]
  customFields?: CustomFieldChange[]
}

type Side = TestCaseVersion | ManagedTestCase

export interface DiffOptions {
  /** A user id's name for the Owner row (the case's owner, the people who changed it); else "user <first 8>". */
  nameOf?: (userId: string) => string | null | undefined
  /** The project's own fields in its order, the removed ones too: a change names the field, not its key. */
  fields?: readonly Pick<CaseField, 'key' | 'name' | 'type'>[]
  /** The names of the people those fields' values name, by user id. */
  people?: Record<string, string>
}

function isVersion(side: Side): side is TestCaseVersion {
  return 'change_type' in side
}

function text(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value)
}

function shown(value: string): string {
  return value.trim() ? value : EMPTY
}

/** A parameter whose value the server masks: `masked: true`, or mode `masked` / `hidden`. */
export function isMaskedParameter(p: TestCaseParameter | null | undefined): boolean {
  if (!p) return false
  return p.masked === true || p.mode === 'masked' || p.mode === 'hidden'
}

/** Steps by position: added | removed | changed (action / expected). */
export function diffSteps(before: TestStep[] | undefined, after: TestStep[] | undefined): StepChange[] {
  const a = Array.isArray(before) ? before : []
  const b = Array.isArray(after) ? after : []
  const changes: StepChange[] = []
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
    const old = a[i]
    const now = b[i]
    const position = i + 1
    if (!old && now) {
      changes.push({ position, kind: 'added', after: shown(text(now.action)) })
    } else if (old && !now) {
      changes.push({ position, kind: 'removed', before: shown(text(old.action)) })
    } else if (old && now) {
      if (text(old.action) !== text(now.action)) {
        changes.push({ position, kind: 'changed', part: 'action', before: shown(text(old.action)), after: shown(text(now.action)) })
      }
      if (text(old.expected_result) !== text(now.expected_result)) {
        changes.push({
          position, kind: 'changed', part: 'expected',
          before: shown(text(old.expected_result)), after: shown(text(now.expected_result)),
        })
      }
    }
  }
  return changes
}

/** Shared steps by name. Those a side has at two versions at once count at the higher one. */
export function diffSharedSteps(
  before: readonly SharedStepUse[] | null | undefined, after: readonly SharedStepUse[] | null | undefined,
): SharedStepsChange[] {
  const highest = (uses: readonly SharedStepUse[] | null | undefined) => {
    const found = new Map<string, SharedStepUse>()
    for (const use of uses ?? []) if (use.version > (found.get(use.id)?.version ?? 0)) found.set(use.id, use)
    return found
  }
  const old = highest(before)
  const now = highest(after)
  return [...new Map([...old, ...now]).values()]
    .filter((use) => old.get(use.id)?.version !== now.get(use.id)?.version)
    .map((use) => ({ name: use.name, before: old.get(use.id)?.version ?? null, after: now.get(use.id)?.version ?? null }))
    .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()))
}

/** What went, then what came. */
export function diffFiles(
  before: readonly TestCaseFile[] | null | undefined, after: readonly TestCaseFile[] | null | undefined,
): FileChange[] {
  const missing = (from: readonly TestCaseFile[], inside: readonly TestCaseFile[]) => (
    from.filter((file) => !inside.some((one) => one.id === file.id)).map((file) => file.file_name)
  )
  return [
    ...missing(before ?? [], after ?? []).map((name) => ({ name, kind: 'removed' as const })),
    ...missing(after ?? [], before ?? []).map((name) => ({ name, kind: 'added' as const })),
  ]
}

/** Parameters by name (the before side's order, then the new ones); masked values never carried. */
export function diffParameters(
  before: TestCaseParameter[] | null | undefined,
  after: TestCaseParameter[] | null | undefined,
): ParameterChange[] {
  const a = (Array.isArray(before) ? before : []).filter((p) => p && typeof p === 'object')
  const b = (Array.isArray(after) ? after : []).filter((p) => p && typeof p === 'object')
  const byName = (list: TestCaseParameter[]) => new Map(list.map((p) => [text(p.name), p]))
  const oldMap = byName(a)
  const newMap = byName(b)
  const names = [...oldMap.keys(), ...[...newMap.keys()].filter((name) => !oldMap.has(name))]
  const changes: ParameterChange[] = []
  for (const name of names) {
    const old = oldMap.get(name)
    const now = newMap.get(name)
    const masked = isMaskedParameter(old) || isMaskedParameter(now)
    if (!old && now) {
      changes.push(masked ? { name, kind: 'masked' } : { name, kind: 'added', after: shown(text(now.value)) })
    } else if (old && !now) {
      changes.push({ name, kind: 'removed' })
    } else if (old && now) {
      if (isMaskedParameter(old) !== isMaskedParameter(now)) {
        changes.push({ name, kind: 'masked' })
      } else if (masked) {
        // Both masked: the server sends null for both; a value it did send is compared, never shown.
        if (text(old.value) !== text(now.value)) changes.push({ name, kind: 'masked' })
      } else if (text(old.value) !== text(now.value)) {
        changes.push({ name, kind: 'changed', before: shown(text(old.value)), after: shown(text(now.value)) })
      }
    }
  }
  return changes
}

/** Requirement links by key (the before side's order, then the new ones). */
export function diffRequirementLinks(before: TestCaseVersionLink[], after: TestCaseVersionLink[]): RequirementChange[] {
  const byKey = (list: TestCaseVersionLink[]) => new Map(list.map((link) => [link.requirement_key_norm || link.requirement_key, link]))
  const old = byKey(before)
  const now = byKey(after)
  const changes: RequirementChange[] = []
  for (const key of [...old.keys(), ...[...now.keys()].filter((k) => !old.has(k))]) {
    const was = old.get(key)
    const is = now.get(key)
    if (was && is) {
      if (was.link_type !== is.link_type) {
        changes.push({ requirement: is.requirement_key, kind: 'changed', before: was.link_type, after: is.link_type })
      }
    } else if (is) changes.push({ requirement: is.requirement_key, kind: 'added', after: is.link_type })
    else if (was) changes.push({ requirement: was.requirement_key, kind: 'removed', before: was.link_type })
  }
  return changes
}

/** The project's own fields whose value differs, in the project's order; a field it no longer knows comes last. */
export function diffCustomFields(
  before: CustomFieldValues | null | undefined, after: CustomFieldValues | null | undefined, options: DiffOptions = {},
): CustomFieldChange[] {
  const old = before ?? {}
  const now = after ?? {}
  const fields = options.fields ?? []
  const known = fields.map((field) => field.key)
  const others = Array.from(new Set([...Object.keys(old), ...Object.keys(now)])).filter((key) => !known.includes(key)).sort()
  return [...known, ...others].filter((key) => !sameJson(old[key], now[key])).map((key) => {
    const field = fields.find((one) => one.key === key)
    const words = (value: CustomFieldValue | undefined) => {
      if (value === undefined || value === null) return EMPTY
      if (field) return shownValue(field, value, options.people)
      return options.people?.[String(value)] ?? (Array.isArray(value) ? value.join(', ') : String(value))
    }
    return { key, name: field?.name ?? key, before: words(old[key]), after: words(now[key]) }
  })
}

/** The links a side recorded; null when it recorded none of them (an older version, or the case itself). */
function linksOf(side: Side): TestCaseVersionLink[] | null {
  return isVersion(side) && Array.isArray(side.requirement_links) ? side.requirement_links : null
}

function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

function tagsOf(side: Side): string[] {
  return Array.isArray(side.tags) ? side.tags : []
}

/**
 * Whether this side records its owner. A case always does; a version written
 * before 0222 (no `source`) does not, so its null owner is "not recorded",
 * never "Unassigned".
 */
function recordsOwner(side: Side): boolean {
  return !isVersion(side) || (typeof side.source === 'string' && side.source.length > 0)
}

function ownerText(id: string | null | undefined, options: DiffOptions): string {
  if (!id) return 'Unassigned'
  const name = options.nameOf?.(id)?.trim()
  return name || `user ${id.slice(0, 8)}`
}

function plain(key: HistoryFieldKey, before: string, after: string): FieldChange {
  const long = LONG_FIELDS.has(key) || before.length > LONG_TEXT || after.length > LONG_TEXT
  return { key, label: LABELS.get(key) ?? key, before: shown(before), after: shown(after), ...(long ? { long: true } : {}) }
}

/**
 * Every field that differs from `before` to `after`, in HISTORY_FIELDS order.
 * When `after` is a version whose own changed_fields name `parameters` but no
 * visible parameter differs, and a masked parameter is involved, one
 * `masked` line says so (its value is never read).
 */
export function diffVersions(before: Side, after: Side, options: DiffOptions = {}): FieldChange[] {
  const changes: FieldChange[] = []
  for (const { key } of HISTORY_FIELDS) {
    switch (key) {
      case 'steps': {
        const steps = diffSteps(before.steps, after.steps)
        const sharedSteps = diffSharedSteps(before.shared_steps, after.shared_steps)
        if (steps.length || sharedSteps.length) changes.push({ key, label: 'Steps', steps, ...(sharedSteps.length ? { sharedSteps } : {}) })
        break
      }
      case 'file_ids': {
        const files = diffFiles(before.files, after.files)
        if (files.length) changes.push({ key, label: 'Files', files })
        break
      }
      case 'parameters': {
        const parameters = diffParameters(before.parameters, after.parameters)
        const anyMasked = [...(before.parameters ?? []), ...(after.parameters ?? [])].filter(isMaskedParameter)
        if (!parameters.length && anyMasked.length && isVersion(after) && (after.changed_fields ?? []).includes('parameters')) {
          parameters.push({ name: text(anyMasked[0].name), kind: 'masked' })
        }
        if (parameters.length) changes.push({ key, label: 'Parameters', parameters })
        break
      }
      case 'requirement_links': {
        const old = linksOf(before)
        const now = linksOf(after)
        if (!old || !now) break
        const requirements = diffRequirementLinks(old, now)
        if (requirements.length) changes.push({ key, label: 'Requirements', requirements })
        break
      }
      case 'custom_fields': {
        const customFields = diffCustomFields(before.custom_fields, after.custom_fields, options)
        if (customFields.length) changes.push({ key, label: FIELDS_LABEL, customFields })
        break
      }
      case 'tags': {
        if (!sameJson(tagsOf(before), tagsOf(after))) changes.push(plain(key, tagsOf(before).join(', '), tagsOf(after).join(', ')))
        break
      }
      case 'assignee_id': {
        if (!recordsOwner(before) || !recordsOwner(after)) break
        const old = before.assignee_id ?? null
        const now = after.assignee_id ?? null
        if (old !== now) changes.push(plain(key, ownerText(old, options), ownerText(now, options)))
        break
      }
      case 'status': {
        if (text(before.status) !== text(after.status)) {
          changes.push(plain(key, before.status ? statusLabel(before.status) : '', after.status ? statusLabel(after.status) : ''))
        }
        break
      }
      case 'is_automated': {
        const old = before.is_automated
        const now = after.is_automated
        if (old === undefined || now === undefined) break
        if (Boolean(old) !== Boolean(now)) changes.push(plain(key, old ? 'Yes' : 'No', now ? 'Yes' : 'No'))
        break
      }
      case 'estimated_duration_minutes': {
        const old = before.estimated_duration_minutes ?? null
        const now = after.estimated_duration_minutes ?? null
        if (old !== now) changes.push(plain(key, old === null ? '' : `${old} min`, now === null ? '' : `${now} min`))
        break
      }
      default: {
        const old = text((before as unknown as Record<string, unknown>)[key])
        const now = text((after as unknown as Record<string, unknown>)[key])
        if (old !== now) changes.push(plain(key, old, now))
      }
    }
  }
  return changes
}

/** "Steps", "Expected result": a version's changed_fields as labels (the oldest card has no predecessor). */
export function changedFieldLabels(fields: string[] | undefined): string[] {
  return (fields ?? []).map((field) => LABELS.get(field) ?? field.replace(/_/g, ' '))
}

/** Whether a side holds a masked parameter (Compare cannot see masked values). */
export function hasMaskedParameter(side: Side): boolean {
  return (side.parameters ?? []).some(isMaskedParameter)
}
