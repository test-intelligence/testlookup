/**
 * TM-1 I3, I7 in the Import section: a large file goes to the background on
 * its own, says how far it is, survives a closed form, stops on request, keeps
 * the server's sentences, and the earlier imports can be undone by a lead.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useAuthStore } from '@/store/authStore'
import type { CaseImport, CaseImportUndo, ImportRowResult } from '@/types/test-library'

const direct = vi.fn()
const jobs = {
  start: vi.fn(), list: vi.fn(), get: vi.fn(), rows: vi.fn(), report: vi.fn(), apply: vi.fn(), cancel: vi.fn(), undo: vi.fn(),
}
const toastSuccess = vi.fn()
const downloadBlob = vi.fn()

vi.mock('@/services/testLibraryService', () => ({ testLibraryService: { importCases: (...args: unknown[]) => direct(...args) } }))
vi.mock('@/services/caseImportService', () => ({
  caseImportService: Object.fromEntries(
    ['start', 'list', 'get', 'rows', 'report', 'apply', 'cancel', 'undo'].map((name) => [
      name, (...args: unknown[]) => (jobs as Record<string, (...a: unknown[]) => unknown>)[name](...args),
    ]),
  ),
}))
// No saved mapping: ImportMapping.test.tsx has those.
vi.mock('@/services/savedViewsService', () => ({ listSavedViews: vi.fn(async () => []) }))
vi.mock('@/utils/download', () => ({ downloadBlob: (...args: unknown[]) => downloadBlob(...args) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: (...a: unknown[]) => toastSuccess(...a), error: vi.fn() }) }))
vi.mock('./caseImportModel', async (original) => ({ ...(await original<typeof import('./caseImportModel')>()), IMPORT_POLL_MS: 5 }))

import ImportCasesSection from './ImportCasesSection'
import { DIRECT_MAX_BYTES, LEAVE_CHECK_TEXT, LEAVE_IMPORT_TEXT, UNDO_ADMIN_TEXT } from './caseImportModel'
import { FEATURE_TEXT, TESTRAIL_TEXT_UPSERT, toolText } from './importCasesModel'

const onClose = vi.fn()
const onImported = vi.fn()
const onOpenCase = vi.fn()

function Harness() {
  const slot = useInlineSlot<'create' | 'ai' | 'import' | 'folders'>()
  return <ImportCasesSection projectId="p-1" slot={slot} onClose={onClose} onImported={onImported} onOpenCase={onOpenCase} />
}

const ZERO = { rows: 0, create: 0, duplicate: 0, invalid: 0, created: 0, update: 0, unchanged: 0, conflict: 0, updated: 0, skipped: 0 }

function job(over: Partial<CaseImport> = {}): CaseImport {
  return {
    id: 'imp-1', project_id: 'p-1', kind: 'check', background: true, status: 'queued', file_name: 'big.csv', format: 'csv',
    mode: 'create', apply_status: false, requested_by_id: 'u-1', requested_by: 'Tess Oduya',
    requested_at: '2026-09-18T11:50:00Z', finished_at: null, total_rows: null, done_rows: 0, cancelling: false,
    headers: { recognised: ['Title'], ignored: [], unknown: ['Reviewer'] }, new_folders: [], new_folders_count: 0,
    error_code: null, error: null, summary: { ...ZERO }, undo: null, can_undo: false, ...over,
  }
}
const checked = (over: Partial<CaseImport> = {}) =>
  job({ status: 'checked', total_rows: 12000, done_rows: 12000, summary: { ...ZERO, rows: 12000, create: 11990, invalid: 10 }, ...over })
const imported = (over: Partial<CaseImport> = {}) =>
  job({
    kind: 'import', status: 'succeeded', total_rows: 12000, done_rows: 12000, finished_at: '2026-09-18T11:55:00Z',
    summary: { ...ZERO, rows: 12000, invalid: 10, created: 11990 }, can_undo: true, ...over,
  })
const undo = (over: Partial<CaseImportUndo> = {}): CaseImportUndo => ({
  id: 'undo-1', status: 'queued', requested_by: 'Lena Marsh', requested_at: '2026-09-18T12:05:00Z', finished_at: null,
  total_rows: 11990, done_rows: 0, cancelling: false, deprecated: 0, restored: 0, skipped: 0, error: null, ...over,
})
const row = (n: number, outcome: string, over: Partial<ImportRowResult> = {}): ImportRowResult =>
  ({ row: n, outcome, title: `Case ${n}`, reasons: [], warnings: [], ...over })

/** What the server answers to every read, until the test moves it on. */
const now = (answer: CaseImport) => jobs.get.mockImplementation(async () => answer)

