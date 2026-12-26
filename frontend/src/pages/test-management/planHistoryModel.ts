/**
 * What a plan's History tab says (TM-3 V1 / V4). Pure: no React, no request.
 *
 * A plan version holds the plan's own fields and its item list (case, pinned
 * case version, place, priority). The list read carries, per version, the
 * fields and what changed in the items (`item_changes`, named by the server);
 * the item list itself is read only when asked for (`TestPlanVersionDetail`).
 *
 *  - `diffPlanFields`: before → after for two versions' fields ("—" for empty);
 *  - `itemChangeLines`: "Added 3 test cases" with the cases it names;
 *  - `restorePreview` / `restoreSentences`: what restoring a version would do
 *    to the plan as it is now, said before it is done. A removed item's
 *    recorded result is deleted with it (with test plan runs on it stays in its
 *    run), so the sentence says how many have one.
 */
import type {
  TestPlanItem,
  TestPlanVersion,
  TestPlanVersionDetail,
  TestPlanVersionItemChange,
  TestPlanVersionItemChanges,
} from '@/types/test-management'
import { fmtDate } from './format'

export type PlanFieldKey =
  | 'name' | 'description' | 'objective' | 'status' | 'planned_start_date' | 'planned_end_date'
  | 'actual_start_date' | 'actual_end_date' | 'assigned_to_id' | 'tags'

/** The fields a plan version holds, labelled, in reading order. */
export const PLAN_HISTORY_FIELDS: ReadonlyArray<{ key: PlanFieldKey; label: string; long?: boolean }> = [
  { key: 'name', label: 'Name' },
  { key: 'description', label: 'Description', long: true },
  { key: 'objective', label: 'Objective', long: true },
  { key: 'status', label: 'Status' },
  { key: 'planned_start_date', label: 'Planned start' },
  { key: 'planned_end_date', label: 'Planned end' },
  { key: 'actual_start_date', label: 'Actual start' },
  { key: 'actual_end_date', label: 'Actual end' },
  { key: 'assigned_to_id', label: 'Owner' },
  { key: 'tags', label: 'Tags' },
]

const FIELD_LABELS = new Map<string, string>(PLAN_HISTORY_FIELDS.map((field) => [field.key, field.label]))

/** `changed_fields` in words, in reading order; a name this page does not know is shown as sent. */
export function planFieldLabels(keys: readonly string[] | null | undefined): string[] {
  const sent = new Set(keys ?? [])
  const known = PLAN_HISTORY_FIELDS.filter((field) => sent.has(field.key)).map((field) => field.label)
  const unknown = [...sent].filter((key) => !FIELD_LABELS.has(key))
  return [...known, ...unknown]
}

const CHANGE_LABELS: Record<string, string> = {
  created: 'created',
  updated: 'edited',
  items_added: 'test cases added',
  items_removed: 'test cases removed',
  repinned: 'updated to latest',
  restored: 'restored',
  baseline: 'history began',
}

export function planChangeLabel(changeType: string): string {
  return CHANGE_LABELS[changeType] ?? changeType.replace(/_/g, ' ')
}

export const EMPTY = '—'
const DATE_FIELDS: ReadonlySet<PlanFieldKey> = new Set([
  'planned_start_date', 'planned_end_date', 'actual_start_date', 'actual_end_date',
])

export function planStatusLabel(status: string | null | undefined): string {
  const text = (status ?? '').trim().replace(/_/g, ' ')
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : EMPTY
}

function fieldText(version: TestPlanVersion, key: PlanFieldKey): string {
  if (key === 'tags') {
    const tags = Array.isArray(version.tags) ? version.tags.filter((tag) => typeof tag === 'string' && tag.trim()) : []
    return tags.length > 0 ? tags.join(', ') : EMPTY
  }
  if (key === 'status') return planStatusLabel(version.status)
  if (key === 'assigned_to_id') {
    // The server names the owner each version had; an owner whose account is gone has no name.
    if (!version.assigned_to_id) return EMPTY
    return version.assigned_to_name?.trim() || 'a removed user'
  }
  const value = version[key]
  if (typeof value !== 'string' || !value.trim()) return EMPTY
  return DATE_FIELDS.has(key) ? fmtDate(value) : value
}

