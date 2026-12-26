/**
 * What a strategy's header and its History say (TM-3 V2). Pure: no React, no request.
 *
 * A strategy version holds the whole document. Two versions are compared field
 * by field: a text before → after, a list entry by entry (what was added, what
 * was removed), so one new exit criterion is one line and not two copies of the
 * list.
 */
import type { TestStrategy, TestStrategyVersion } from '@/types/test-management'
import { fmtDate } from './format'

type FieldKey =
  | 'name' | 'version_label' | 'status' | 'objective' | 'scope' | 'out_of_scope' | 'test_approach'
  | 'automation_approach' | 'defect_management' | 'test_types' | 'risk_assessment' | 'entry_criteria'
  | 'exit_criteria' | 'environments'

/** What a version holds, labelled, in the page's reading order. */
export const STRATEGY_FIELDS: ReadonlyArray<{ key: FieldKey; label: string; kind: 'short' | 'long' | 'list' }> = [
  { key: 'name', label: 'Name', kind: 'short' },
  { key: 'version_label', label: 'Label', kind: 'short' },
  { key: 'status', label: 'Status', kind: 'short' },
  { key: 'objective', label: 'Objective', kind: 'long' },
  { key: 'scope', label: 'In scope', kind: 'long' },
  { key: 'out_of_scope', label: 'Out of scope', kind: 'long' },
  { key: 'test_approach', label: 'Test approach', kind: 'long' },
  { key: 'test_types', label: 'Test types', kind: 'list' },
  { key: 'risk_assessment', label: 'Risks', kind: 'list' },
  { key: 'entry_criteria', label: 'Entry criteria', kind: 'list' },
  { key: 'exit_criteria', label: 'Exit criteria', kind: 'list' },
  { key: 'environments', label: 'Environments', kind: 'list' },
  { key: 'automation_approach', label: 'Automation approach', kind: 'long' },
  { key: 'defect_management', label: 'Defect management', kind: 'long' },
]
const LABELS = new Map<string, string>(STRATEGY_FIELDS.map((field) => [field.key, field.label]))

export const EMPTY = '—'

const CHANGE_LABELS: Record<string, string> = {
  created: 'created', updated: 'edited', status_changed: 'status changed', approved: 'approved',
  restored: 'restored', baseline: 'history began',
}

export function strategyChangeLabel(changeType: string): string {
  return CHANGE_LABELS[changeType] ?? changeType.replace(/_/g, ' ')
}

export function strategyStatusLabel(status: string | null | undefined): string {
  const text = (status ?? '').trim().replace(/_/g, ' ')
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : EMPTY
}

/** `changed_fields` in words, in reading order; a name this page does not know is shown as sent. */
export function strategyFieldLabels(keys: readonly string[] | null | undefined): string[] {
  const sent = new Set(keys ?? [])
  return [
    ...STRATEGY_FIELDS.filter((field) => sent.has(field.key)).map((field) => field.label),
    ...[...sent].filter((key) => !LABELS.has(key)),
  ]
}

const words = (value: unknown): string => {
  if (value === null || value === undefined) return ''
  return Array.isArray(value) ? value.map(words).filter(Boolean).join(', ') : String(value)
}

/** One list entry as a line of text; an entry of an unknown shape is shown as it was stored. */
export function entryText(key: string, entry: unknown): string {
  if (entry === null || typeof entry !== 'object' || Array.isArray(entry)) return words(entry)
  const row = entry as Record<string, unknown>
  const parts = (...values: string[]) => values.filter(Boolean).join(' · ')
  if (key === 'risk_assessment' && row.risk) {
    return parts(
      words(row.risk), row.likelihood ? `likelihood ${words(row.likelihood)}` : '',
      row.impact ? `impact ${words(row.impact)}` : '', row.mitigation ? `mitigation: ${words(row.mitigation)}` : '',
    )
  }
  if (key === 'test_types' && row.type) {
    const target = row.coverage_target_pct
    return parts(
      words(row.type), row.priority ? `${words(row.priority)} priority` : '', words(row.tools),
      target === null || target === undefined || target === '' ? '' : `coverage target ${words(target)}%`, words(row.rationale),
    )
  }
  if (key === 'environments' && row.name) return parts(words(row.name), words(row.type), words(row.purpose))
  return JSON.stringify(entry)
}