const refusal = (status: number, detail: unknown) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data: { detail } } })
const FILE = new File(['Title\nLogin works\n'], 'big.csv', { type: 'text/csv' })
function choose(file: File = FILE) {
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } })
}
const summary = () => document.querySelector('[data-import-summary]')?.textContent
const as = (role: string, id = 'u-1') => useAuthStore.setState({ user: { id, role } as never })

beforeEach(() => {
  vi.resetAllMocks()
  jobs.list.mockResolvedValue({ items: [], total: 0, check: null })
  jobs.rows.mockResolvedValue({ rows: [row(2, 'create'), row(3, 'invalid', { reasons: ['Automated must be Yes or No.'] })], next_after: null })
  as('TESTER')
})
afterEach(() => useAuthStore.setState({ user: null }))

describe('a large file', () => {
  it('counts scenarios and shows their lines for a feature file', async () => {
    const headers = { recognised: ['Scenario'], ignored: ['Comments'], unknown: [] }
    jobs.list.mockResolvedValue({ items: [], total: 0, check: checked({ format: 'gherkin', headers, mapping_report: null }) })
    render(<Harness />)
    await waitFor(() => expect(summary()).toBe('12,000 scenarios: 11,990 to create · 0 duplicates · 10 invalid'))
    expect(await screen.findByRole('columnheader', { name: 'Line' })).toBeInTheDocument()
    expect(screen.getByText(FEATURE_TEXT)).toBeInTheDocument()
    expect(screen.getByText('Not imported: Comments')).toBeInTheDocument()

    jobs.apply.mockResolvedValueOnce(job({ kind: 'import', format: 'gherkin', total_rows: 12000 }))
    now(imported({ format: 'gherkin', headers, mapping_report: null }))
    fireEvent.click(screen.getByRole('button', { name: 'Import 11,990 cases' }))
    await waitFor(() => expect(summary()).toBe('11,990 cases imported as Draft. 10 scenarios were not imported.'))
  })

  it('counts rows and names the file of each for a zip of feature files', async () => {
    const headers = { recognised: ['Scenario'], ignored: ['2 other files'], unknown: [] }
    jobs.rows.mockResolvedValue({ rows: [
      row(1, 'invalid', { title: null, source_file: 'broken.feature', source_line: null, reasons: ['The feature file could not be read.'] }),
      row(2, 'duplicate', { source_file: 'shop/pay.feature', source_line: 8, duplicate_of: { row: 1 } }),
    ], next_after: null })
    jobs.list.mockResolvedValue({ items: [], total: 0, check: checked({ format: 'gherkin', file_name: 'features.zip', headers, mapping_report: null }) })
    render(<Harness />)
    await waitFor(() => expect(summary()).toBe('12,000 rows: 11,990 to create · 0 duplicates · 10 invalid'))
    expect(await screen.findByRole('columnheader', { name: 'Row' })).toBeInTheDocument()
    // The rows come from their own request, after the table's header.
    await waitFor(() => expect([...document.querySelectorAll('[data-import-source]')].map((one) => one.textContent)).toEqual(['broken.feature', 'shop/pay.feature, line 8']))
    expect(screen.getByText('Duplicate of row 1')).toBeInTheDocument()
    expect(screen.getByText('Not imported: 2 other files')).toBeInTheDocument()

    // What was imported is counted in rows too: one of the ten is a file, not a scenario.
    jobs.apply.mockResolvedValueOnce(job({ kind: 'import', format: 'gherkin', file_name: 'features.zip', total_rows: 12000 }))
    now(imported({ format: 'gherkin', file_name: 'features.zip', headers, mapping_report: null }))
    fireEvent.click(screen.getByRole('button', { name: 'Import 11,990 cases' }))
    await waitFor(() => expect(summary()).toBe('11,990 cases imported as Draft. 10 rows were not imported.'))
    expect(await screen.findByRole('columnheader', { name: 'Row' })).toBeInTheDocument()
  })

  it('goes to the background when the server says it is too large, and imports in the same two steps', async () => {
    direct.mockRejectedValueOnce(refusal(422, { code: 'import_too_large', message: 'The file has more than 2,000 rows.' }))
    jobs.start.mockResolvedValueOnce(job())
    now(job({ status: 'running', done_rows: 6000 }))
    render(<Harness />)
    choose()
    expect(await screen.findByText(LEAVE_CHECK_TEXT)).toBeInTheDocument()
    expect(jobs.start).toHaveBeenCalledWith('p-1', FILE, 'create', false)
    expect(await screen.findByText('Checking the file: 6,000 rows checked')).toBeInTheDocument()
    // The refusal is a switch, not an error.
    expect(screen.queryByRole('alert')).toBeNull()

    now(checked())
    expect(await screen.findByText('12,000 rows: 11,990 to create · 0 duplicates · 10 invalid')).toBeInTheDocument()
    expect(await screen.findByText('Automated must be Yes or No.')).toBeInTheDocument()
    expect(screen.getByText('Unknown columns: Reviewer')).toBeInTheDocument()
    expect(jobs.rows).toHaveBeenLastCalledWith('imp-1', 100, 0, undefined)
    // The chips count the whole file, not the page of rows that is shown.
    expect(within(screen.getByRole('group', { name: 'Show rows' })).getAllByRole('button').map((chip) => chip.textContent))
      .toEqual(['All 12,000', 'Create 11,990', 'Duplicate 0', 'Invalid 10'])
    expect(onImported).not.toHaveBeenCalled()

    jobs.apply.mockResolvedValueOnce(job({ kind: 'import', total_rows: 12000 }))
    now(job({ kind: 'import', status: 'running', total_rows: 12000, done_rows: 3000 }))
    jobs.rows.mockResolvedValue({ rows: [row(2, 'created', { case_id: 'case-2' })], next_after: null })
    fireEvent.click(screen.getByRole('button', { name: 'Import 11,990 cases' }))
    expect(await screen.findByText('Importing: 3,000 of 12,000 rows')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25')
    expect(screen.getByText(LEAVE_IMPORT_TEXT)).toBeInTheDocument()
    now(imported())
    await waitFor(() => expect(summary()).toBe('11,990 cases imported as Draft. 10 rows were not imported.'))
    expect(jobs.apply).toHaveBeenCalledWith('imp-1')
    expect(toastSuccess).toHaveBeenCalledWith('11,990 test cases imported')
    expect(onImported).toHaveBeenCalledTimes(1)
    expect(onImported).toHaveBeenCalledWith(11990)
    fireEvent.click(await screen.findByRole('button', { name: 'Case 2' }))
    expect(onOpenCase).toHaveBeenCalledWith('case-2')
    // It is in the list at once, without a reload.
    expect(document.querySelectorAll('[data-import-item="imp-1"]')).toHaveLength(1)
  })

  it('does not try the direct import with a file above its size', async () => {
    const big = new File(['x'], 'huge.csv', { type: 'text/csv' })
    Object.defineProperty(big, 'size', { value: DIRECT_MAX_BYTES + 1 })
    jobs.start.mockResolvedValueOnce(job({ file_name: 'huge.csv' }))
    jobs.get.mockResolvedValue(job({ file_name: 'huge.csv' }))
    render(<Harness />)
    choose(big)
    expect(await screen.findByText('huge.csv')).toBeInTheDocument()
    expect(direct).not.toHaveBeenCalled()
  })

  it.each([
    [413, { code: 'file_too_large', message: 'The file is larger than 50 MB. Split it and import each part.' }],
    [409, { code: 'import_running', message: 'An import of this project is in progress. Wait for it to finish, or cancel it.' }],
    [503, { code: 'file_store', message: 'The file could not be stored. Try again in a moment.' }],
  ])('shows the sentence of a %i when the file is sent', async (status, detail) => {
    direct.mockRejectedValueOnce(refusal(422, { code: 'import_too_large', message: 'Too large.' }))
    jobs.start.mockRejectedValueOnce(refusal(status, detail))
    render(<Harness />)
    choose()
    expect(await screen.findByRole('alert')).toHaveTextContent(detail.message)
    expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
  })

  it('shows the reason of a check that failed, and nothing to import', async () => {
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: job() })
    jobs.get.mockResolvedValueOnce(job({ status: 'failed', error_code: 'too_many_rows', error: 'The file has more than 50,000 rows. Split it and import each part.' }))
    render(<Harness />)
    expect(await screen.findByRole('alert')).toHaveTextContent('The file has more than 50,000 rows. Split it and import each part.')
    expect(jobs.rows).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /^Import \d/ })).toBeNull()
  })

  it('comes back with a check that was left behind, with the choices it was made with', async () => {
    jobs.list.mockResolvedValueOnce({
      items: [], total: 0,
      check: checked({ mode: 'upsert', summary: { ...ZERO, rows: 12000, create: 1, update: 11999 } }),
    })
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Update 11,999 and add 1 case' })).toBeEnabled()
    const upsert = screen.getByRole('radio', { name: /^Update existing cases/ })
    expect(upsert).toBeChecked()
    // It was checked as an update: another choice needs the file again.
    expect(upsert).toBeDisabled()
    jobs.cancel.mockResolvedValueOnce(checked({ status: 'cancelled' }))
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
    expect(jobs.cancel).toHaveBeenCalledWith('imp-1')
    expect(summary()).toBeUndefined()
    expect(screen.getByRole('radio', { name: /^Add new cases/ })).toBeEnabled()
  })

  it('comes back with the check of a TestRail export as one, without the ID and Version help (TM-1 I5)', async () => {
    const report = {
      columns: [
        { name: 'TestRail ID', state: 'read', reads_as: 'External Ref' }, { name: 'Title', state: 'read', reads_as: 'Title' },
        { name: 'Section', state: 'read', reads_as: 'Folder path' }, { name: 'Estimate', state: 'unknown', reads_as: null },
      ],
      targets: ['Title', 'External Ref', 'Folder path'], values: [], tool: 'TestRail',
    } as CaseImport['mapping_report']
    const left = (over: Partial<CaseImport>) => checked({
      mode: 'upsert', summary: { ...ZERO, rows: 12000, create: 1, update: 11999 },
      headers: { recognised: ['TestRail ID', 'Title', 'Section'], ignored: ['Section descriptions'], unknown: ['Estimate'] }, ...over,
    })
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: left({ file_name: 'Master.XML', format: 'xml', mapping_report: report }) })
    const { unmount } = render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Update 11,999 and add 1 case' })).toBeEnabled()
    expect(screen.getByRole('radio', { name: /^Update existing cases/ })).toBeChecked()
    expect(screen.getByText(TESTRAIL_TEXT_UPSERT)).toBeInTheDocument()
    expect(screen.getByText('Read: TestRail ID as External Ref, Section as Folder path')).toBeInTheDocument()
    expect(screen.getByText('Not imported: Section descriptions')).toBeInTheDocument()
    expect(screen.getByText('Columns not imported: Estimate')).toBeInTheDocument()
    // A case is found by its TestRail ID: nothing about ID and Version columns.
    expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
    unmount()

    // The same check of a spreadsheet keeps the help.
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: left({ file_name: 'big.csv', format: 'csv' }) })
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Update 11,999 and add 1 case' })).toBeEnabled()
    expect(document.querySelector('[data-import-upsert-help]')).toHaveTextContent('Keep the ID and Version columns as exported')
    expect(screen.queryByText(TESTRAIL_TEXT_UPSERT)).toBeNull()
  })

  it('comes back with the check of a qTest workbook as one: the tool the check named says so, not the file (TM-1 I5)', async () => {
    const report = (tool: string | null) => ({
      columns: [
        { name: 'Name', state: 'read', reads_as: 'Title' }, { name: 'Id', state: 'read', reads_as: 'External Ref' },
        { name: 'Test Steps', state: 'read', reads_as: 'Steps JSON' }, { name: 'Assigned To', state: 'unknown', reads_as: null },
      ],
      targets: ['Title', 'External Ref', 'Steps JSON'], values: [], tool,
    }) as CaseImport['mapping_report']
    const left = (tool: string | null) => checked({
      mode: 'upsert', summary: { ...ZERO, rows: 12000, create: 1, update: 11999 }, file_name: 'Test Cases.xlsx', format: 'xlsx',
      headers: { recognised: ['Name', 'Id', 'Test Steps'], ignored: ['Test Step Attachment'], unknown: ['Assigned To'] }, mapping_report: report(tool),
    })
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: left('qTest') })
    const { unmount } = render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Update 11,999 and add 1 case' })).toBeEnabled()
    expect(screen.getByText(toolText('qTest', true))).toBeInTheDocument()
    expect(screen.getByText('Read: Name as Title, Id as External Ref, Test Steps as Steps JSON')).toBeInTheDocument()
    expect(screen.getByText('Not imported: Test Step Attachment')).toBeInTheDocument()
    expect(screen.getByText('Columns not imported: Assigned To')).toBeInTheDocument()
    // A case is found by its qTest ID: nothing about ID and Version columns.
    expect(document.querySelector('[data-import-upsert-help]')).toBeNull()
    unmount()

    // The same workbook without a tool's name is a spreadsheet.
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: left(null) })
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Update 11,999 and add 1 case' })).toBeEnabled()
    expect(document.querySelector('[data-import-upsert-help]')).toHaveTextContent('Keep the ID and Version columns as exported')
    expect(screen.getByText('Ignored columns: Test Step Attachment')).toBeInTheDocument()
    expect(screen.getByText('Unknown columns: Assigned To')).toBeInTheDocument()
    expect(screen.queryByText(toolText('qTest', true))).toBeNull()
  })

  it('reads the rows page by page, and one outcome at a time', async () => {
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: checked() })
    jobs.rows
      .mockResolvedValueOnce({ rows: [row(2, 'create')], next_after: 2 })
      .mockResolvedValueOnce({ rows: [row(3, 'create')], next_after: null })
      .mockResolvedValueOnce({ rows: [row(9, 'invalid')], next_after: null })
    render(<Harness />)
    fireEvent.click(await screen.findByRole('button', { name: 'Show more rows' }))
    await waitFor(() => expect(document.querySelectorAll('[data-import-row]')).toHaveLength(2))
    expect(jobs.rows).toHaveBeenLastCalledWith('imp-1', 100, 2, undefined)
    expect(screen.queryByRole('button', { name: 'Show more rows' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Invalid 10' }))
    await waitFor(() => expect(document.querySelector('[data-import-row="9"]')).not.toBeNull())
    expect(jobs.rows).toHaveBeenLastCalledWith('imp-1', 100, 0, 'invalid')
    expect(document.querySelectorAll('[data-import-row]')).toHaveLength(1)
  })

  it('stops on request and says what was kept', async () => {
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: checked() })
    const running = job({ kind: 'import', status: 'running', total_rows: 12000, done_rows: 3000 })
    jobs.apply.mockResolvedValueOnce(running)
    jobs.get.mockResolvedValue(running)
    jobs.cancel.mockResolvedValueOnce({ ...running, cancelling: true })
    render(<Harness />)
    fireEvent.click(await screen.findByRole('button', { name: 'Import 11,990 cases' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel the import' }))
    await waitFor(() => expect(jobs.cancel).toHaveBeenCalledWith('imp-1'))
    const kept = 'The 4,000 test cases already imported stay as they are.'
    jobs.get.mockResolvedValue(imported({
      status: 'cancelled', done_rows: 4000, error: kept, summary: { ...ZERO, rows: 12000, created: 4000, skipped: 8000 },
    }))
    await waitFor(() => expect(summary()).toBe('4,000 cases imported as Draft. 8,000 rows were not imported.'))
    expect(document.querySelector('[data-import-job="cancelled"]')).toHaveTextContent(`The import was cancelled. ${kept}`)
    expect(document.querySelector('[data-import-stopped]')).toHaveTextContent(`The import was cancelled. ${kept}`)
    expect(screen.getByRole('button', { name: 'Not imported 8,000' })).toBeInTheDocument()
    expect(onImported).toHaveBeenCalledWith(4000)
    expect(toastSuccess).not.toHaveBeenCalled()
  })

  it('keeps asking when one read fails, and lets go of a check that is gone', async () => {
    jobs.list.mockResolvedValueOnce({ items: [], total: 0, check: job() })
    jobs.get.mockRejectedValueOnce(new Error('network'))
    now(job({ status: 'running', done_rows: 400 }))
    render(<Harness />)
    expect(await screen.findByText('Checking the file: 400 rows checked')).toBeInTheDocument()
    jobs.get.mockImplementation(async () => { throw refusal(404, { code: 'import_not_found', message: 'Import not found.' }) })
    await waitFor(() => expect(document.querySelector('[data-import-job]')).toBeNull())
  })
})

