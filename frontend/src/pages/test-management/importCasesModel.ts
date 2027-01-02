/**
 * W13 TCL-04 — the Import section's copy and its pure helpers (no React, no
 * fetching). The section (`ImportCasesSection`) renders these strings; its
 * test imports them, so one sentence lives in one place.
 *
 * `IMPORT_TEMPLATE_HEADERS` mirrors the server's list
 * (`backend/app/core/test_library_vocab.py`); `tests/test_import_template_parity.py`
 * reads THIS file as text and pins the two equal — keep it one literal array.
 */
import type { ImportDuplicateOf, ImportHeaderReport, ImportMode, ImportRowResult, ImportSummary } from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'

export const IMPORT_TEMPLATE_HEADERS = ['Title', 'Type', 'Priority', 'Severity', 'Feature Area', 'Objective', 'Preconditions', 'Steps', 'Expected Result', 'Automated', 'Automation Status', 'Tags', 'Suite', 'Description', 'Test Data'] as const

export const IMPORT_TITLE = 'Import test cases'
export const IMPORT_TITLE_ID = 'tm-import-title'
export const IMPORT_ACCEPT = '.csv,.xlsx,.xml,.feature,.zip'
/** TM-1 I6: the format of Gherkin feature files. Their rows are scenarios: of one file, numbered by the line they start on. */
export const GHERKIN = 'gherkin'
/** What a check of feature files says under its summary: when cases are only added, and when they are also updated. */
export const FEATURE_TEXT =
  'Each scenario is a test case. A scenario that was imported before is left as it is: choose Update existing cases to update its test case.'
export const FEATURE_TEXT_UPSERT =
  'Each scenario is a test case. A scenario that was imported before updates its test case: its title, feature, rule, background, description, steps, examples and tags become what the file says. The rest of the test case stays.'
/**
 * TM-1 I5: the format of another tool's XML export. Which tool is read from the file, and the answer says whose
 * it is (`mapping_report.tool`): TestRail's, Zephyr Scale's and Jira's (the tests of Xray and of Zephyr Squad) are
 * the ones that are read.
 */
export const XML = 'xml'
/**
 * Whether an answer is of another tool's export. An XML file always is. A qTest export is an Excel workbook, so its
 * format is `xlsx` like any spreadsheet's: only the tool that the server names says that it is one.
 */
export function ofTool(format: string | undefined, tool: string | null | undefined): boolean {
  return format === XML || Boolean(tool)
}
/** What a case's ID is called in the tool that exported it. A test of Xray or Zephyr Squad is a Jira issue. */
const TOOL_CASE_IDS: Record<string, string> = {
  TestRail: 'TestRail ID', 'Zephyr Scale': 'Zephyr Scale key', Xray: 'Jira key', 'Zephyr Squad': 'Jira key', Jira: 'Jira key', qTest: 'qTest ID',
}
/**
 * What a check of another tool's export says under its summary: when cases are only added, and (`upsert`) when
 * they are also updated. Without a tool's name (an answer from before the server gave one) it names none.
 */
export function toolText(tool: string | null | undefined, upsert: boolean): string {
  const rows = `Each case of the ${tool ? `${tool} ` : ''}export is one row, in the order of the file.`
  if (!upsert) return `${rows} A case that was imported before is left as it is: choose Update existing cases to update its test case.`
  const id = (tool && TOOL_CASE_IDS[tool]) || 'ID in the tool that exported it'
  return `${rows} A case that was imported before updates its test case, found by its ${id}, in the columns the file has. The rest of the test case stays.`
}
export const TESTRAIL_TEXT = toolText('TestRail', false)
export const TESTRAIL_TEXT_UPSERT = toolText('TestRail', true)
export const ZEPHYR_SCALE_TEXT = toolText('Zephyr Scale', false)
export const ZEPHYR_SCALE_TEXT_UPSERT = toolText('Zephyr Scale', true)
export const XRAY_TEXT = toolText('Xray', false)
export const XRAY_TEXT_UPSERT = toolText('Xray', true)
export const QTEST_TEXT = toolText('qTest', false)
export const QTEST_TEXT_UPSERT = toolText('qTest', true)
const IMPORT_LIMITS =
  'CSV (UTF-8), Excel (a qTest export too) or an XML export of TestRail, Zephyr Scale or Xray, up to 50 MB and 50,000 rows, or Gherkin feature files: one, several, a folder or a .zip, up to 5 MB a file and 20 MB together. A large file is imported in the background.'