const listOf = (version: TestStrategyVersion, key: FieldKey): unknown[] => {
  const value = version[key]
  return Array.isArray(value) ? value : []
}
const textOf = (version: TestStrategyVersion, key: FieldKey): string => {
  if (key === 'status') return strategyStatusLabel(version.status)
  return words(version[key]).trim() ? words(version[key]) : EMPTY
}

export interface StrategyFieldChange {
  key: string
  label: string
  /** A text field: both sides ("—" when empty). */
  before?: string
  after?: string
  long?: boolean
  /** A list field: the entries only one side has; neither = the same entries in another order. */
  added?: string[]
  removed?: string[]
}

/** The entries of `from` that `other` does not hold, counted (a repeated entry is not lost). */
function missingFrom(from: unknown[], other: unknown[]): unknown[] {
  const held = new Map<string, number>()
  for (const entry of other) held.set(JSON.stringify(entry), (held.get(JSON.stringify(entry)) ?? 0) + 1)
  return from.filter((entry) => {
    const id = JSON.stringify(entry)
    const left = held.get(id) ?? 0
    if (left > 0) held.set(id, left - 1)
    return left === 0
  })
}

/** The fields that differ between two versions, in reading order. */
export function diffStrategyVersions(before: TestStrategyVersion, after: TestStrategyVersion): StrategyFieldChange[] {
  const changes: StrategyFieldChange[] = []
  for (const { key, label, kind } of STRATEGY_FIELDS) {
    if (kind === 'list') {
      const old = listOf(before, key)
      const now = listOf(after, key)
      if (JSON.stringify(old) === JSON.stringify(now)) continue
      const line = (entry: unknown) => entryText(key, entry)
      changes.push({ key, label, added: missingFrom(now, old).map(line), removed: missingFrom(old, now).map(line) })
      continue
    }
    const old = textOf(before, key)
    const now = textOf(after, key)
    if (old !== now) changes.push({ key, label, before: old, after: now, long: kind === 'long' })
  }
  return changes
}

/** The document of one version as label + lines, without its empty parts. */
export function strategyDocument(version: TestStrategyVersion): Array<{ key: string; label: string; lines: string[] }> {
  return STRATEGY_FIELDS
    .filter(({ key }) => key !== 'version_label' && key !== 'status')
    .map(({ key, label, kind }) => ({
      key, label,
      lines: kind === 'list' ? listOf(version, key).map((entry) => entryText(key, entry)) : [words(version[key])],
    }))
    .filter((part) => part.lines.some((line) => line.trim()))
}

export interface ApprovalLine {
  text: string
  /** Set when the text now differs from the approved one. */
  changedSince: string | null
}

/** "Version 3 approved by Lena Lead on 26 Dec 2026"; null when nobody has approved the strategy. */
export function approvalLine(strategy: TestStrategy): ApprovalLine | null {
  const who = strategy.approved_by_name?.trim() || 'a removed user'
  const when = strategy.approved_at ? ` on ${fmtDate(strategy.approved_at)}` : ''
  if (typeof strategy.approved_version !== 'number') {
    // Imported from a project archive, which carries no version numbers.
    if (strategy.approved_at) return { text: `Approved by ${who}${when}; which version was not recorded`, changedSince: null }
    // Approved before approvals were recorded.
    return strategy.status === 'approved' ? { text: 'Approved; who approved it and when was not recorded', changedSince: null } : null
  }
  return {
    text: `Version ${strategy.approved_version} approved by ${who}${when}`,
    changedSince: strategy.changed_since_approval ? 'The text has changed since' : null,
  }
}
