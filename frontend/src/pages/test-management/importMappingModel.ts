/**
 * TM-1 I4 — **Map columns and values**: what the file's own column names,
 * priorities and types are imported as. The copy and the pure helpers of the
 * step in the import preview, and of the mappings a project saved.
 *
 * A mapping has the shape the server reads (`core/case_import_mapping.py`):
 * `{columns: {"Case name": "Title", "Reviewer": null}, values: {Priority:
 * {"Must have": "high"}}}`. Names are compared without regard to capitals and
 * repeated spaces, as there. A column or a value without an entry is read as
 * it is written, which the select shows as its first choice.
 *
 * A saved mapping is a `saved_views` row (`page: 'test_management'`,
 * `filters.kind: 'case_import_mapping'`), shared with its project.
 */
import type { SavedView } from '@/services/savedViewsService'
import type { ImportFileValue, ImportMapping, ImportMappingReport } from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'
import { PRIORITIES, TEST_TYPES } from './caseEditModel'
import { FEATURE_TEXT, FEATURE_TEXT_UPSERT, GHERKIN, ofTool, toolText } from './importCasesModel'

export const MAPPING_KIND = 'case_import_mapping'
/** The server's code for a file whose first row has no Title column. */
export const NO_TITLE_CODE = 'import_no_title_column'

export const MAP_TITLE = 'Map columns and values'
export const MAP_TEXT = 'Choose what each column of the file is imported as, and what its priorities and types mean here.'
export const CHECK_AGAIN_LABEL = 'Check the file again'
export const CLEAR_LABEL = 'Clear the mapping'
export const HIDE_LABEL = 'Hide'
export const SHOW_ALL_LABEL = 'Show all columns and values'
export const SHOW_FEWER_LABEL = 'Show only what needs a choice'
export const CHANGED_TEXT = 'The mapping changed. Check the file again before you import it.'
export const TITLE_MISSING_TEXT = 'Choose the column that holds the titles: a case needs one.'
export const NOT_IMPORTED = 'Not imported'
export const NOT_A_VALUE = 'Choose a value'
export const AS_WRITTEN = 'As written'
export const FILE_AGAIN_TEXT = 'Choose the file again to map its columns.'

export const SAVED_LABEL = 'Saved mapping'
export const SAVED_NONE = 'None'
export const SAVE_LABEL = 'Save this mapping'
export const SAVE_HINT = 'Everyone in the project can use it for the next file of this kind.'
export const SAVE_FAILED = 'The mapping could not be saved. Try again.'
export const DELETE_LABEL = 'Delete'
export const DELETE_FAILED = 'The mapping could not be deleted. Try again.'
export const NAME_PROBLEM = 'A name is 2 to 255 characters.'

export const EMPTY_MAPPING: ImportMapping = { columns: {}, values: {} }
/** The select's value for "leave this column out"; no TestLookup column is written like it. */
export const LEAVE_OUT = ':leave-out'

const MAX_NAMES = 12

/** A name as the server compares it. */
export function headerKey(text: string): string {
  return text.trim().split(/\s+/).join(' ').toLowerCase()
}

const without = <V,>(entries: Record<string, V>, drop: (name: string, value: V) => boolean): Record<string, V> =>
  Object.fromEntries(Object.entries(entries).filter(([name, value]) => !drop(name, value)))

function entryOf<V>(entries: Record<string, V> | undefined, name: string): [string, V] | undefined {
  return Object.entries(entries ?? {}).find(([one]) => headerKey(one) === headerKey(name))
}

export interface MatchOption {
  value: string
  label: string
}

export interface ColumnRow {
  name: string
  /** `''`: by its own name; `LEAVE_OUT`; or the TestLookup column. */
  choice: string
  options: MatchOption[]
  /** Shown before `SHOW_ALL_LABEL` is pressed. */
  attention: boolean
}