export const IMPORT_LIMITS_TEXT = `${IMPORT_LIMITS} Every case is imported as a Draft.`
/** In `upsert` mode the last sentence differs: an updated case is not made a Draft again. */
export const IMPORT_LIMITS_TEXT_UPSERT = `${IMPORT_LIMITS} A new case is imported as a Draft; an updated case keeps its status.`
/** TM-1 I1: an administrator's choice, for a move from another tool. */
export const IMPORT_STATUS_LABEL = 'Set the status from the file'
export const IMPORT_STATUS_HINT =
  'For a move from another tool. Each case takes the status in the Status column without a review, and the audit trail records it for each case. Nobody is recorded as the approver.'
export const IMPORT_LIMITS_TEXT_STATUS = `${IMPORT_LIMITS} A new case without a status in the file is a Draft.`
export const IMPORT_CHECKING_TEXT = 'Checking the file…'
export const IMPORT_APPLYING_TEXT = 'Importing…'
export const TEMPLATE_LINK_TEXT = 'Download the CSV template'
export const TEMPLATE_FILE_NAME = 'test-cases-template.csv'
export const IMPORT_CHECK_FAILED = 'The file could not be checked. Try again.'
export const IMPORT_APPLY_FAILED = 'The cases could not be imported. Try again.'

/**
 * TM-1 I1 — what the file does. `create` is the import as it always was;
 * `upsert` also updates the cases a row names in its ID column (a row with no
 * ID is still added as a Draft).
 */
export const IMPORT_MODE_LEGEND = 'What the file does'
export const IMPORT_MODE_OPTIONS: readonly { id: ImportMode; label: string; hint: string }[] = [
  { id: 'create', label: 'Add new cases', hint: 'Every row becomes a new case.' },
  { id: 'upsert', label: 'Update existing cases', hint: "A row with an ID updates that case, and so does a scenario or another tool's case that was imported before. Any other is added as a new case." },
]
export const IMPORT_UPSERT_TEXT =
  'To update cases, export them with all fields (Excel or CSV), edit that file and choose it here. Keep the ID and Version columns as exported: a case that changed after the export is reported as a conflict and is not overwritten.'

/** The chips over the preview: every row, then one outcome. */
export type ImportOutcomeFilter = 'all' | 'create' | 'update' | 'unchanged' | 'conflict' | 'duplicate' | 'invalid' | 'created' | 'updated' | 'skipped'

const OUTCOME_LABELS: Record<string, string> = {
  create: 'Create',
  duplicate: 'Duplicate',
  invalid: 'Invalid',
  created: 'Created',
  update: 'Update',
  unchanged: 'Unchanged',
  conflict: 'Conflict',
  updated: 'Updated',
  skipped: 'Not imported',
}

/** "Create" / "Duplicate" / "Invalid" / "Created" (and the update outcomes); an unknown outcome as written. */
export function outcomeLabel(outcome: string): string {
  return OUTCOME_LABELS[outcome] ?? outcome
}

/** The outcome pill's look: a `--ui-*` tint with its legible `-ink` (never a status hue as text on its tint). */
export const OUTCOME_TONE: Record<string, string> = {
  create: 'bg-[var(--ui-info-bg)] text-[var(--ui-info-ink)] border border-[var(--ui-info-bd)]',
  update: 'bg-[var(--ui-info-bg)] text-[var(--ui-info-ink)] border border-[var(--ui-info-bd)]',
  created: 'bg-[var(--ui-success-bg)] text-[var(--ui-success-ink)] border border-[var(--ui-success-bd)]',
  updated: 'bg-[var(--ui-success-bg)] text-[var(--ui-success-ink)] border border-[var(--ui-success-bd)]',
  duplicate: 'bg-[var(--ui-warning-bg)] text-[var(--ui-warning-ink)] border border-[var(--ui-warning-bd)]',
  conflict: 'bg-[var(--ui-warning-bg)] text-[var(--ui-warning-ink)] border border-[var(--ui-warning-bd)]',
  invalid: 'bg-[var(--ui-danger-bg)] text-[var(--ui-danger-ink)] border border-[var(--ui-danger-bd)]',
}

const plural = (n: number, one: string, many: string) => `${formatNumber(n)} ${n === 1 ? one : many}`

/** "20 rows", or "20 scenarios" of a feature file. */
export function rowCount(n: number, format?: string): string {
  return format === GHERKIN ? plural(n, 'scenario', 'scenarios') : plural(n, 'row', 'rows')
}

/** A `.zip`: several feature files, imported together. Its rows are numbered over all of them. */
export function isArchive(name: string | undefined): boolean {
  return Boolean(name?.toLowerCase().endsWith('.zip'))
}

/** A feature file, or a `.zip` of them. */
export function isFeatureFile(name: string | undefined): boolean {
  return Boolean(name?.toLowerCase().endsWith('.feature')) || isArchive(name)
}

/**
 * Another tool's export: an `.xml` file by its name, a workbook by the tool that its check named (qTest). Its cases
 * are found again by that tool's ID, so the file needs no ID or Version column.
 */
