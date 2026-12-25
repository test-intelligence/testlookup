/**
 * TM-2 E1 — the Cases export's formats and copy (no React, no fetching). The
 * menu (`ExportCasesMenu`) renders these; its test imports them, so one
 * sentence lives in one place.
 *
 * `excel` is the workbook the page has always written (`/cases/export/excel`),
 * unchanged. The three "all fields" formats come from `/cases/export/v2`: they
 * add the case's ID, each step's expected result (Steps JSON) and the
 * parameters, so the file can be edited and imported again without loss.
 */
import type { CaseExportV2Format } from '@/services/testManagementService'

export type CaseExportFormat = 'excel' | CaseExportV2Format

export interface CaseExportOption {
  id: CaseExportFormat
  label: string
  /** One line under the label: what the file is for. */
  hint: string
  /** The name the file is saved under when the server sends none. */
  fileName: string
  mime: string
}

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

export const CASE_EXPORT_OPTIONS: readonly CaseExportOption[] = [
  { id: 'excel', label: 'Excel', hint: 'A workbook for reading and sharing.', fileName: 'test-cases.xlsx', mime: XLSX },
  {
    id: 'xlsx-v2',
    label: 'Excel, all fields',
    hint: 'Adds the ID, step results and parameters. Can be edited and imported again.',
    fileName: 'test-cases-v2.xlsx',
    mime: XLSX,
  },
  { id: 'csv', label: 'CSV, all fields', hint: 'The same columns as a CSV file.', fileName: 'test-cases.csv', mime: 'text/csv;charset=utf-8' },
  { id: 'json', label: 'JSON', hint: 'One document for scripts and other tools.', fileName: 'test-cases.json', mime: 'application/json' },
]

export const EXPORT_MENU_LABEL = 'Export test cases'
export const EXPORT_SCOPE_TEXT = 'The file holds the cases the filters show.'
export const EXPORT_FAILED = 'The export failed. Try again.'
export const EXPORT_BUSY_TEXT = 'Exporting…'

export function exportOption(id: CaseExportFormat): CaseExportOption {
  return CASE_EXPORT_OPTIONS.find((option) => option.id === id) ?? CASE_EXPORT_OPTIONS[0]
}