/** The columns of the file with what each is imported as under `draft`. The first of a repeated name only. */
export function columnRows(report: ImportMappingReport, draft: ImportMapping): ColumnRow[] {
  const taken = new Map(Object.entries(draft.columns).flatMap(([name, to]) => (to ? [[headerKey(to), headerKey(name)] as const] : [])))
  const seen = new Set<string>()
  return report.columns.flatMap(({ name, state }) => {
    const key = headerKey(name)
    if (seen.has(key)) return []
    seen.add(key)
    const own = report.targets.find((target) => headerKey(target) === key) ?? null
    const holder = own ? taken.get(headerKey(own)) : undefined
    // Another column is read by this one's name, which leaves this one out.
    const natural = own && (holder === undefined || holder === key) ? own : null
    const entry = entryOf(draft.columns, name)
    return [{
      name,
      choice: entry ? entry[1] ?? LEAVE_OUT : '',
      options: [
        // A column without a TestLookup name is not imported, whether the mapping says so or not: one choice.
        ...(natural ? [{ value: '', label: natural as string }] : []),
        { value: natural || entry?.[1] === null ? LEAVE_OUT : '', label: NOT_IMPORTED },
        ...report.targets.filter((target) => target !== natural || entry?.[1] === target).map((target) => ({ value: target, label: target })),
      ],
      attention: Boolean(entry) || (!natural && state !== 'ignored'),
    }]
  })
}

/** `draft` with one column's choice. A TestLookup column is filled by one column of the file: the last one chosen. */
export function withColumn(draft: ImportMapping, name: string, choice: string): ImportMapping {
  const columns: ImportMapping['columns'] = without(draft.columns, (one, to) => headerKey(one) === headerKey(name)
    || (to !== null && choice !== '' && headerKey(to) === headerKey(choice)))
  if (choice) columns[name] = choice === LEAVE_OUT ? null : choice
  return { ...draft, columns }
}

export interface ValueRow {
  column: string
  value: string
  rows: number
  choice: string
  options: MatchOption[]
  attention: boolean
}

const VALUE_OPTIONS: Record<string, readonly string[]> = { Priority: PRIORITIES, Type: TEST_TYPES }

/** A priority or a type as the page's forms write it. */
export function valueLabel(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1)
}

function ownLabel(found: ImportFileValue): string {
  if (found.mapped) return AS_WRITTEN
  return found.reads_as === null ? NOT_A_VALUE : valueLabel(found.reads_as)
}

/** The different priorities and types of the file, with what each is imported as under `draft`. */
export function valueRows(report: ImportMappingReport, draft: ImportMapping): ValueRow[] {
  return report.values.map((found) => {
    const entry = entryOf(draft.values[found.column], found.value)
    const known = VALUE_OPTIONS[found.column] ?? []
    return {
      column: found.column,
      value: found.value,
      rows: found.rows,
      choice: entry?.[1] ?? '',
      options: [
        { value: '', label: ownLabel(found) },
        // A type of the project's own that a saved mapping names is not in the list of common ones.
        ...[...known, ...(entry && !known.includes(entry[1]) ? [entry[1]] : [])]
          .filter((value) => found.mapped || value !== found.reads_as)
          .map((value) => ({ value, label: valueLabel(value) })),
      ],
      attention: Boolean(entry) || found.mapped || found.reads_as === null,
    }
  })
}

export function withValue(draft: ImportMapping, column: string, value: string, choice: string): ImportMapping {
  const found = without(draft.values[column] ?? {}, (one) => headerKey(one) === headerKey(value))
  if (choice) found[value] = choice
  const values = without(draft.values, (one) => one === column)
  return { ...draft, values: Object.keys(found).length ? { ...values, [column]: found } : values }
}

export function isEmptyMapping(mapping: ImportMapping): boolean {
  return !Object.keys(mapping.columns).length && !Object.keys(mapping.values).length
}

/** The mapping as the last argument of an import request: nothing is sent for an empty one. */
export function mappingArgument(mapping: ImportMapping): [ImportMapping?] {
  return isEmptyMapping(mapping) ? [] : [mapping]
}

const plain = (entries: Record<string, string | null>) =>
  Object.entries(entries).map(([name, to]) => [headerKey(name), to]).sort(([a], [b]) => String(a).localeCompare(String(b)))

export function sameMapping(a: ImportMapping, b: ImportMapping): boolean {
  const text = (one: ImportMapping) =>
    JSON.stringify([plain(one.columns), Object.keys(VALUE_OPTIONS).map((column) => plain(one.values[column] ?? {}))])
  return text(a) === text(b)
}

export function hasTitle(report: ImportMappingReport): boolean {
  return report.columns.some((column) => column.reads_as === 'Title')
}

/** The step opens by itself for a file that cannot be imported whole as it is. */
export function needsMapping(report: ImportMappingReport): boolean {
  return report.columns.length > 0 && (!hasTitle(report) || report.values.some((value) => value.reads_as === null))
}