/** What the comparison reads, so two spellings of "nothing" (null, '', []) are not a change. */
function fieldIdentity(version: TestPlanVersion, key: PlanFieldKey): string {
  if (key === 'tags') return JSON.stringify(Array.isArray(version.tags) ? version.tags : [])
  const value = version[key]
  return typeof value === 'string' ? value : ''
}

export interface PlanFieldChange {
  key: PlanFieldKey
  label: string
  before: string
  after: string
  long: boolean
}

/** The fields that differ between two versions, in reading order. */
export function diffPlanFields(before: TestPlanVersion, after: TestPlanVersion): PlanFieldChange[] {
  const changes: PlanFieldChange[] = []
  for (const field of PLAN_HISTORY_FIELDS) {
    if (fieldIdentity(before, field.key) === fieldIdentity(after, field.key)) continue
    const from = fieldText(before, field.key)
    const to = fieldText(after, field.key)
    changes.push({
      key: field.key, label: field.label, before: from, after: to,
      long: Boolean(field.long) && (from.length > 60 || to.length > 60),
    })
  }
  return changes
}

const DELETED_CASE = 'Deleted test case'

const cases = (count: number) => `${count} test case${count === 1 ? '' : 's'}`
const pinText = (version: number | null | undefined) => (typeof version === 'number' ? `v${version}` : 'not pinned')

function titleOf(change: Pick<TestPlanVersionItemChange, 'test_case_title'>): string {
  return change.test_case_title?.trim() || DELETED_CASE
}

export interface PlanItemChangeLine {
  kind: 'added' | 'removed' | 'repinned' | 'reordered'
  label: string
  /** The cases the server named (at most 200 of `count`). */
  entries: string[]
  /** How many more it counted than it named. */
  more: number
}

/** `item_changes` as lines: what was added, removed, moved to another case version, and reordered. */
export function itemChangeLines(changes: TestPlanVersionItemChanges | null | undefined): PlanItemChangeLine[] {
  if (!changes) return []
  const lines: PlanItemChangeLine[] = []
  const push = (
    kind: 'added' | 'removed' | 'repinned', label: (count: number) => string,
    entry: (change: TestPlanVersionItemChange) => string,
  ) => {
    const list = changes[kind]
    if (!list || !(list.count > 0)) return
    const items = Array.isArray(list.items) ? list.items : []
    lines.push({ kind, label: label(list.count), entries: items.map(entry), more: Math.max(0, list.count - items.length) })
  }
  const withPin = (change: TestPlanVersionItemChange) =>
    typeof change.pinned_case_version === 'number' ? `${titleOf(change)} (v${change.pinned_case_version})` : titleOf(change)
  push('added', (count) => `Added ${cases(count)}`, withPin)
  push('removed', (count) => `Removed ${cases(count)}`, withPin)
  push('repinned', (count) => `Moved ${cases(count)} to another case version`,
    (change) => `${titleOf(change)}: ${pinText(change.from_version)} → ${pinText(change.to_version)}`)
  if (typeof changes.reordered === 'number' && changes.reordered > 0) {
    lines.push({ kind: 'reordered', label: `Reordered ${cases(changes.reordered)}`, entries: [], more: 0 })
  }
  return lines
}

export interface RestorePreview {
  /** Cases of the old version the plan does not hold now. */
  toAdd: number
  /** Items the plan holds now that the old version did not. */
  toRemove: Array<{ title: string; hasResult: boolean }>
  /** Items in both whose pinned case version differs. */
  toRepin: number
  /** Cases of the old version that the project no longer has: the restore leaves them out. */
  gone: number
}

/** What restoring `detail` would do to the plan's items as they are now. */
export function restorePreview(detail: TestPlanVersionDetail, current: readonly TestPlanItem[]): RestorePreview {
  const now = new Map(current.map((item) => [item.test_case_id, item]))
  const then = new Map(detail.items.map((item) => [item.test_case_id, item]))
  let toAdd = 0
  let toRepin = 0
  let gone = 0
  for (const item of detail.items) {
    const held = now.get(item.test_case_id)
    // The server gives no title for a case the project no longer has.
    if (item.test_case_title === null || item.test_case_title === undefined) {
      if (!held) gone += 1
      continue
    }
    if (!held) toAdd += 1
    else if ((held.pinned_case_version ?? null) !== (item.pinned_case_version ?? null)) toRepin += 1
  }
  const toRemove = current
    .filter((item) => !then.has(item.test_case_id))
    .map((item) => ({
      title: item.test_case_title?.trim() || DELETED_CASE,
      hasResult: Boolean(item.execution_status) && item.execution_status !== 'not_run',
    }))
  return { toAdd, toRemove, toRepin, gone }
}

