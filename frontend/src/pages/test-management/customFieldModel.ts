/**
 * TM-6 L3 — a project's own test case fields: what a form holds for them, what
 * it sends, how a value reads, and the list's `custom_field` filter. Pure: no
 * React, no request. The rules are the server's (`test_case_field_vocab.py`);
 * here they only say early what the server would refuse.
 */
import type { CaseField, CaseFieldType, CustomFieldValue, CustomFieldValues } from '@/types/test-library'
import { formatDay } from '@/utils/formatters'

export const FIELD_TYPE_OPTIONS: ReadonlyArray<{ value: CaseFieldType; label: string }> = [
  { value: 'text', label: 'Text' },
  { value: 'number', label: 'Number' },
  { value: 'date', label: 'Date' },
  { value: 'single_choice', label: 'Single choice' },
  { value: 'multi_choice', label: 'Multiple choice' },
  { value: 'user', label: 'Person' },
]

export const NO_CASE_FIELDS: readonly CaseField[] = []
export const FIELDS_LABEL = 'Custom fields'
/** A person whose account is gone. */
export const GONE_PERSON = 'Deleted user'

export const fieldTypeLabel = (type: string) => FIELD_TYPE_OPTIONS.find((option) => option.value === type)?.label ?? type
export const isChoice = (type: string) => type === 'single_choice' || type === 'multi_choice'

/** The fields in use, in the forms' order. */
export function activeFields(items: readonly CaseField[] | undefined): readonly CaseField[] {
  const used = (items ?? []).filter((field) => !field.removed)
  return used.length ? used : NO_CASE_FIELDS
}

// ── What a form holds ────────────────────────────────────────────────────────

/** A control's raw value: text for every type but a multiple choice, which is a list. */
export type FieldDraft = string | string[]
export type FieldDrafts = Record<string, FieldDraft>

export function draftOf(value: CustomFieldValue | null | undefined): FieldDraft {
  if (value === null || value === undefined) return ''
  return Array.isArray(value) ? [...value] : String(value)
}

export function draftsOf(values: CustomFieldValues | null | undefined): FieldDrafts {
  return Object.fromEntries(Object.entries(values ?? {}).map(([key, value]) => [key, draftOf(value)]))
}

const textOf = (draft: FieldDraft | undefined) => (typeof draft === 'string' ? draft : '')
export const listOf = (draft: FieldDraft | undefined) => (Array.isArray(draft) ? draft : [])

const NUMBER_RE = /^[+-]?(\d+(\.\d*)?|\.\d+)(e[+-]?\d+)?$/i
/** = the server's `NUMBER_MAX`. A number beyond what JavaScript holds would be sent as null and dropped. */
const NUMBER_MAX = 1e15

/** What the control stands for; null = no value. A number that is none stays text, which `fieldProblem` refuses. */
export function valueOf(field: CaseField, draft: FieldDraft | undefined): CustomFieldValue | null {
  if (field.type === 'multi_choice') {
    const chosen = listOf(draft)
    return chosen.length ? chosen : null
  }
  const text = textOf(draft).trim()
  if (!text) return null
  return field.type === 'number' && NUMBER_RE.test(text) && Math.abs(Number(text)) <= NUMBER_MAX ? Number(text) : text
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)

/** The values of a new test case or a template: only the fields that have one. */
export function valuesFrom(fields: readonly CaseField[], drafts: FieldDrafts): CustomFieldValues {
  const values: CustomFieldValues = {}
  for (const field of fields) {
    const value = valueOf(field, drafts[field.key])
    if (value !== null) values[field.key] = value
  }
  return values
}

/** What an edit sends: only the fields whose value differs from the case's, null for one that was emptied. */
export function changedValues(
  fields: readonly CaseField[], drafts: FieldDrafts, stored: CustomFieldValues | null | undefined,
): Record<string, CustomFieldValue | null> {
  const changes: Record<string, CustomFieldValue | null> = {}
  for (const field of fields) {
    const was = stored?.[field.key] ?? null
    const now = valueOf(field, drafts[field.key])
    // The server keeps a multiple choice in the options' order, so another order is no change.
    const differs = Array.isArray(was) && Array.isArray(now) ? !same([...was].sort(), [...now].sort()) : !same(was, now)
    if (differs) changes[field.key] = now
  }
  return changes
}

/**
 * The first thing the server would refuse, in its words; null when there is
 * nothing. A new test case needs every required field; an edited one may stay
 * without a value it never had, but cannot be emptied.
 */
export function fieldProblem(
  fields: readonly CaseField[], drafts: FieldDrafts, stored?: CustomFieldValues | null,
): string | null {
  for (const field of fields) {
    const value = valueOf(field, drafts[field.key])
    if (field.type === 'number' && typeof value === 'string') {
      return NUMBER_RE.test(value) ? `${field.name}: this number is too large.` : `${field.name} must be a number.`
    }
  }
  const missing = fields.filter((field) => (
    field.required && valueOf(field, drafts[field.key]) === null && (stored === undefined || stored?.[field.key] != null)
  ))
  if (missing.length === 0) return null
  return missing.length === 1
    ? `${missing[0].name} is required.`
    : `These fields are required: ${missing.map((field) => field.name).join(', ')}.`
}

/** A choice's options, with one the case has although it was taken out of the list since. */
export function optionsFor(field: CaseField, stored: CustomFieldValue | null | undefined): string[] {
  const kept = Array.isArray(stored) ? stored : typeof stored === 'string' && isChoice(field.type) ? [stored] : []
  return [...field.options, ...kept.filter((option) => !field.options.includes(option))]
}