export function isToolExport(name: string | undefined, tool?: string | null): boolean {
  return Boolean(name?.toLowerCase().endsWith('.xml')) || Boolean(tool)
}

/** What the counts of a file are counts of: scenarios of one feature file, rows otherwise. Of several files a row can be a file that was not read. */
export function countedAs(format: string | undefined, fileName: string | undefined): string | undefined {
  return isArchive(fileName) ? undefined : format
}

/**
 * Where a row of several feature files is from: "checkout/pay.feature, line 12"; the file alone when it could not
 * be read. Of a qTest workbook, the sheet and the row its case starts on: "MD-2 Homepage, row 5".
 */
export function sourceLine(row: Pick<ImportRowResult, 'source_file' | 'source_line'>): string | null {
  if (!row.source_file) return null
  return row.source_line ? `${row.source_file}, line ${row.source_line}` : row.source_file
}

/**
 * The dry run's summary: "20 rows: 17 to create · 0 duplicates · 3 invalid".
 * In `upsert` mode the update outcomes follow the creates:
 * "20 rows: 3 to create · 12 to update · 2 unchanged · 1 conflict · 0 duplicates · 2 invalid".
 */
export function summaryLine(summary: ImportSummary, mode: ImportMode = 'create', format?: string): string {
  const parts = [`${formatNumber(summary.create)} to create`]
  if (mode === 'upsert') {
    parts.push(
      `${formatNumber(summary.update ?? 0)} to update`,
      `${formatNumber(summary.unchanged ?? 0)} unchanged`,
      plural(summary.conflict ?? 0, 'conflict', 'conflicts'),
    )
  }
  parts.push(plural(summary.duplicate, 'duplicate', 'duplicates'), `${formatNumber(summary.invalid)} invalid`)
  return `${rowCount(summary.rows, format)}: ${parts.join(' · ')}`
}

/**
 * After the apply: "17 cases imported as Draft. 3 rows were not imported."
 * (the second sentence only when some were not). In `upsert` mode:
 * "3 cases imported as Draft. 12 cases updated. 2 rows had no changes. 3 rows were not applied."
 * `applyStatus`: the cases have the file's status, so "as Draft" is left out.
 */
export function resultLine(summary: ImportSummary, mode: ImportMode = 'create', applyStatus = false, format?: string): string {
  const created = summary.created ?? 0
  const were = (n: number) => `${rowCount(n, format)} ${n === 1 ? 'was' : 'were'}`
  const head = `${plural(created, 'case', 'cases')} imported${applyStatus ? '' : ' as Draft'}.`
  if (mode !== 'upsert') {
    const notImported = Math.max(0, summary.rows - created)
    if (notImported === 0) return head
    return `${head} ${were(notImported)} not imported.`
  }
  const updated = summary.updated ?? 0
  const unchanged = summary.unchanged ?? 0
  const notApplied = Math.max(0, summary.rows - created - updated - unchanged)
  const sentences = [head, `${plural(updated, 'case', 'cases')} updated.`]
  if (unchanged > 0) sentences.push(`${rowCount(unchanged, format)} had no changes.`)
  if (notApplied > 0) sentences.push(`${were(notApplied)} not applied.`)
  return sentences.join(' ')
}

/** The apply's toast: "17 test cases imported"; with updates, "3 test cases imported, 12 updated" or "12 test cases updated". */
export function importToast(created: number, updated = 0): string {
  if (updated <= 0) return `${plural(created, 'test case', 'test cases')} imported`
  if (created <= 0) return `${plural(updated, 'test case', 'test cases')} updated`
  return `${plural(created, 'test case', 'test cases')} imported, ${formatNumber(updated)} updated`
}

/** The apply button: "Import 17 cases" (disabled at 0); with updates, "Update 12 cases" or "Update 12 and add 3 cases". */
export function applyLabel(create: number, update = 0): string {
  if (update <= 0) return `Import ${plural(create, 'case', 'cases')}`
  if (create <= 0) return `Update ${plural(update, 'case', 'cases')}`
  return `Update ${formatNumber(update)} and add ${plural(create, 'case', 'cases')}`
}

/** A changed field as the page names it; the API's name (`feature_area`) for one this list does not know. */
const FIELD_LABELS: Record<string, string> = {
  title: 'Title',
  test_type: 'Type',
  priority: 'Priority',
  severity: 'Severity',
  feature_area: 'Feature area',
  objective: 'Objective',
  preconditions: 'Preconditions',
  steps: 'Steps',
  expected_result: 'Expected result',
  is_automated: 'Automated',
  automation_status: 'Automation status',
  tags: 'Tags',
  suite_name: 'Suite',
  description: 'Description',
  test_data: 'Test data',
  parameters: 'Parameters',
  folder_id: 'Folder',
  folder_path: 'Folder',
  custom_fields: 'Custom fields',
  owner: 'Owner',
  external_ref: 'External ref',
  requirement_links: 'Requirements',
  status: 'Status',
}

