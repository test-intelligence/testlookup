/**
 * TM-2 E2 / E3 / E5 — the data exports' formats and copy (no React, no
 * fetching): a case's version history, the history of the cases a list shows,
 * a plan's results, and the requirement links with their results. `DataExportMenu` renders an
 * option list; the tests import these, so one sentence lives in one place.
 *
 * The server names each file (`Content-Disposition`); `fileName` is used only
 * when the browser cannot read that header.
 */
import { testManagementService, type DataExportFormat } from '@/services/testManagementService'

export interface DataExportOption {
  id: string
  label: string
  /** One line under the label: what the file is for. */
  hint: string
  url: string
  fileName: string
  mime: string
}

const MIME: Record<DataExportFormat, string> = {
  csv: 'text/csv;charset=utf-8',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  json: 'application/json',
}
const LABEL: Record<DataExportFormat, string> = { csv: 'CSV', xlsx: 'Excel', json: 'JSON' }
const HINT: Record<DataExportFormat, string> = {
  csv: 'For a spreadsheet or a script.',
  xlsx: 'A workbook for reading and sharing.',
  json: 'One document for scripts and other tools.',
}

function options(formats: readonly DataExportFormat[], stem: string, url: (format: DataExportFormat) => string): DataExportOption[] {
  return formats.map((format) => ({
    id: format,
    label: LABEL[format],
    hint: HINT[format],
    url: url(format),
    fileName: `${stem}.${format}`,
    mime: MIME[format],
  }))
}

export const HISTORY_EXPORT_LABEL = 'Export history'
export const HISTORY_EXPORT_NOTE = 'One row per saved version: what changed, who changed it and when.'
export const HISTORY_EXPORT_FAILED = 'The history export failed. Try again.'

/** Every saved version of one case. */
export function caseHistoryExportOptions(caseId: string): DataExportOption[] {
  return options(['csv', 'xlsx', 'json'], 'test-case-history', (format) => testManagementService.exportCaseHistoryUrl(caseId, format))
}

export const CASES_HISTORY_HEADING = 'Version history'
export const CASES_HISTORY_NOTE = 'Every saved version of the cases the filters show.'

/**
 * Every saved version of the cases the list's filters show (QA lead; one
 * project). These sit under the case formats in the Cases Export menu, so each
 * label says "History".
 */
export function casesHistoryExportOptions(projectId: string | null, params?: Record<string, unknown>): DataExportOption[] {
  const url = (format: DataExportFormat) => testManagementService.exportCasesHistoryUrl(projectId, format, params)
  return [
    { id: 'history-csv', label: 'History, CSV', hint: 'One row per saved version: what changed, who, when.',
      url: url('csv'), fileName: 'test-case-history.csv', mime: MIME.csv },
    { id: 'history-xlsx', label: 'History, Excel', hint: 'The same rows as a workbook.',
      url: url('xlsx'), fileName: 'test-case-history.xlsx', mime: MIME.xlsx },
  ]
}

export const PLAN_RESULTS_LABEL = 'Results'
export const PLAN_RESULTS_MENU_LABEL = 'Export plan results'
export const PLAN_RESULTS_NOTE = 'One row per case in the plan: the version run, the result, the tester, the date, the notes and the duration.'
/** With test plan runs on (TM-5), a test case has a row per result of every run. */
export const PLAN_RUN_RESULTS_NOTE = 'One row per result of every run, and one per test case that has not run in it: the run, the version run, the result, the tester, the date, the notes and the duration.'
export const PLAN_RESULTS_FAILED = 'The results export failed. Try again.'

/** A plan's results as data. */
export function planResultsExportOptions(planId: string): DataExportOption[] {
  return options(['xlsx', 'csv'], 'test-plan-results', (format) => testManagementService.exportPlanResultsUrl(planId, format as 'xlsx' | 'csv'))
}

export const RUN_RESULTS_LABEL = 'Export results'
export const RUN_RESULTS_MENU_LABEL = 'Export this run'
export const RUN_RESULTS_NOTE = 'One row per result of this run, and one per test case without a result: who it is assigned to, the result, the tester, the date and the notes.'

/** One test plan run as data (TM-5 X8). */
export function runResultsExportOptions(planId: string, runId: string): DataExportOption[] {
  return options(['xlsx', 'csv'], 'test-plan-results', (format) => testManagementService.exportPlanResultsUrl(planId, format as 'xlsx' | 'csv', runId))
}

export const TRACEABILITY_EXPORT_LABEL = 'Export links'
export const TRACEABILITY_EXPORT_MENU_LABEL = 'Export requirement links'
export const TRACEABILITY_EXPORT_NOTE = 'One row per link, with each requirement’s state and the last result of the case. A requirement nothing links has a row with no case.'
export const TRACEABILITY_EXPORT_FAILED = 'The requirement export failed. Try again.'

export const REQUIREMENTS_EXPORT_LABEL = 'Export'
export const REQUIREMENTS_EXPORT_MENU_LABEL = 'Export requirements and test cases'
export const REQUIREMENTS_EXPORT_NOTE = 'One row per link, for the chosen release and baseline: the requirement and its result, the test case, its last result and the run. A requirement nothing links has a row with no case.'

/** The project's requirement links with each requirement's state, and their results for one release or baseline when one is chosen. */
export function traceabilityExportOptions(projectId: string, scope: { releaseId?: string; baselineId?: string } = {}): DataExportOption[] {
  return options(['csv', 'xlsx', 'json'], 'requirement-traceability', (format) => testManagementService.exportTraceabilityUrl(projectId, format, scope))
}

export const BASELINE_EXPORT_LABEL = 'Export'
export const BASELINE_EXPORT_MENU_LABEL = 'Export this baseline'
export const BASELINE_EXPORT_NOTE = 'One row per test case: the frozen version, its status then, and what became of it since.'
export const BASELINE_EXPORT_FAILED = 'The baseline export failed. Try again.'

/** One baseline's test cases. */
export function baselineExportOptions(baselineId: string): DataExportOption[] {
  return options(['csv', 'xlsx', 'json'], 'baseline', (format) => testManagementService.exportBaselineUrl(baselineId, format))
}