describe('earlier imports', () => {
  const item = () => document.querySelector('[data-import-item="imp-1"]') as HTMLElement
  const listed = (...items: CaseImport[]) => jobs.list.mockResolvedValue({ items, total: items.length, check: null })

  it('says nothing for a project that imported nothing', async () => {
    render(<Harness />)
    await waitFor(() => expect(jobs.list).toHaveBeenCalledWith('p-1', 10))
    expect(screen.queryByText('Earlier imports')).toBeNull()
  })

  it('names the file, the person, the counts, and downloads the report', async () => {
    listed(imported({ summary: { ...ZERO, rows: 30, created: 17, updated: 2, unchanged: 1, invalid: 3, conflict: 7 } }))
    jobs.report.mockResolvedValueOnce(new Blob(['Row,Outcome\n']))
    render(<Harness />)
    expect(await screen.findByText('17 added · 2 updated · 1 unchanged · 10 not imported')).toBeInTheDocument()
    expect(item()).toHaveTextContent('big.csv')
    expect(item()).toHaveTextContent('by Tess Oduya')
    fireEvent.click(within(item()).getByRole('button', { name: 'Report' }))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'import-report-big.csv'))
    expect(jobs.report).toHaveBeenCalledWith('imp-1')
  })

  it('gives Undo to a QA lead only', async () => {
    listed(imported())
    const { unmount } = render(<Harness />)
    await screen.findByText('Earlier imports')
    expect(within(item()).queryByRole('button', { name: 'Undo' })).toBeNull()
    unmount()
    as('QA_LEAD')
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeEnabled()
  })

  it('leaves the undo of an import that set statuses to an administrator', async () => {
    as('QA_LEAD')
    listed(imported({ apply_status: true }))
    const { unmount } = render(<Harness />)
    expect(await screen.findByText(UNDO_ADMIN_TEXT)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
    unmount()
    as('ADMIN')
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeEnabled()
    expect(screen.queryByText(UNDO_ADMIN_TEXT)).toBeNull()
  })

  it('asks first, then undoes with progress and says what it did', async () => {
    as('QA_LEAD')
    listed(imported({ summary: { ...ZERO, rows: 12000, created: 11990, updated: 10 } }))
    render(<Harness />)
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(jobs.undo).not.toHaveBeenCalled()
    expect(item()).toHaveTextContent(
      'The 11,990 test cases it added are deprecated. The 10 test cases it updated go back to the earlier version. A test case that was changed after the import stays as it is.',
    )
    jobs.undo.mockResolvedValueOnce(imported({ can_undo: false, undo: undo() }))
    now(imported({ can_undo: false, undo: undo({ status: 'running', done_rows: 2398 }) }))
    fireEvent.click(screen.getByRole('button', { name: 'Undo the import' }))
    expect(await screen.findByText('Undoing: 2,398 of 11,990 test cases')).toBeInTheDocument()
    expect(jobs.undo).toHaveBeenCalledWith('imp-1')
    now(imported({
      can_undo: false,
      undo: undo({ status: 'succeeded', done_rows: 11990, deprecated: 11980, restored: 9, skipped: 1, finished_at: '2026-09-18T12:10:00Z' }),
    }))
    await waitFor(() => expect(item()).toHaveTextContent(/Undone .* by Lena Marsh: 11,980 deprecated, 9 restored, 1 left as it is/))
    expect(within(item()).queryByRole('button', { name: 'Undo' })).toBeNull()
    expect(toastSuccess).toHaveBeenCalledWith('The import was undone: 11,980 test cases deprecated, 9 restored')
    expect(onImported).toHaveBeenCalledWith(11989)
  })

  it('shows the sentence of a refused undo at its import', async () => {
    as('QA_LEAD')
    listed(imported())
    const sentence = 'An import of this project is in progress. Wait for it to finish, or cancel it.'
    jobs.undo.mockRejectedValueOnce(refusal(409, { code: 'import_running', message: sentence }))
    render(<Harness />)
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    fireEvent.click(screen.getByRole('button', { name: 'Undo the import' }))
    expect(await within(item()).findByRole('alert')).toHaveTextContent(sentence)
    expect(within(item()).getByRole('button', { name: 'Undo' })).toBeEnabled()
  })

  it('shows an import in progress to everyone, and its Cancel to who started it or a lead', async () => {
    const running = imported({ status: 'running', done_rows: 6000, finished_at: null, can_undo: false })
    as('TESTER', 'somebody-else')
    listed(running)
    jobs.get.mockResolvedValue(running)
    const { unmount } = render(<Harness />)
    expect(await screen.findByText('Importing: 6,000 of 12,000 rows')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel the import' })).toBeNull()
    expect(within(item()).queryByRole('button', { name: 'Report' })).toBeNull()
    unmount()
    as('TESTER')
    render(<Harness />)
    expect(await screen.findByRole('button', { name: 'Cancel the import' })).toBeEnabled()
  })

  it('reads the next page of imports', async () => {
    jobs.list
      .mockResolvedValueOnce({ items: [imported()], total: 2, check: null })
      .mockResolvedValueOnce({ items: [imported({ id: 'imp-0', file_name: 'old.csv' })], total: 2, check: null })
    render(<Harness />)
    fireEvent.click(await screen.findByRole('button', { name: 'Show more imports' }))
    expect(await screen.findByText('old.csv')).toBeInTheDocument()
    expect(jobs.list).toHaveBeenLastCalledWith('p-1', 10, 1)
    expect(screen.queryByRole('button', { name: 'Show more imports' })).toBeNull()
  })
})