/** A template's values as a new test case can have them: without an option that is gone. */
export function usableDrafts(fields: readonly CaseField[], values: CustomFieldValues | null | undefined): FieldDrafts {
  const drafts: FieldDrafts = {}
  for (const field of fields) {
    const value = values?.[field.key]
    if (value === undefined || value === null) continue
    if (field.type === 'multi_choice') {
      const kept = listOf(draftOf(value)).filter((option) => field.options.includes(option))
      if (kept.length) drafts[field.key] = kept
    } else if (field.type !== 'single_choice' || field.options.includes(String(value))) {
      drafts[field.key] = draftOf(value)
    }
  }
  return drafts
}

// ── How a value reads ────────────────────────────────────────────────────────

export function shownValue(
  field: Pick<CaseField, 'type'>, value: CustomFieldValue, people: Record<string, string> | null | undefined,
): string {
  if (Array.isArray(value)) return value.join(', ')
  if (field.type === 'user') return people?.[String(value)] ?? GONE_PERSON
  if (field.type === 'date') return formatDay(`${value}T12:00`)
  return String(value)
}

// ── The list's filter: `<field key>:<value>` ─────────────────────────────────

/** = the server's `FILTER_MAX` and `FILTER_VALUE_MAX`. */
export const FIELD_FILTER_MAX = 20
export const FIELD_FILTER_VALUE_MAX = 200
const FIELD_FILTER_TEXT_MAX = 261
const RANGE = '..'
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export const fieldFilter = (field: CaseField, value: string) => `${field.key}:${value.trim()}`

export function splitFieldFilter(text: string): { key: string; value: string } | null {
  const at = text.indexOf(':')
  if (at < 1 || text.length > FIELD_FILTER_TEXT_MAX || text.length - at - 1 > FIELD_FILTER_VALUE_MAX) return null
  return { key: text.slice(0, at).trim(), value: text.slice(at + 1).trim() }
}

/** Filters as an address or a saved view names them: well formed, each once, at most 20. */
export function readFieldFilters(raw: readonly unknown[]): string[] {
  const kept: string[] = []
  for (const one of raw) {
    const parts = typeof one === 'string' ? splitFieldFilter(one) : null
    if (!parts?.key) continue
    const text = `${parts.key}:${parts.value}`
    if (!kept.includes(text)) kept.push(text)
    if (kept.length === FIELD_FILTER_MAX) break
  }
  return kept
}

function ends(value: string): [string, string] {
  const at = value.indexOf(RANGE)
  return at < 0 ? [value, value] : [value.slice(0, at).trim(), value.slice(at + RANGE.length).trim()]
}

function isDay(text: string): boolean {
  const day = /^\d{4}-\d{2}-\d{2}$/.test(text) ? new Date(`${text}T00:00:00Z`) : null
  return day !== null && !Number.isNaN(day.getTime()) && day.toISOString().startsWith(text)
}

/** Whether the server takes this value for the field; an option that is gone only finds nothing. */
function takes(field: CaseField, value: string): boolean {
  if (!value) return true
  if (field.type === 'user') return UUID_RE.test(value)
  if (field.type !== 'number' && field.type !== 'date') return true
  const [low, high] = ends(value)
  const good = field.type === 'number' ? (end: string) => NUMBER_RE.test(end) && Number.isFinite(Number(end)) : isDay
  return Boolean(low || high) && [low, high].every((end) => !end || good(end))
}

/** Those of the filters this project can answer: a field in use, and a value of its type. */
export function usableFieldFilters(fields: readonly CaseField[], filters: readonly string[]): string[] {
  return filters.filter((text) => {
    const parts = splitFieldFilter(text)
    const field = parts && fields.find((one) => one.key === parts.key)
    return Boolean(parts && field && takes(field, parts.value))
  })
}

/** From and to as the filter writes them: one value alone, or a range that may be open at one end. Two ends given the
 * wrong way round are put right: a range from 9 to 2 would find nothing. */
export function rangeValue(low: string, high: string): string {
  const [from, to] = [low.trim(), high.trim()]
  if (!from && !to) return ''
  if (from === to) return from
  const backwards = from && to && (Number.isNaN(Number(from)) ? from > to : Number(from) > Number(to))
  return backwards ? `${to}${RANGE}${from}` : `${from}${RANGE}${to}`
}

export const NO_VALUE_LABEL = 'No value'

/** A filter in words, for its chip: "Browser: Firefox", "Price: 1 to 5", "Due: from Mar 1, 2026". */
export function fieldFilterText(
  fields: readonly CaseField[], text: string, personName: (id: string) => string | undefined,
): string {
  const parts = splitFieldFilter(text)
  const field = parts && fields.find((one) => one.key === parts.key)
  if (!parts || !field) return text
  if (!parts.value) return `${field.name}: no value`
  if (field.type === 'user') return `${field.name}: ${personName(parts.value) ?? 'a person'}`
  if (field.type !== 'number' && field.type !== 'date') return `${field.name}: ${parts.value}`
  const [low, high] = ends(parts.value).map((end) => (end && field.type === 'date' ? formatDay(`${end}T12:00`) : end))
  if (low === high) return `${field.name}: ${low}`
  if (!high) return `${field.name}: from ${low}`
  return low ? `${field.name}: ${low} to ${high}` : `${field.name}: up to ${high}`
}