function listed(names: string[]): string {
  const more = names.length - MAX_NAMES
  return more > 0 ? `${names.slice(0, MAX_NAMES).join(', ')} and ${formatNumber(more)} more` : names.join(', ')
}

/** What the mapping did: "Mapped columns: Case name as Title" and "Mapped values: Must have as High" (null: none). */
export function mappedLines(report: ImportMappingReport | null | undefined): string[] {
  const columns = (report?.columns ?? []).filter((one) => one.state === 'mapped').map((one) => `${one.name} as ${one.reads_as}`)
  const values = (report?.values ?? []).filter((one) => one.mapped && one.reads_as)
    .map((one) => `${one.value} as ${valueLabel(one.reads_as as string)}`)
  return [
    ...(columns.length ? [`Mapped columns: ${listed(columns)}`] : []),
    ...(values.length ? [`Mapped values: ${listed(values)}`] : []),
  ]
}

const sameName = (one: string, other: string) => one.trim().replace(/\s+/g, ' ').toLowerCase() === other.trim().replace(/\s+/g, ' ').toLowerCase()

/**
 * The columns that were read as a TestLookup column of another name without anybody mapping them: those of
 * another tool's export ("Read: TestRail ID as External Ref"). A spreadsheet's columns are read by their own names.
 * Then the priorities of a tool's export that were read as another word the same way ("Read values: Normal as
 * Medium"): a priority is one of four, so the tool's own word for one is said. A type is kept as the tool names it.
 */
export function readUnderAnotherName(report: ImportMappingReport | null | undefined): string[] {
  const columns = (report?.columns ?? [])
    .filter((one) => one.state === 'read' && one.reads_as && !sameName(one.name, one.reads_as))
    .map((one) => `${one.name} as ${one.reads_as}`)
  const values = (report?.tool ? report.values ?? [] : [])
    .filter((one) => one.column === 'Priority' && !one.mapped && one.reads_as && !sameName(one.value, one.reads_as))
    .map((one) => `${one.value} as ${valueLabel(one.reads_as as string)}`)
  return [
    ...(columns.length ? [`Read: ${listed(columns)}`] : []),
    ...(values.length ? [`Read values: ${listed(values)}`] : []),
  ]
}

/**
 * What the preview says before the rows: how feature files or another tool's export are read (and what becomes of
 * a scenario or a case that has a test case), and what the file's own columns and words were read as.
 */
export function readAsLines(answer: { format: string; mode?: string; mapping_report?: ImportMappingReport | null }, applied: boolean): string[] {
  if (answer.format === GHERKIN) return applied ? [] : [answer.mode === 'upsert' ? FEATURE_TEXT_UPSERT : FEATURE_TEXT]
  const mapped = mappedLines(answer.mapping_report)
  if (applied) return mapped
  const tool = ofTool(answer.format, answer.mapping_report?.tool) ? [toolText(answer.mapping_report?.tool, answer.mode === 'upsert')] : []
  return [...tool, ...readUnderAnotherName(answer.mapping_report), ...mapped]
}

/** The refusal's list of the file's columns (`{code, message, mapping_report}`), else null. */
export function refusedReport(error: unknown): ImportMappingReport | null {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null | undefined)?.response?.data?.detail
  const report = detail && typeof detail === 'object' ? (detail as { mapping_report?: ImportMappingReport }).mapping_report : null
  return report && report.columns?.length > 0 ? report : null
}

// ── Saved mappings ────────────────────────────────────────────────────────────

const record = (value: unknown): Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}

/** The mapping a saved row holds; anything malformed is dropped rather than sent. */
export function savedMapping(view: Pick<SavedView, 'filters'>): ImportMapping {
  const { columns, values } = record(view.filters)
  return {
    columns: Object.fromEntries(Object.entries(record(columns)).filter((one): one is [string, string | null] => one[1] === null || typeof one[1] === 'string')),
    values: Object.fromEntries(Object.keys(VALUE_OPTIONS).flatMap((column) => {
      const found = Object.entries(record(record(values)[column])).filter((one): one is [string, string] => typeof one[1] === 'string')
      return found.length ? [[column, Object.fromEntries(found)]] : []
    })),
  }
}

/** The `filters` a mapping is saved with. */
export function mappingFilters(mapping: ImportMapping): Record<string, unknown> {
  return { kind: MAPPING_KIND, columns: mapping.columns, values: mapping.values }
}