const NAMED_MAX = 5

/** The confirmation, sentence by sentence; said BEFORE the restore is sent. */
export function restoreSentences(
  preview: RestorePreview, version: number, status: string | null | undefined, runsOn = false,
): string[] {
  const sentences = [
    `Restore v${version} as a new version? The plan's name, description, objective, planned dates, owner and tags `
    + `go back to v${version}; its status stays ${planStatusLabel(status)}.`,
  ]
  const parts: string[] = []
  if (preview.toAdd > 0) parts.push(`${cases(preview.toAdd)} ${preview.toAdd === 1 ? 'is' : 'are'} added`)
  if (preview.toRemove.length > 0) {
    const named = preview.toRemove.slice(0, NAMED_MAX).map((item) => item.title)
    const rest = preview.toRemove.length - named.length
    parts.push(
      `${cases(preview.toRemove.length)} ${preview.toRemove.length === 1 ? 'is' : 'are'} removed `
      + `(${named.join(', ')}${rest > 0 ? ` and ${rest} more` : ''})`,
    )
  }
  if (preview.toRepin > 0) {
    parts.push(`${cases(preview.toRepin)} ${preview.toRepin === 1 ? 'goes' : 'go'} back to the case version pinned in v${version}`)
  }
  sentences.push(parts.length > 0 ? `${sentenceCase(joinParts(parts))}.` : 'Its test cases stay as they are.')
  const withResult = preview.toRemove.filter((item) => item.hasResult).length
  if (withResult > 0) {
    sentences.push(
      `${withResult === 1 ? 'One removed test case has' : `${withResult} removed test cases have`} a recorded result, `
      + (runsOn ? 'which stays in its run.' : `which is deleted with ${withResult === 1 ? 'it' : 'them'}.`),
    )
  }
  if (preview.gone > 0) {
    sentences.push(`${cases(preview.gone)} of v${version} ${preview.gone === 1 ? 'is' : 'are'} no longer in the project and ${preview.gone === 1 ? 'is' : 'are'} left out.`)
  }
  return sentences
}

function joinParts(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

function sentenceCase(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** After a restore: what the toast says about cases it had to leave out. */
/**
 * The list holds the newest versions only (the server's bound, 100). When the
 * oldest one listed is not v1, say which are not listed: a cut list never reads
 * as the whole history.
 */
export function olderVersionsNote(versions: readonly Pick<TestPlanVersion, 'version'>[]): string | null {
  if (versions.length === 0) return null
  const oldest = Math.min(...versions.map((v) => v.version))
  if (oldest <= 1) return null
  const listed = `The newest ${versions.length} ${versions.length === 1 ? 'version is' : 'versions are'} listed.`
  return oldest === 2 ? `${listed} v1 is not.` : `${listed} v1 to v${oldest - 1} are not.`
}

export function restoredToast(fromVersion: number, newVersion: number, skipped: number, ownerKept = false): string {
  const base = `Restored v${fromVersion} as v${newVersion}`
  const notes: string[] = []
  if (skipped > 0) notes.push(`${cases(skipped)} no longer in the project ${skipped === 1 ? 'was' : 'were'} left out.`)
  // The owner of the old version can no longer be assigned the plan (left the project, deactivated).
  if (ownerKept) notes.push(`The owner was not changed: v${fromVersion}'s owner can no longer be assigned this plan.`)
  return notes.length > 0 ? `${base}. ${notes.join(' ')}` : base
}

/** Items whose case has moved past the version they are pinned to (an unpinned item follows the case: never behind). */
export function itemsBehind(items: readonly TestPlanItem[]): TestPlanItem[] {
  return items.filter((item) =>
    typeof item.pinned_case_version === 'number'
    && typeof item.case_version === 'number'
    && item.case_version !== item.pinned_case_version)
}