/** An update row's fields: "Changes: Title, Steps" (null when the row names none). */
export function changedFieldsLine(fields: readonly string[] | null | undefined): string | null {
  if (!fields?.length) return null
  return `Changes: ${fields.map((field) => FIELD_LABELS[field] ?? field).join(', ')}`
}

/**
 * The header report: "Ignored columns: Status, Version" / "Unknown columns: Reviewer" (null when there are none);
 * "Not imported: Comments" of a feature file. Of another tool's export, what the file holds beside its columns
 * ("Not imported: Section descriptions") and its own columns that nothing was read from ("Columns not imported: Estimate").
 * `tool`: the tool whose export the server took the file for, which is what says so of a workbook.
 */
export function headerReportLines(headers: ImportHeaderReport | undefined, format?: string, tool?: string | null): { ignored: string | null; unknown: string | null } {
  const ignored = headers?.ignored ?? []
  const unknown = headers?.unknown ?? []
  const exported = ofTool(format, tool)
  return {
    ignored: ignored.length ? `${format === GHERKIN || exported ? 'Not imported' : 'Ignored columns'}: ${ignored.join(', ')}` : null,
    unknown: unknown.length ? `${exported ? 'Columns not imported' : 'Unknown columns'}: ${unknown.join(', ')}` : null,
  }
}

/** Whether the rows are numbered by the lines of ONE feature file (of several files they are rows 1, 2, 3 …). */
export function numberedByLine(format: string | undefined, archive = false): boolean {
  return format === GHERKIN && !archive
}

/** A duplicate's target: "TC-1a2b3c Login works" (an existing case) or "row 7" (an earlier row of the file; "line 7" of one feature file). */
export function duplicateTarget(dup: ImportDuplicateOf | null | undefined, format?: string, archive = false): string | null {
  if (!dup) return null
  if (dup.case_id) return `TC-${dup.case_id.slice(0, 6)}${dup.title ? ` ${dup.title}` : ''}`
  if (dup.row != null) return `${numberedByLine(format, archive) ? 'line' : 'row'} ${dup.row}`
  return null
}

export interface OutcomeChip {
  id: ImportOutcomeFilter
  label: string
  count: number
}

/** The chips in order, each with its count: All, then the outcomes this answer can hold (the update outcomes in `upsert` mode only). */
export function outcomeChips(
  rows: readonly ImportRowResult[],
  applied: boolean,
  mode: ImportMode = 'create',
): OutcomeChip[] {
  return [
    { id: 'all', label: 'All', count: rows.length },
    ...outcomesOf(applied, mode).map((id) => ({ id, label: outcomeLabel(id), count: rows.filter((row) => row.outcome === id).length })),
  ]
}

/** The outcomes an answer can hold, in the chips' order. */
export function outcomesOf(applied: boolean, mode: ImportMode): Exclude<ImportOutcomeFilter, 'all'>[] {
  const upsert = mode === 'upsert'
  return applied
    ? ['created', ...(upsert ? (['updated', 'unchanged', 'conflict'] as const) : []), 'duplicate', 'invalid']
    : ['create', ...(upsert ? (['update', 'unchanged', 'conflict'] as const) : []), 'duplicate', 'invalid']
}

export function filterRows(rows: readonly ImportRowResult[], filter: ImportOutcomeFilter): ImportRowResult[] {
  return filter === 'all' ? [...rows] : rows.filter((row) => row.outcome === filter)
}

/** U+FEFF, written by code point (a literal one is invisible in review). */
export const UTF8_BOM = String.fromCharCode(0xfeff)

/** The template a person fills in: the BOM (so Excel reads it as UTF-8) and the header row. */
export function templateCsv(): string {
  return `${UTF8_BOM}${IMPORT_TEMPLATE_HEADERS.join(',')}\r\n`
}

/**
 * The server's sentence of a failed write, for W13's in-page forms (this
 * section, the saved-view form, the requirement form, the target editor):
 * an `HTTPException` detail (a string, or `{ message }`), else the first
 * Pydantic item's `msg` (a 422 array), else `fallback`. Rendered as React text.
 */
export function serverSentence(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null | undefined)?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (Array.isArray(detail)) {
    const first = detail.find((item) => item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string')
    const msg = first ? String((first as { msg: string }).msg).replace(/^Value error, /, '').trim() : ''
    if (msg) return msg
  }
  if (detail && typeof detail === 'object') {
    const message = (detail as { message?: unknown }).message
    if (typeof message === 'string' && message.trim()) return message.trim()
  }
  return fallback
}
