/**
 * W13 TCL-04: the Import section — the dry run on file choice, the preview's
 * chips and counts, the server's sentences inline, Import N only when N > 0,
 * the result line, React text for a formula title, the template's headers.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { unzipSync } from 'fflate'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import type { ImportRowResult, TestCaseImportResponse } from '@/types/test-library'

const importCases = vi.fn()
const toastSuccess = vi.fn()
const downloadBlob = vi.fn()

vi.mock('@/services/testLibraryService', () => ({
  testLibraryService: { importCases: (...args: unknown[]) => importCases(...args) },
}))
// Nothing imported yet: the list of imports and large files have their own test (BackgroundImport.test.tsx).
vi.mock('@/services/caseImportService', () => ({
  caseImportService: { list: vi.fn().mockResolvedValue({ items: [], total: 0, check: null }) },
}))
// No saved mapping: ImportMapping.test.tsx has those.
vi.mock('@/services/savedViewsService', () => ({ listSavedViews: vi.fn(async () => []) }))
vi.mock('@/utils/download', () => ({ downloadBlob: (...args: unknown[]) => downloadBlob(...args) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: (...a: unknown[]) => toastSuccess(...a), error: vi.fn() }) }))

import ImportCasesSection from './ImportCasesSection'
import {
  FEATURE_TEXT, FEATURE_TEXT_UPSERT, IMPORT_LIMITS_TEXT, IMPORT_LIMITS_TEXT_STATUS, IMPORT_STATUS_LABEL, IMPORT_TEMPLATE_HEADERS, TESTRAIL_TEXT,
  IMPORT_UPSERT_TEXT, QTEST_TEXT, QTEST_TEXT_UPSERT, TESTRAIL_TEXT_UPSERT, UTF8_BOM, XRAY_TEXT, XRAY_TEXT_UPSERT, ZEPHYR_SCALE_TEXT, ZEPHYR_SCALE_TEXT_UPSERT,
} from './importCasesModel'
import { useAuthStore } from '@/store/authStore'

const FORMULA_TITLE = '=HYPERLINK("http://x.test","click")'
const SCRIPT_TITLE = '<img src=x onerror=alert(1)>'

function row(n: number, outcome: string, over: Partial<ImportRowResult> = {}): ImportRowResult {
  return { row: n, outcome, title: `Case ${n}`, reasons: [], warnings: [], ...over }
}

function dryRun(): TestCaseImportResponse {
  const rows: ImportRowResult[] = []
  for (let n = 2; n <= 18; n += 1) rows.push(row(n, 'create'))
  rows[0] = row(2, 'create', { title: FORMULA_TITLE, warnings: ["Status 'approved' is ignored: imported cases start as Draft."] })
  rows[1] = row(3, 'create', { title: SCRIPT_TITLE })
  rows.push(row(19, 'invalid', { title: 'ab', reasons: ['Title is required (3 to 500 characters).'] }))
  rows.push(row(20, 'invalid', { reasons: ['Priority must be critical, high, medium or low (or P0 to P3).'] }))
  rows.push(row(21, 'invalid', { reasons: ['Automated must be Yes or No.'] }))
  return {
    project_id: 'p-1', dry_run: true, file_name: 'cases.csv', format: 'csv',
    headers: { recognised: ['Title', 'Priority'], ignored: ['Status', 'Version'], unknown: ['Reviewer'] },
    summary: { rows: 20, create: 17, duplicate: 0, invalid: 3, created: 0 },
    rows,
  }
}

function applied(): TestCaseImportResponse {
  const base = dryRun()
  return {
    ...base,
    dry_run: false,
    summary: { ...base.summary, created: 17 },
    rows: base.rows.map((r) => (r.outcome === 'create' ? { ...r, outcome: 'created', case_id: `case-${r.row}-0000` } : r)),
  }
}

const onClose = vi.fn()
const onImported = vi.fn()
const onOpenCase = vi.fn()

function Harness() {
  const slot = useInlineSlot<'create' | 'ai' | 'import' | 'folders'>()
  return <ImportCasesSection projectId="p-1" slot={slot} onClose={onClose} onImported={onImported} onOpenCase={onOpenCase} />
}

const FILE = new File(['Title\nLogin works\n'], 'cases.csv', { type: 'text/csv' })

function chooseFile(file: File = FILE) {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement
  fireEvent.change(input, { target: { files: [file] } })
}

function httpError(status: number, detail: unknown) {
  return Object.assign(new Error(`HTTP ${status}`), { response: { status, data: { detail } } })
}

beforeEach(() => {
  importCases.mockReset()
  toastSuccess.mockReset()
  downloadBlob.mockReset()
  onClose.mockReset()
  onImported.mockReset()
  onOpenCase.mockReset()
})

describe('ImportCasesSection', () => {
  it('is an in-page section named "Import test cases", never a dialog', () => {
    render(<Harness />)
    const section = screen.getByRole('region', { name: 'Import test cases' })
    expect(section.querySelector('#tm-import-title')).not.toBeNull()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByText('CSV (UTF-8), Excel (a qTest export too) or an XML export of TestRail, Zephyr Scale or Xray, up to 50 MB and 50,000 rows, or Gherkin feature files: one, several, a folder or a .zip, up to 5 MB a file and 20 MB together. A large file is imported in the background. Every case is imported as a Draft.')).toBeInTheDocument()
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    expect([input.accept, input.multiple]).toEqual(['.csv,.xlsx,.xml,.feature,.zip', true])
    expect(screen.getByRole('button', { name: 'Choose a folder' })).toBeEnabled()
    // Nothing is asked before a file is chosen.
    expect(importCases).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
  })

  it('runs the dry run as soon as a file is chosen and shows the preview', async () => {
    let resolve: (value: TestCaseImportResponse) => void = () => {}
    importCases.mockReturnValueOnce(new Promise<TestCaseImportResponse>((r) => { resolve = r }))
    render(<Harness />)
    chooseFile()
    expect(importCases).toHaveBeenCalledWith('p-1', FILE, true, 'create', false)
    expect(screen.getByText('Checking the file…')).toBeInTheDocument()
    resolve(dryRun())
    expect(await screen.findByText('20 rows: 17 to create · 0 duplicates · 3 invalid')).toBeInTheDocument()
    expect(screen.getByText('Ignored columns: Status, Version')).toBeInTheDocument()
    expect(screen.getByText('Unknown columns: Reviewer')).toBeInTheDocument()
    expect(document.querySelectorAll('[data-import-row]')).toHaveLength(20)
    expect(screen.getByText('Title is required (3 to 500 characters).')).toBeInTheDocument()
    expect(screen.getByText("Status 'approved' is ignored: imported cases start as Draft.")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Import 17 cases' })).toBeEnabled()
  })

  it('shows a feature file as its scenarios, with their lines and what is not imported', async () => {
    const file = new File(['Feature: Checkout'], 'Checkout.FEATURE')
    const answer: TestCaseImportResponse = {
      project_id: 'p-1', dry_run: true, file_name: file.name, format: 'gherkin', mapping_report: null,
      headers: { recognised: ['Feature', 'Scenario', 'Steps'], ignored: ['Feature description', 'Comments'], unknown: [] },
      summary: { rows: 2, create: 1, duplicate: 1, invalid: 0, created: 0 },
      rows: [row(5, 'create'), row(9, 'duplicate', { duplicate_of: { row: 5 } })],
    }
    importCases.mockResolvedValueOnce(answer)
    render(<Harness />)
    chooseFile(file)
    expect(await screen.findByText('2 scenarios: 1 to create · 1 duplicate · 0 invalid')).toBeInTheDocument()
    expect(screen.getByText(FEATURE_TEXT)).toBeInTheDocument()
    expect(screen.getByText('Not imported: Feature description, Comments')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Line' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Row' })).toBeNull()
    expect(screen.getByText('Duplicate of line 5')).toBeInTheDocument()
    // It has no columns: nothing to map.
    expect(document.querySelector('[data-import-map-open]')).toBeNull()

    importCases.mockResolvedValueOnce({
      ...answer, dry_run: false, summary: { ...answer.summary, created: 1 }, rows: [row(5, 'created', { case_id: 'case-5' }), answer.rows[1]],
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 case' }))
    expect(await screen.findByText('1 case imported as Draft. 1 scenario was not imported.')).toBeInTheDocument()
    expect(screen.queryByText(FEATURE_TEXT)).toBeNull()
  })

  describe('a TestRail export (TM-1 I5)', () => {
    const FILE_XML = new File(['<suite><name>Master</name></suite>'], 'master.xml', { type: 'text/xml' })
    const column = (name: string, state: string, reads_as: string | null = null) => ({ name, state, reads_as })
    const answer = (mode = 'create', over: Partial<TestCaseImportResponse> = {}): TestCaseImportResponse => ({
      project_id: 'p-1', dry_run: true, file_name: FILE_XML.name, format: 'xml', mode,
      headers: { recognised: ['TestRail ID', 'Title', 'Section', 'Priority', 'Steps'], ignored: ['Section descriptions'], unknown: ['Assigned To', 'Estimate', 'Field: Browsers'] },
      mapping_report: {
        tool: 'TestRail',
        columns: [
          column('TestRail ID', 'read', 'External Ref'), column('Title', 'read', 'Title'), column('Section', 'read', 'Folder path'),
          column('Priority', 'read', 'Priority'), column('Assigned To', 'unknown'), column('Estimate', 'unknown'), column('Steps', 'read', 'Steps JSON'),
          column('Field: Browsers', 'unknown'),
        ],
        targets: ['Title', 'Priority', 'Owner', 'Tags'],
        values: [{ column: 'Priority', value: 'High', rows: 3, mapped: false, reads_as: 'high' }],
      },
      summary: { rows: 3, create: 2, duplicate: 1, invalid: 0, created: 0 },
      rows: [row(1, 'create'), row(2, 'create'), row(3, 'duplicate', { duplicate_of: { row: 1 } })],
      ...over,
    })

    it('shows its cases as rows and says what its columns were read as', async () => {
      importCases.mockResolvedValueOnce(answer())
      render(<Harness />)
      chooseFile(FILE_XML)
      expect(await screen.findByText('3 rows: 2 to create · 1 duplicate · 0 invalid')).toBeInTheDocument()
      expect(importCases).toHaveBeenCalledWith('p-1', FILE_XML, true, 'create', false)
      const said = [...(document.querySelector('[data-import-headers]') as HTMLElement).querySelectorAll('p')].map((one) => one.textContent)
      expect(said).toEqual([
        TESTRAIL_TEXT,
        'Read: TestRail ID as External Ref, Section as Folder path, Steps as Steps JSON',
        'Not imported: Section descriptions',
        'Columns not imported: Assigned To, Estimate, Field: Browsers',
      ])
      expect(screen.getByRole('columnheader', { name: 'Row' })).toBeInTheDocument()
      expect(screen.getByText('Duplicate of row 1')).toBeInTheDocument()
      // Its columns can be mapped like a spreadsheet's: the step is offered, and it lists them.
      fireEvent.click(document.querySelector('[data-import-map-open]') as HTMLElement)
      expect(await screen.findByLabelText('Import the column Assigned To as')).toBeInTheDocument()

      importCases.mockResolvedValueOnce(answer('create', {
        dry_run: false, summary: { rows: 3, create: 2, duplicate: 1, invalid: 0, created: 2 },
        rows: [row(1, 'created', { case_id: 'case-1' }), row(2, 'created', { case_id: 'case-2' }), row(3, 'duplicate', { duplicate_of: { row: 1 } })],
      }))
      fireEvent.click(screen.getByRole('button', { name: 'Import 2 cases' }))
      expect(await screen.findByText('2 cases imported as Draft. 1 row was not imported.')).toBeInTheDocument()
      // After the import only what was left out is still said, not how the file would be read.
      expect(screen.queryByText(TESTRAIL_TEXT)).toBeNull()
      expect(screen.getByText('Columns not imported: Assigned To, Estimate, Field: Browsers')).toBeInTheDocument()
    })

    it('says what an update from a TestRail export does, instead of the ID and Version help', async () => {
      importCases.mockResolvedValueOnce(answer())
        .mockResolvedValueOnce(answer('upsert', { summary: { rows: 3, create: 0, update: 2, unchanged: 1, conflict: 0, duplicate: 0, invalid: 0, created: 0 }, rows: [row(1, 'update', { changed_fields: ['steps'] }), row(2, 'update', { changed_fields: ['priority'] }), row(3, 'unchanged')] }))
      render(<Harness />)
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      // No file yet: the help is for a spreadsheet, which needs the ID and Version columns.
      expect(document.querySelector('[data-import-upsert-help]')).toHaveTextContent('Keep the ID and Version columns as exported')
      fireEvent.click(screen.getByRole('radio', { name: /^Add new cases/ }))
      chooseFile(FILE_XML)
      expect(await screen.findByText(TESTRAIL_TEXT)).toBeInTheDocument()
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      expect(await screen.findByText(TESTRAIL_TEXT_UPSERT)).toBeInTheDocument()
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE_XML, true, 'upsert', false)
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
      expect(screen.queryByText(TESTRAIL_TEXT)).toBeNull()
      expect(screen.getByText('3 rows: 0 to create · 2 to update · 1 unchanged · 0 conflicts · 0 duplicates · 0 invalid')).toBeInTheDocument()
    })

    it('shows the sentence of a file that is no export the import reads', async () => {
      const sentence = "This XML file is not an export of test cases that the import reads. Of XML files, it reads the ones that Export to XML writes in TestRail and in Zephyr Scale, and the one that Jira's XML export writes of Xray's tests."
      importCases.mockRejectedValueOnce({ response: { status: 422, data: { detail: sentence } } })
      render(<Harness />)
      chooseFile(new File(['<testsuites/>'], 'junit.xml'))
      expect(await screen.findByRole('alert')).toHaveTextContent(sentence)
      expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
    })
  })

  describe('a Zephyr Scale export (TM-1 I5)', () => {
    const FILE_XML = new File(['<project><testCases/></project>'], 'atm-exporter.xml', { type: 'text/xml' })
    const column = (name: string, state: string, reads_as: string | null = null) => ({ name, state, reads_as })
    const answer = (mode = 'create', over: Partial<TestCaseImportResponse> = {}): TestCaseImportResponse => ({
      project_id: 'p-1', dry_run: true, file_name: FILE_XML.name, format: 'xml', mode,
      headers: { recognised: ['Key', 'Name', 'Folder', 'Priority', 'Steps'], ignored: ['Status', 'Folders with no test case'], unknown: ['Owner (Zephyr Scale)', 'Field: Browsers'] },
      mapping_report: {
        tool: 'Zephyr Scale',
        columns: [
          column('Key', 'read', 'External Ref'), column('Name', 'read', 'Title'), column('Folder', 'read', 'Folder path'), column('Status', 'ignored'),
          column('Priority', 'read', 'Priority'), column('Steps', 'read', 'Steps JSON'), column('Owner (Zephyr Scale)', 'unknown'), column('Field: Browsers', 'unknown'),
        ],
        targets: ['Title', 'Priority', 'Owner', 'Tags'],
        values: [
          { column: 'Priority', value: 'High', rows: 1, mapped: false, reads_as: 'high' },
          { column: 'Priority', value: 'Normal', rows: 2, mapped: false, reads_as: 'medium' },
        ],
      },
      summary: { rows: 3, create: 3, duplicate: 0, invalid: 0, created: 0 },
      rows: [row(1, 'create', { warnings: ['A picture in the text of the case was left out: the file has only its address.'] }), row(2, 'create'), row(3, 'create')],
      ...over,
    })

    it('says whose export it is, what its columns and its word for a priority were read as, and what was left out', async () => {
      importCases.mockResolvedValueOnce(answer())
      render(<Harness />)
      chooseFile(FILE_XML)
      expect(await screen.findByText('3 rows: 3 to create · 0 duplicates · 0 invalid')).toBeInTheDocument()
      const said = [...(document.querySelector('[data-import-headers]') as HTMLElement).querySelectorAll('p')].map((one) => one.textContent)
      expect(said).toEqual([
        ZEPHYR_SCALE_TEXT,
        'Read: Key as External Ref, Name as Title, Folder as Folder path, Steps as Steps JSON',
        'Read values: Normal as Medium',
        'Not imported: Status, Folders with no test case',
        'Columns not imported: Owner (Zephyr Scale), Field: Browsers',
      ])
      expect(screen.getByText('A picture in the text of the case was left out: the file has only its address.')).toBeInTheDocument()
      // The owner of a case is a Jira user: it is imported when somebody maps it, as any column.
      fireEvent.click(document.querySelector('[data-import-map-open]') as HTMLElement)
      expect(await screen.findByLabelText('Import the column Owner (Zephyr Scale) as')).toBeInTheDocument()
    })

    it('says that an update finds a case by its Zephyr Scale key, instead of the ID and Version help', async () => {
      importCases.mockResolvedValueOnce(answer())
        .mockResolvedValueOnce(answer('upsert', { summary: { rows: 3, create: 0, update: 1, unchanged: 2, conflict: 0, duplicate: 0, invalid: 0, created: 0 }, rows: [row(1, 'update', { changed_fields: ['steps'] }), row(2, 'unchanged'), row(3, 'unchanged')] }))
      render(<Harness />)
      chooseFile(FILE_XML)
      expect(await screen.findByText(ZEPHYR_SCALE_TEXT)).toBeInTheDocument()
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      expect(await screen.findByText(ZEPHYR_SCALE_TEXT_UPSERT)).toBeInTheDocument()
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE_XML, true, 'upsert', false)
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
      expect(screen.queryByText(ZEPHYR_SCALE_TEXT)).toBeNull()
      expect(screen.queryByText(TESTRAIL_TEXT_UPSERT)).toBeNull()
    })
  })

  describe("Jira's export of Xray's tests (TM-1 I5)", () => {
    const FILE_XML = new File(['<rss><channel/></rss>'], 'SearchRequest.xml', { type: 'text/xml' })
    const column = (name: string, state: string, reads_as: string | null = null) => ({ name, state, reads_as })
    const answer = (mode = 'create', over: Partial<TestCaseImportResponse> = {}): TestCaseImportResponse => ({
      project_id: 'p-1', dry_run: true, file_name: FILE_XML.name, format: 'xml', mode,
      headers: { recognised: ['Key', 'Summary', 'Priority', 'Test Type', 'Labels', 'Steps'], ignored: ['Status', 'Issues that are not tests: 2 (Bug, Story)', 'Comments'], unknown: ['Issue Type', 'Assignee', 'Field: Sprint'] },
      mapping_report: {
        tool: 'Xray',
        columns: [
          column('Key', 'read', 'External Ref'), column('Summary', 'read', 'Title'), column('Issue Type', 'unknown'), column('Status', 'ignored'),
          column('Priority', 'read', 'Priority'), column('Test Type', 'read', 'Type'), column('Labels', 'read', 'Tags'), column('Steps', 'read', 'Steps JSON'),
          column('Assignee', 'unknown'), column('Field: Sprint', 'unknown'),
        ],
        targets: ['Title', 'Priority', 'Owner', 'Tags'],
        values: [
          { column: 'Priority', value: 'Highest', rows: 1, mapped: false, reads_as: 'critical' },
          { column: 'Priority', value: 'Medium', rows: 1, mapped: false, reads_as: 'medium' },
          { column: 'Priority', value: 'Minor', rows: 1, mapped: false, reads_as: 'low' },
        ],
      },
      summary: { rows: 3, create: 3, duplicate: 0, invalid: 0, created: 0 },
      rows: [row(1, 'create'), row(2, 'create', { warnings: ['A step with an expected result and no text of its own was left out.'] }), row(3, 'create')],
      ...over,
    })

    it("says whose tests they are, what Jira's columns and its words for a priority were read as, and what was left out", async () => {
      importCases.mockResolvedValueOnce(answer())
      render(<Harness />)
      chooseFile(FILE_XML)
      expect(await screen.findByText('3 rows: 3 to create · 0 duplicates · 0 invalid')).toBeInTheDocument()
      const said = [...(document.querySelector('[data-import-headers]') as HTMLElement).querySelectorAll('p')].map((one) => one.textContent)
      expect(said).toEqual([
        XRAY_TEXT,
        'Read: Key as External Ref, Summary as Title, Test Type as Type, Labels as Tags, Steps as Steps JSON',
        'Read values: Highest as Critical, Minor as Low',
        'Not imported: Status, Issues that are not tests: 2 (Bug, Story), Comments',
        'Columns not imported: Issue Type, Assignee, Field: Sprint',
      ])
      expect(XRAY_TEXT).toBe('Each case of the Xray export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.')
    })

    it.each(['Xray', 'Zephyr Squad', 'Jira'])('says that an update finds a case of %s by its Jira key', async (tool) => {
      const named = (mode: string) => ({ ...answer(mode), mapping_report: { ...(answer().mapping_report as NonNullable<TestCaseImportResponse['mapping_report']>), tool } })
      importCases.mockResolvedValueOnce(named('create')).mockResolvedValueOnce(named('upsert'))
      render(<Harness />)
      chooseFile(FILE_XML)
      await screen.findByText('3 rows: 3 to create · 0 duplicates · 0 invalid')
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      expect(await screen.findByText(XRAY_TEXT_UPSERT.replace('Xray', tool))).toBeInTheDocument()
      expect(XRAY_TEXT_UPSERT).toContain('found by its Jira key, in the columns the file has.')
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
    })
  })

  describe('a qTest workbook (TM-1 I5)', () => {
    // It is an Excel workbook like any other: only the server's answer says that it is qTest's.
    const FILE_XLSX = new File(['PK'], 'Test Cases.xlsx')
    const column = (name: string, state: string, reads_as: string | null = null) => ({ name, state, reads_as })
    const answer = (mode = 'create', over: Partial<TestCaseImportResponse> = {}): TestCaseImportResponse => ({
      project_id: 'p-1', dry_run: true, file_name: FILE_XLSX.name, format: 'xlsx', mode,
      headers: { recognised: ['Name', 'Id', 'Type', 'Priority', 'Test Steps', 'Module'], ignored: ['Status', 'Test Step Attachment'], unknown: ['Assigned To', 'Version (qTest)'] },
      mapping_report: {
        tool: 'qTest',
        columns: [
          column('Name', 'read', 'Title'), column('Id', 'read', 'External Ref'), column('Status', 'ignored'), column('Type', 'read', 'Type'),
          column('Priority', 'read', 'Priority'), column('Assigned To', 'unknown'), column('Version (qTest)', 'unknown'),
          column('Test Steps', 'read', 'Steps JSON'), column('Module', 'read', 'Folder path'),
        ],
        targets: ['Title', 'Priority', 'Owner', 'Tags'],
        values: [
          { column: 'Priority', value: 'Urgent', rows: 1, mapped: false, reads_as: 'critical' },
          { column: 'Priority', value: 'Undecided', rows: 2, mapped: false, reads_as: 'medium' },
        ],
      },
      summary: { rows: 3, create: 3, duplicate: 0, invalid: 0, created: 0 },
      rows: [
        row(1, 'create', { source_file: 'MD-2 Homepage, row 2', source_line: null }), row(2, 'create', { source_file: 'MD-2 Homepage, row 5', source_line: null }),
        row(3, 'create', { source_file: 'MD-3 Checkout, row 2', source_line: null }),
      ],
      ...over,
    })

    it('is shown as a qTest export once the check says so: its columns, its words for a priority, and where each case is from', async () => {
      importCases.mockResolvedValueOnce(answer())
      render(<Harness />)
      chooseFile(FILE_XLSX)
      expect(await screen.findByText('3 rows: 3 to create · 0 duplicates · 0 invalid')).toBeInTheDocument()
      const said = [...(document.querySelector('[data-import-headers]') as HTMLElement).querySelectorAll('p')].map((one) => one.textContent)
      expect(said).toEqual([
        QTEST_TEXT,
        'Read: Name as Title, Id as External Ref, Test Steps as Steps JSON, Module as Folder path',
        'Read values: Urgent as Critical, Undecided as Medium',
        'Not imported: Status, Test Step Attachment',
        'Columns not imported: Assigned To, Version (qTest)',
      ])
      expect([...document.querySelectorAll('[data-import-source]')].map((one) => one.textContent)).toEqual([
        'MD-2 Homepage, row 2', 'MD-2 Homepage, row 5', 'MD-3 Checkout, row 2',
      ])
      fireEvent.click(document.querySelector('[data-import-map-open]') as HTMLElement)
      expect(await screen.findByLabelText('Import the column Assigned To as')).toBeInTheDocument()
    })

    it('says that an update finds a case by its qTest ID; the ID and Version help goes once the file is known as qTest\'s', async () => {
      importCases.mockResolvedValueOnce(answer())
        .mockResolvedValueOnce(answer('upsert', { summary: { rows: 3, create: 0, update: 1, unchanged: 2, conflict: 0, duplicate: 0, invalid: 0, created: 0 }, rows: [row(1, 'update', { changed_fields: ['steps'] }), row(2, 'unchanged'), row(3, 'unchanged')] }))
      render(<Harness />)
      chooseFile(FILE_XLSX)
      expect(await screen.findByText(QTEST_TEXT)).toBeInTheDocument()
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      // While the file is checked again it is still the qTest file: the help for a spreadsheet does not come back.
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
      expect(await screen.findByText(QTEST_TEXT_UPSERT)).toBeInTheDocument()
      expect(QTEST_TEXT_UPSERT).toContain('found by its qTest ID, in the columns the file has.')
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE_XLSX, true, 'upsert', false)
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
    })

    it('leaves a spreadsheet that names no tool as it was: its columns are unknown or ignored, and an update needs ID and Version', async () => {
      const plain = { ...answer(), file_name: 'cases.xlsx', mapping_report: { ...(answer().mapping_report as NonNullable<TestCaseImportResponse['mapping_report']>), tool: null },
        rows: [row(2, 'create'), row(3, 'create'), row(4, 'create')] }
      importCases.mockResolvedValueOnce(plain).mockResolvedValueOnce({ ...plain, mode: 'upsert' })
      render(<Harness />)
      chooseFile(new File(['PK'], 'cases.xlsx'))
      expect(await screen.findByText('3 rows: 3 to create · 0 duplicates · 0 invalid')).toBeInTheDocument()
      const said = [...(document.querySelector('[data-import-headers]') as HTMLElement).querySelectorAll('p')].map((one) => one.textContent)
      expect(said).toEqual([
        'Read: Name as Title, Id as External Ref, Test Steps as Steps JSON, Module as Folder path',
        'Ignored columns: Status, Test Step Attachment',
        'Unknown columns: Assigned To, Version (qTest)',
      ])
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      expect(await screen.findByText(IMPORT_UPSERT_TEXT)).toBeInTheDocument()
    })

    it('shows the help again when another file follows the qTest one', async () => {
      importCases.mockResolvedValueOnce(answer()).mockResolvedValueOnce(answer('upsert')).mockResolvedValueOnce(dryRun())
      render(<Harness />)
      chooseFile(FILE_XLSX)
      await screen.findByText(QTEST_TEXT)
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      await screen.findByText(QTEST_TEXT_UPSERT)
      chooseFile()
      expect(await screen.findByText(IMPORT_UPSERT_TEXT)).toBeInTheDocument()
    })
  })

  describe('several feature files (TM-1 I6)', () => {
    const feature = (name: string, text: string, folderPath?: string) => {
      const file = new File([text], name)
      if (folderPath) Object.defineProperty(file, 'webkitRelativePath', { value: folderPath })
      return file
    }
    const answer = (fileName: string, mode = 'create'): TestCaseImportResponse => ({
      project_id: 'p-1', dry_run: true, file_name: fileName, format: 'gherkin', mode, mapping_report: null,
      headers: { recognised: ['Feature', 'Scenario', 'Steps'], ignored: ['1 other file'], unknown: [] },
      summary: { rows: 4, create: 2, duplicate: 1, invalid: 1, created: 0 },
      rows: [
        row(1, 'invalid', { title: null, source_file: 'broken.feature', source_line: null, reasons: ['The feature file could not be read.'] }),
        row(2, 'create', { source_file: 'login.feature', source_line: 2 }),
        row(3, 'create', { source_file: 'shop/pay.feature', source_line: 8 }),
        row(4, 'duplicate', { source_file: 'shop/pay.feature', source_line: 14, duplicate_of: { row: 3 } }),
      ],
    })
    const sent = () => importCases.mock.calls[importCases.mock.calls.length - 1][1] as File
    const names = async (file: File) => Object.keys(unzipSync(new Uint8Array(await file.arrayBuffer())))

    it('sends several chosen feature files as one zip and says where each row is from', async () => {
      importCases.mockResolvedValueOnce(answer('feature-files.zip'))
      render(<Harness />)
      const input = document.querySelector('[data-import-file]') as HTMLInputElement
      fireEvent.change(input, { target: { files: [feature('login.feature', 'Feature: Login\n'), feature('pay.feature', 'Feature: Pay\n')] } })
      expect(await screen.findByText('4 rows: 2 to create · 1 duplicate · 1 invalid')).toBeInTheDocument()
      expect([sent().name, await names(sent())]).toEqual(['feature-files.zip', ['login.feature', 'pay.feature']])
      expect(document.querySelector('[data-import-packed]')).toHaveTextContent('2 feature files')
      expect(screen.getByRole('columnheader', { name: 'Row' })).toBeInTheDocument()
      expect(screen.queryByRole('columnheader', { name: 'Line' })).toBeNull()
      expect([...document.querySelectorAll('[data-import-source]')].map((one) => one.textContent)).toEqual([
        'broken.feature', 'login.feature, line 2', 'shop/pay.feature, line 8', 'shop/pay.feature, line 14',
      ])
      expect(screen.getByText('Duplicate of row 3')).toBeInTheDocument()
      expect(screen.getByText('Not imported: 1 other file')).toBeInTheDocument()
      expect(screen.getByText(FEATURE_TEXT)).toBeInTheDocument()

      // What was imported is counted in rows as well: one of them is a file, not a scenario.
      const before = answer('feature-files.zip')
      importCases.mockResolvedValueOnce({
        ...before, dry_run: false, summary: { ...before.summary, created: 2 },
        rows: before.rows.map((one) => (one.outcome === 'create' ? { ...one, outcome: 'created', case_id: `case-${one.row}` } : one)),
      })
      fireEvent.click(screen.getByRole('button', { name: 'Import 2 cases' }))
      expect(await screen.findByText('2 cases imported as Draft. 2 rows were not imported.')).toBeInTheDocument()
      expect(importCases.mock.calls[1][1]).toBe(importCases.mock.calls[0][1])
      expect(screen.getByRole('columnheader', { name: 'Row' })).toBeInTheDocument()
    })

    it('goes by the last choice when an earlier one was still being packed', async () => {
      importCases.mockResolvedValueOnce(dryRun())
      render(<Harness />)
      let release: (bytes: ArrayBuffer) => void = () => {}
      const slow = feature('login.feature', 'Feature: Login\n')
      Object.defineProperty(slow, 'arrayBuffer', { value: () => new Promise<ArrayBuffer>((resolve) => { release = resolve }) })
      const input = document.querySelector('[data-import-file]') as HTMLInputElement
      fireEvent.change(input, { target: { files: [slow, feature('pay.feature', 'Feature: Pay\n')] } })
      expect(importCases).not.toHaveBeenCalled()
      chooseFile()
      expect(await screen.findByText('20 rows: 17 to create · 0 duplicates · 3 invalid')).toBeInTheDocument()
      await act(async () => {
        release(new TextEncoder().encode('Feature: Login\n').buffer as ArrayBuffer)
        await new Promise((done) => setTimeout(done, 0))
      })
      // The zip of the first choice is ready only now. It is not checked, and the preview stays that of the CSV file.
      expect(importCases.mock.calls.map((call) => (call[1] as File).name)).toEqual(['cases.csv'])
      expect(document.querySelector('[data-import-packed]')).toBeNull()
      expect(screen.getByText('20 rows: 17 to create · 0 duplicates · 3 invalid')).toBeInTheDocument()
    })

    it('packs the feature files of a chosen folder, named after it', async () => {
      importCases.mockResolvedValueOnce(answer('features.zip'))
      render(<Harness />)
      const folder = document.querySelector('[data-import-folder-input]') as HTMLInputElement
      const opened = vi.spyOn(folder, 'click')
      const emptied = vi.spyOn(folder, 'value', 'set')
      fireEvent.click(screen.getByRole('button', { name: 'Choose a folder' }))
      expect(opened).toHaveBeenCalledTimes(1)
      expect(folder.hasAttribute('webkitdirectory')).toBe(true)
      fireEvent.change(folder, { target: { files: [
        feature('login.feature', 'Feature: Login\n', 'features/login.feature'),
        feature('pay.feature', 'Feature: Pay\n', 'features/shop/pay.feature'),
        feature('README.md', 'x', 'features/README.md'),
        feature('a.feature', 'x', 'features/node_modules/pkg/a.feature'),
      ] } })
      expect(await screen.findByText('4 rows: 2 to create · 1 duplicate · 1 invalid')).toBeInTheDocument()
      expect([sent().name, await names(sent())]).toEqual(['features.zip', ['login.feature', 'shop/pay.feature']])
      expect(document.querySelector('[data-import-packed]')).toHaveTextContent('2 feature files from the folder features')
      // The input is emptied: the browser reports no change for a folder that the input still holds, and it can be chosen again.
      expect(emptied.mock.calls).toEqual([['']])
    })

    it('takes the preview of the file before away when the next choice is not imported', async () => {
      importCases.mockResolvedValueOnce(dryRun())
      render(<Harness />)
      chooseFile()
      expect(await screen.findByRole('button', { name: 'Import 17 cases' })).toBeEnabled()
      const input = document.querySelector('[data-import-file]') as HTMLInputElement
      fireEvent.change(input, { target: { files: [feature('login.feature', 'Feature: Login\n'), FILE] } })
      expect(await screen.findByText('Choose one CSV, Excel, XML or .zip file, or feature files only.')).toBeInTheDocument()
      // Nothing of cases.csv is left to import by mistake: no rows, no button, no name of the file.
      expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
      expect(document.querySelectorAll('[data-import-row]')).toHaveLength(0)
      expect(screen.queryByText('20 rows: 17 to create · 0 duplicates · 3 invalid')).toBeNull()
      expect(importCases).toHaveBeenCalledTimes(1)
    })

    it('says why a mixed choice or a folder without feature files is not imported, and sends nothing', async () => {
      render(<Harness />)
      const input = document.querySelector('[data-import-file]') as HTMLInputElement
      fireEvent.change(input, { target: { files: [feature('login.feature', 'Feature: Login\n'), FILE] } })
      expect(await screen.findByText('Choose one CSV, Excel, XML or .zip file, or feature files only.')).toBeInTheDocument()
      const folder = document.querySelector('[data-import-folder-input]') as HTMLInputElement
      fireEvent.change(folder, { target: { files: [feature('README.md', 'x', 'docs/README.md')] } })
      expect(await screen.findByText('The folder has no .feature file.')).toBeInTheDocument()
      expect(importCases).not.toHaveBeenCalled()
      expect(document.querySelector('[data-import-packed]')).toBeNull()
      expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
    })

    it('says so when a chosen file cannot be read', async () => {
      render(<Harness />)
      const gone = feature('login.feature', 'Feature: Login\n')
      Object.defineProperty(gone, 'arrayBuffer', { value: () => Promise.reject(new Error('NotFoundError')) })
      const input = document.querySelector('[data-import-file]') as HTMLInputElement
      fireEvent.change(input, { target: { files: [gone, feature('pay.feature', 'Feature: Pay\n')] } })
      expect(await screen.findByText('The files could not be read. Choose them again.')).toBeInTheDocument()
      expect(importCases).not.toHaveBeenCalled()
    })

    it('says what an update from feature files does, instead of the ID and Version help', async () => {
      const file = feature('login.feature', 'Feature: Login\n')
      importCases.mockResolvedValueOnce({ ...answer(file.name), rows: [row(2, 'create')] })
        .mockResolvedValueOnce({ ...answer(file.name, 'upsert'), rows: [row(2, 'update', { changed_fields: ['steps'] })] })
      render(<Harness />)
      chooseFile(file)
      expect(await screen.findByText(FEATURE_TEXT)).toBeInTheDocument()
      fireEvent.click(screen.getByRole('radio', { name: /^Update existing cases/ }))
      expect(await screen.findByText(FEATURE_TEXT_UPSERT)).toBeInTheDocument()
      expect(importCases).toHaveBeenLastCalledWith('p-1', file, true, 'upsert', false)
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
      expect(screen.queryByText(FEATURE_TEXT)).toBeNull()
    })
  })

  it('names the folders the file brings, before and after', async () => {
    importCases.mockResolvedValueOnce({ ...dryRun(), new_folders: ['Shop', 'Shop/Payments'] })
    render(<Harness />)
    chooseFile()
    expect(await screen.findByText('2 new folders: Shop, Shop / Payments')).toBeInTheDocument()
    importCases.mockResolvedValueOnce({ ...applied(), new_folders: ['Shop', 'Shop/Payments'] })
    fireEvent.click(screen.getByRole('button', { name: 'Import 17 cases' }))
    expect(await screen.findByText('2 new folders created: Shop, Shop / Payments')).toBeInTheDocument()
  })

  it('filters the preview by outcome with counted chips', async () => {
    importCases.mockResolvedValueOnce(dryRun())
    render(<Harness />)
    chooseFile()
    await screen.findByText('20 rows: 17 to create · 0 duplicates · 3 invalid')
    const chips = within(screen.getByRole('group', { name: 'Show rows' })).getAllByRole('button')
    expect(chips.map((chip) => chip.textContent)).toEqual(['All 20', 'Create 17', 'Duplicate 0', 'Invalid 3'])
    fireEvent.click(screen.getByRole('button', { name: 'Invalid 3' }))
    const shown = Array.from(document.querySelectorAll('[data-import-row]'))
    expect(shown.map((tr) => tr.getAttribute('data-outcome'))).toEqual(['invalid', 'invalid', 'invalid'])
    expect(screen.getByRole('button', { name: 'Invalid 3' })).toHaveAttribute('aria-pressed', 'true')
  })

  it.each([
    [422, { code: 'import_conflict', message: 'The cases changed while the file was being imported: check it again.' }],
    [400, 'Upload a .csv, .xlsx or .feature file, an .xml export of TestRail, Zephyr Scale or Xray, or a .zip of feature files.'],
    [400, 'An .xls workbook is not read. Open it in a spreadsheet program, save it as an Excel workbook (.xlsx) and upload that file.'],
  ])('renders the server sentence of a %i in the section', async (status, detail) => {
    const sentence = typeof detail === 'string' ? detail : detail.message
    importCases.mockRejectedValueOnce(httpError(status, detail))
    render(<Harness />)
    chooseFile()
    expect(await screen.findByRole('alert')).toHaveTextContent(sentence)
    expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
  })

  it('keeps Import disabled when nothing would be created', async () => {
    importCases.mockResolvedValueOnce({
      ...dryRun(),
      summary: { rows: 2, create: 0, duplicate: 1, invalid: 1, created: 0 },
      rows: [
        row(2, 'duplicate', { duplicate_of: { case_id: '1a2b3c4d-0000-0000-0000-000000000000', title: 'Login works' }, reasons: ['Same title, objective, steps and expected result as an existing case.'] }),
        row(3, 'duplicate', { duplicate_of: { row: 2 } }),
      ],
    })
    render(<Harness />)
    chooseFile()
    expect(await screen.findByRole('button', { name: 'Import 0 cases' })).toBeDisabled()
    expect(screen.getByText('Duplicate of TC-1a2b3c Login works')).toBeInTheDocument()
    expect(screen.getByText('Duplicate of row 2')).toBeInTheDocument()
  })

  it('applies the same file, then shows the result line and opens a created case', async () => {
    importCases.mockResolvedValueOnce(dryRun()).mockResolvedValueOnce(applied())
    render(<Harness />)
    chooseFile()
    fireEvent.click(await screen.findByRole('button', { name: 'Import 17 cases' }))
    expect(await screen.findByText('17 cases imported as Draft. 3 rows were not imported.')).toBeInTheDocument()
    expect(importCases).toHaveBeenLastCalledWith('p-1', FILE, false, 'create', false)
    expect(importCases).toHaveBeenCalledTimes(2)
    expect(toastSuccess).toHaveBeenCalledWith('17 test cases imported')
    expect(onImported).toHaveBeenCalledWith(17)
    expect(within(screen.getByRole('group', { name: 'Show rows' })).getByRole('button', { name: 'Created 17' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Case 4' }))
    expect(onOpenCase).toHaveBeenCalledWith('case-4-0000')
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(onClose).toHaveBeenCalled()
  })

  it('shows imported text as text: a formula and markup are characters, not a link or an element', async () => {
    importCases.mockResolvedValueOnce(dryRun())
    const { container } = render(<Harness />)
    chooseFile()
    expect(await screen.findByText(FORMULA_TITLE)).toBeInTheDocument()
    expect(screen.getByText(SCRIPT_TITLE)).toBeInTheDocument()
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('a[href]')).toBeNull()
  })

  it('downloads a CSV template holding exactly the server headers', async () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Download the CSV template' }))
    expect(downloadBlob).toHaveBeenCalledTimes(1)
    const [blob, name] = downloadBlob.mock.calls[0] as [Blob, string]
    expect(name).toBe('test-cases-template.csv')
    // Blob.text() decodes UTF-8 and drops a leading BOM; strip it anyway in case the runtime keeps it.
    const text = (await blob.text()).replace(UTF8_BOM, '')
    expect(blob.type).toBe('text/csv;charset=utf-8')
    expect(text.trim().split(',')).toEqual([...IMPORT_TEMPLATE_HEADERS])
    expect(IMPORT_TEMPLATE_HEADERS).toEqual([
      'Title', 'Type', 'Priority', 'Severity', 'Feature Area', 'Objective', 'Preconditions', 'Steps',
      'Expected Result', 'Automated', 'Automation Status', 'Tags', 'Suite', 'Description', 'Test Data',
    ])
    expect(importCases).not.toHaveBeenCalled()
  })

  it('answers only the latest file when a second is chosen during a check', async () => {
    let first: (value: TestCaseImportResponse) => void = () => {}
    importCases
      .mockReturnValueOnce(new Promise<TestCaseImportResponse>((r) => { first = r }))
      .mockResolvedValueOnce({ ...dryRun(), summary: { rows: 1, create: 1, duplicate: 0, invalid: 0 }, rows: [row(2, 'create')] })
    render(<Harness />)
    chooseFile()
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    // The input is disabled mid-check; a programmatic change still reaches the handler.
    fireEvent.change(input, { target: { files: [new File(['Title\nx\n'], 'b.csv')] } })
    await waitFor(() => expect(screen.getByText('1 row: 1 to create · 0 duplicates · 0 invalid')).toBeInTheDocument())
    first(dryRun())
    await Promise.resolve()
    expect(screen.queryByText('20 rows: 17 to create · 0 duplicates · 3 invalid')).toBeNull()
  })
  describe('Update existing cases (TM-1 I1)', () => {
    const CASE_A = 'aaaaaaaa-1111-4111-8111-111111111111'
    const CASE_B = 'bbbbbbbb-2222-4222-8222-222222222222'

    function upsertDryRun(): TestCaseImportResponse {
      return {
        project_id: 'p-1', dry_run: true, file_name: 'cases.csv', format: 'csv', mode: 'upsert',
        headers: { recognised: ['Title', 'ID', 'Version', 'Steps JSON'], ignored: [], unknown: [] },
        summary: { rows: 6, create: 1, duplicate: 0, invalid: 1, created: 0, update: 2, unchanged: 1, conflict: 1, updated: 0 },
        rows: [
          row(2, 'update', { case_id: CASE_A, changed_fields: ['title', 'steps'] }),
          row(3, 'update', { case_id: CASE_B, changed_fields: ['feature_area'], warnings: ["Status 'approved' is not applied: the case keeps the status it has."] }),
          row(4, 'unchanged', { case_id: 'cccccccc-0000-4000-8000-000000000000' }),
          row(5, 'conflict', { case_id: 'dddddddd-0000-4000-8000-000000000000', reasons: ['The case is at version 5 and the file has version 3: it changed after the export. Export it again and reapply the edit.'] }),
          row(6, 'create'),
          row(7, 'invalid', { reasons: ['ID does not name a test case of this project.'] }),
        ],
      }
    }

    function upsertApplied(): TestCaseImportResponse {
      const base = upsertDryRun()
      return {
        ...base,
        dry_run: false,
        summary: { ...base.summary, created: 1, updated: 2 },
        rows: base.rows.map((r) => {
          if (r.outcome === 'update') return { ...r, outcome: 'updated' }
          if (r.outcome === 'create') return { ...r, outcome: 'created', case_id: 'eeeeeeee-0000-4000-8000-000000000000' }
          return r
        }),
      }
    }

    const pick = (name: string) => fireEvent.click(screen.getByRole('radio', { name: new RegExp(`^${name}`) }))

    it('offers the two modes, Add new cases chosen, and explains an update only once it is chosen', () => {
      render(<Harness />)
      const group = screen.getByRole('group', { name: 'What the file does' })
      expect(within(group).getAllByRole('radio').map((r) => (r as HTMLInputElement).checked)).toEqual([true, false])
      expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
      pick('Update existing cases')
      expect(document.querySelector('[data-import-upsert-help]')).toHaveTextContent('Keep the ID and Version columns as exported')
      // An updated case is not made a Draft again, so the limits line no longer says every case is.
      expect(screen.getByText(/A new case is imported as a Draft; an updated case keeps its status\.$/)).toBeInTheDocument()
      expect(screen.queryByText(/Every case is imported as a Draft\.$/)).toBeNull()
      // Choosing a mode asks nothing until there is a file.
      expect(importCases).not.toHaveBeenCalled()
    })

    it('checks the file as an update and says what each row changes', async () => {
      importCases.mockResolvedValueOnce(upsertDryRun())
      render(<Harness />)
      pick('Update existing cases')
      chooseFile()
      expect(importCases).toHaveBeenCalledWith('p-1', FILE, true, 'upsert', false)
      expect(await screen.findByText('6 rows: 1 to create · 2 to update · 1 unchanged · 1 conflict · 0 duplicates · 1 invalid')).toBeInTheDocument()
      const chips = within(screen.getByRole('group', { name: 'Show rows' })).getAllByRole('button')
      expect(chips.map((chip) => chip.textContent)).toEqual(['All 6', 'Create 1', 'Update 2', 'Unchanged 1', 'Conflict 1', 'Duplicate 0', 'Invalid 1'])
      expect(screen.getByText('Changes: Title, Steps')).toBeInTheDocument()
      expect(screen.getByText('Changes: Feature area')).toBeInTheDocument()
      expect(screen.getByText(/^The case is at version 5 and the file has version 3/)).toBeInTheDocument()
      expect(screen.getByText("Status 'approved' is not applied: the case keeps the status it has.")).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Update 2 and add 1 case' })).toBeEnabled()
    })

    it('applies in the same mode, then reports the updates and opens an updated case', async () => {
      importCases.mockResolvedValueOnce(upsertDryRun()).mockResolvedValueOnce(upsertApplied())
      render(<Harness />)
      pick('Update existing cases')
      chooseFile()
      fireEvent.click(await screen.findByRole('button', { name: 'Update 2 and add 1 case' }))
      expect(await screen.findByText('1 case imported as Draft. 2 cases updated. 1 row had no changes. 2 rows were not applied.')).toBeInTheDocument()
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE, false, 'upsert', false)
      expect(toastSuccess).toHaveBeenCalledWith('1 test case imported, 2 updated')
      expect(onImported).toHaveBeenCalledWith(3)
      const chips = within(screen.getByRole('group', { name: 'Show rows' })).getAllByRole('button')
      expect(chips.map((chip) => chip.textContent)).toEqual(['All 6', 'Created 1', 'Updated 2', 'Unchanged 1', 'Conflict 1', 'Duplicate 0', 'Invalid 1'])
      fireEvent.click(screen.getByRole('button', { name: 'Case 2' }))
      expect(onOpenCase).toHaveBeenCalledWith(CASE_A)
    })

    it('checks the chosen file again when the mode changes', async () => {
      importCases.mockResolvedValueOnce(dryRun()).mockResolvedValueOnce(upsertDryRun())
      render(<Harness />)
      chooseFile()
      await screen.findByText('20 rows: 17 to create · 0 duplicates · 3 invalid')
      pick('Update existing cases')
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE, true, 'upsert', false)
      expect(await screen.findByRole('button', { name: 'Update 2 and add 1 case' })).toBeEnabled()
      expect(importCases).toHaveBeenCalledTimes(2)
    })

    it('keeps the button disabled when the file would change nothing', async () => {
      importCases.mockResolvedValueOnce({
        ...upsertDryRun(),
        summary: { rows: 2, create: 0, duplicate: 0, invalid: 0, created: 0, update: 0, unchanged: 1, conflict: 1, updated: 0 },
        rows: upsertDryRun().rows.slice(2, 4),
      })
      render(<Harness />)
      pick('Update existing cases')
      chooseFile()
      expect(await screen.findByRole('button', { name: 'Import 0 cases' })).toBeDisabled()
      // A row that is not applied is not a link to its case.
      expect(screen.queryByRole('button', { name: 'Case 4' })).toBeNull()
    })

    it('opens a row to the old and the new value of each change', async () => {
      const answer = upsertDryRun()
      answer.rows[0] = row(2, 'update', {
        case_id: CASE_A, changed_fields: ['external_ref', 'folder_path', 'owner', 'priority', 'requirement_links', 'steps'],
        changes: [
          { field: 'priority', label: 'Priority', before: 'medium', after: 'high' },
          { field: 'steps', label: 'Steps', steps: [{ position: 1, kind: 'changed', part: 'expected_result', before: 'Two items', after: '<b>Three</b>' }] },
          { field: 'requirement_links', label: 'Requirements', requirement_links: [{ requirement_key: 'REQ-7', kind: 'added', before: null, after: 'verifies' }] },
          { field: 'external_ref', label: 'External ref', before: null, after: 'testrail:C9' },
          { field: 'owner', label: 'Owner', before: 'enzo', after: null },
          { field: 'folder_path', label: 'Folder', before: null, after: 'Checkout/Cards' },
        ],
      })
      answer.rows[1] = row(3, 'update', { case_id: CASE_B, changed_fields: ['feature_area'], changes: null })
      answer.rows[4] = row(6, 'update', { case_id: CASE_B, changed_fields: ['status'], changes: [], new_status: 'active' })
      importCases.mockResolvedValueOnce(answer)
      render(<Harness />)
      pick('Update existing cases')
      chooseFile()
      const toggle = await screen.findByRole('button', { name: 'Changes: External ref, Folder, Owner, Priority, Requirements, Steps' })
      expect(toggle).toHaveAttribute('aria-expanded', 'false')
      expect(screen.queryByTestId('import-changes-2')).toBeNull()
      fireEvent.click(toggle)
      const lines = within(screen.getByTestId('import-changes-2')).getAllByRole('listitem').map((line) => line.textContent)
      expect(lines).toHaveLength(6)
      expect(lines[0]).toContain('Priority')
      expect(lines[0]).toContain('medium')
      expect(lines[0]).toContain('high')
      expect(lines[1]).toContain('Step 1 expected')
      expect(lines[1]).toContain('<b>Three</b>')
      expect(lines[2]).toContain('Requirement REQ-7 linked')
      expect(lines[3]).toContain('testrail:C9')
      expect(lines[4]).toContain('Unassigned')
      expect(lines[5]).toContain('Checkout/Cards')
      fireEvent.click(toggle)
      expect(screen.queryByTestId('import-changes-2')).toBeNull()
      // Past what one answer shows, a row names its fields and opens to nothing.
      expect(screen.getByText('Changes: Feature area')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Changes: Feature area' })).toBeNull()
      expect(screen.getByText('Changes: Status')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Changes: Status' })).toBeNull()
      // An update says its status among its changes, not a second time.
      expect(document.querySelector('[data-import-status]')).toBeNull()
    })
  })

  describe('Set the status from the file (TM-1 I1, decision D1)', () => {
    const as = (role: string) => useAuthStore.setState({ user: { id: 'u-1', role } as never })
    const option = () => screen.queryByRole('checkbox', { name: new RegExp(`^${IMPORT_STATUS_LABEL}`) })
    afterEach(() => useAuthStore.setState({ user: null }))

    it.each(['TESTER', 'QA_LEAD'])('is not offered to a %s', (role) => {
      as(role)
      render(<Harness />)
      expect(option()).toBeNull()
    })

    it('is an administrator\'s choice, off at first, and checks the file again', async () => {
      as('ADMIN')
      const withStatus: TestCaseImportResponse = {
        ...dryRun(), apply_status: true, summary: { rows: 2, create: 2, duplicate: 0, invalid: 0, created: 0 },
        rows: [row(2, 'create', { new_status: 'needs_update' }), row(3, 'create')],
      }
      importCases.mockResolvedValueOnce(dryRun()).mockResolvedValueOnce(withStatus).mockResolvedValueOnce({
        ...withStatus, dry_run: false, summary: { ...withStatus.summary, created: 2 },
        rows: withStatus.rows.map((one) => ({ ...one, outcome: 'created', case_id: `case-${one.row}` })),
      })
      render(<Harness />)
      expect(option()).not.toBeChecked()
      expect(screen.getByText(IMPORT_LIMITS_TEXT)).toBeInTheDocument()
      chooseFile()
      await screen.findByText('20 rows: 17 to create · 0 duplicates · 3 invalid')
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE, true, 'create', false)
      fireEvent.click(option() as HTMLElement)
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE, true, 'create', true)
      expect(await screen.findByText('Status: Needs update')).toBeInTheDocument()
      expect(screen.getByText(IMPORT_LIMITS_TEXT_STATUS)).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Import 2 cases' }))
      expect(await screen.findByText('2 cases imported.')).toBeInTheDocument()
      expect(importCases).toHaveBeenLastCalledWith('p-1', FILE, false, 'create', true)
      expect(document.querySelectorAll('[data-import-status]')).toHaveLength(1)
    })
  })
})
