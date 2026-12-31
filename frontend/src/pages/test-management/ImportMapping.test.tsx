/**
 * TM-1 I4 in the Import section: a file with its own column names and words is
 * mapped in the page and checked again; the import uses the mapping that was
 * checked; a mapping is saved for the project, chosen for the next file,
 * updated and deleted by the person who saved it.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import type { SavedView } from '@/services/savedViewsService'
import { useAuthStore } from '@/store/authStore'
import type { CaseImport, ImportMappingReport, TestCaseImportResponse } from '@/types/test-library'

const direct = vi.fn()
const jobs = { start: vi.fn(), list: vi.fn(), get: vi.fn(), rows: vi.fn(), cancel: vi.fn() }
const views = { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() }

vi.mock('@/services/testLibraryService', () => ({ testLibraryService: { importCases: (...args: unknown[]) => direct(...args) } }))
vi.mock('@/services/caseImportService', () => ({
  caseImportService: Object.fromEntries(['start', 'list', 'get', 'rows', 'cancel'].map((name) => [
    name, (...args: unknown[]) => (jobs as Record<string, (...a: unknown[]) => unknown>)[name](...args),
  ])),
}))
vi.mock('@/services/savedViewsService', () => ({
  listSavedViews: (...args: unknown[]) => views.list(...args),
  createSavedView: (...args: unknown[]) => views.create(...args),
  updateSavedView: (...args: unknown[]) => views.update(...args),
  deleteSavedView: (...args: unknown[]) => views.remove(...args),
}))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('./caseImportModel', async (original) => ({ ...(await original<typeof import('./caseImportModel')>()), IMPORT_POLL_MS: 5 }))

import ImportCasesSection from './ImportCasesSection'
import { CHANGED_TEXT, FILE_AGAIN_TEXT, TITLE_MISSING_TEXT } from './importMappingModel'

const NO_TITLE = 'The first row must name the columns, and one of them must be Title.'
const TARGETS = ['Title', 'Type', 'Priority', 'Tags']
const column = (name: string, state: string, reads_as: string | null = null) => ({ name, state, reads_as })
const UNMAPPED: ImportMappingReport = { columns: [column('Case name', 'unknown'), column('Importance', 'unknown'), column('Tags', 'read', 'Tags')], targets: TARGETS, values: [] }
const HALF: ImportMappingReport = {
  columns: [column('Case name', 'mapped', 'Title'), column('Importance', 'mapped', 'Priority'), column('Tags', 'read', 'Tags')], targets: TARGETS,
  values: [
    { column: 'Priority', value: 'Must have', rows: 2, mapped: false, reads_as: null },
    { column: 'Priority', value: 'P1', rows: 1, mapped: false, reads_as: 'high' },
  ],
}
const WHOLE: ImportMappingReport = { ...HALF, values: [{ ...HALF.values[0], mapped: true, reads_as: 'critical' }, HALF.values[1]] }
const COLUMNS = { 'Case name': 'Title', Importance: 'Priority' }
const FULL = { columns: COLUMNS, values: { Priority: { 'Must have': 'critical' } } }

function answer(mapping_report: ImportMappingReport, create: number, over: Partial<TestCaseImportResponse> = {}): TestCaseImportResponse {
  return {
    project_id: 'p-1', dry_run: true, file_name: 'tool.csv', format: 'csv', headers: { recognised: [], ignored: [], unknown: [] },
    summary: { rows: 3, create, duplicate: 0, invalid: 3 - create, created: 0 }, rows: [], mapping_report, ...over,
  }
}
const refusal = (status: number, detail: unknown) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data: { detail } } })
const noTitle = () => refusal(422, { code: 'import_no_title_column', message: NO_TITLE, mapping_report: UNMAPPED })

function saved(id: string, name: string, over: Partial<SavedView> = {}): SavedView {
  return {
    id, user_id: 'u-1', project_id: 'p-1', name, description: null, page: 'test_management', filters: { kind: 'case_import_mapping', ...FULL },
    is_shared: true, is_default: false, created_at: '2026-12-30T10:00:00Z', updated_at: null, ...over,
  }
}

function Harness() {
  const slot = useInlineSlot<'create' | 'ai' | 'import' | 'folders'>()
  return <ImportCasesSection projectId="p-1" slot={slot} onClose={vi.fn()} onImported={vi.fn()} onOpenCase={vi.fn()} />
}
const open = () => render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><Harness /></SWRConfig>)
const FILE = new File(['Case name,Importance,Tags\n'], 'tool.csv', { type: 'text/csv' })
const choose = (file: File = FILE) =>
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } })
const step = () => screen.findByRole('region', { name: 'Map columns and values' })
const pick = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const again = () => fireEvent.click(screen.getByRole('button', { name: 'Check the file again' }))
const lastDirect = () => direct.mock.lastCall

beforeEach(() => {
  vi.resetAllMocks()
  jobs.list.mockResolvedValue({ items: [], total: 0, check: null })
  jobs.rows.mockResolvedValue({ rows: [], next_after: null })
  jobs.cancel.mockResolvedValue({})
  views.list.mockResolvedValue([])
  useAuthStore.setState({ user: { id: 'u-1', role: 'TESTER' } as never })
})

describe('a feature file', () => {
  it('has no columns, so no saved mapping is offered for it', async () => {
    views.list.mockResolvedValue([saved('v-1', 'Old tool')])
    open()
    expect(await screen.findByLabelText('Saved mapping')).toBeInTheDocument()
    direct.mockResolvedValueOnce({ ...answer(HALF, 1), format: 'gherkin', mapping_report: null })
    choose(new File(['Feature: F'], 'login.feature'))
    expect(await screen.findByText('3 scenarios: 1 to create · 0 duplicates · 2 invalid')).toBeInTheDocument()
    expect(screen.queryByLabelText('Saved mapping')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Map columns and values' })).toBeNull()

    direct.mockResolvedValueOnce(answer(HALF, 1))
    choose()
    expect(await screen.findByLabelText('Saved mapping')).toBeInTheDocument()
  })
})

describe('a file with its own column names', () => {
  it('is mapped in the page, checked again, and imported with the mapping that was checked', async () => {
    direct.mockRejectedValueOnce(noTitle())
    open()
    choose()
    expect(within(await step()).getByText(TITLE_MISSING_TEXT)).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(NO_TITLE)
    expect(direct).toHaveBeenLastCalledWith('p-1', FILE, true, 'create', false)
    // The column that is read by its own name is not in the way.
    expect(screen.queryByLabelText('Import the column Tags as')).toBeNull()
    expect(screen.getByRole('button', { name: 'Check the file again' })).toBeDisabled()

    pick('Import the column Case name as', 'Title')
    pick('Import the column Importance as', 'Priority')
    expect(screen.getByText(CHANGED_TEXT)).toBeInTheDocument()
    direct.mockResolvedValueOnce(answer(HALF, 1))
    again()
    expect(await screen.findByText('3 rows: 1 to create · 0 duplicates · 2 invalid')).toBeInTheDocument()
    expect(lastDirect()).toEqual(['p-1', FILE, true, 'create', false, { columns: COLUMNS, values: {} }])
    expect(screen.getByText('Mapped columns: Case name as Title, Importance as Priority')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()

    // A word nobody knows keeps the step open; what the import would do is not known until the next check.
    expect(screen.getByRole('button', { name: 'Import 1 case' })).toBeEnabled()
    pick('Import the priority Must have as', 'critical')
    expect(screen.getByRole('button', { name: 'Import 1 case' })).toBeDisabled()
    direct.mockResolvedValueOnce(answer(WHOLE, 3))
    again()
    expect(await screen.findByText('Mapped values: Must have as Critical')).toBeInTheDocument()
    direct.mockResolvedValueOnce(answer(WHOLE, 3, { dry_run: false, summary: { rows: 3, create: 3, duplicate: 0, invalid: 0, created: 3 } }))
    fireEvent.click(screen.getByRole('button', { name: 'Import 3 cases' }))
    expect(await screen.findByText('3 cases imported as Draft.')).toBeInTheDocument()
    expect(lastDirect()).toEqual(['p-1', FILE, false, 'create', false, FULL])
    expect(screen.queryByRole('region', { name: 'Map columns and values' })).toBeNull()
  })

  it('opens on request for a file that needs nothing, and hides again', async () => {
    direct.mockResolvedValueOnce(answer({ ...UNMAPPED, columns: [column('Title', 'read', 'Title'), column('Reviewer', 'unknown')] }, 3))
    open()
    choose()
    fireEvent.click(await screen.findByRole('button', { name: 'Map columns and values' }))
    expect(screen.getByLabelText('Import the column Reviewer as')).toHaveValue('')
    fireEvent.click(screen.getByRole('button', { name: 'Show all columns and values' }))
    expect(screen.getByLabelText('Import the column Title as')).toHaveDisplayValue('Title')
    fireEvent.click(screen.getByRole('button', { name: 'Hide' }))
    expect(screen.queryByRole('region', { name: 'Map columns and values' })).toBeNull()
  })

  it('keeps the mapping when the mode changes, and drops it for another file', async () => {
    direct.mockRejectedValueOnce(noTitle())
    open()
    choose()
    await step()
    pick('Import the column Case name as', 'Title')
    direct.mockResolvedValue(answer(HALF, 3))
    fireEvent.click(screen.getByLabelText(/^Update existing cases/))
    await waitFor(() => expect(lastDirect()).toEqual(['p-1', FILE, true, 'upsert', false, { columns: { 'Case name': 'Title' }, values: {} }]))
    await screen.findByText(/^3 rows:/)
    const other = new File(['Title\n'], 'other.csv', { type: 'text/csv' })
    choose(other)
    await waitFor(() => expect(lastDirect()).toEqual(['p-1', other, true, 'upsert', false]))
  })
})

describe('a large file', () => {
  const job = (over: Partial<CaseImport>): CaseImport => ({
    id: 'imp-1', project_id: 'p-1', kind: 'check', background: true, status: 'queued', file_name: 'tool.csv', format: 'csv', mode: 'create',
    apply_status: false, requested_by_id: 'u-1', requested_by: null, requested_at: '2026-12-30T10:00:00Z', finished_at: null, total_rows: null,
    done_rows: 0, cancelling: false, headers: { recognised: [], ignored: [], unknown: [] }, new_folders: [], new_folders_count: 0,
    error_code: null, error: null, undo: null, can_undo: false,
    summary: { rows: 0, create: 0, duplicate: 0, invalid: 0, created: 0, update: 0, unchanged: 0, conflict: 0, updated: 0, skipped: 0 }, ...over,
  })
  const failed = job({ status: 'failed', error_code: 'import_no_title_column', error: NO_TITLE, mapping_report: UNMAPPED })

  it('is mapped the same way, and its check is started again with the mapping', async () => {
    direct.mockRejectedValue(refusal(422, { code: 'import_too_large', message: 'The file has more than 2,000 rows.' }))
    jobs.start.mockResolvedValueOnce(job({}))
    jobs.get.mockResolvedValueOnce(failed)
    open()
    choose()
    await step()
    expect(jobs.start).toHaveBeenLastCalledWith('p-1', FILE, 'create', false)
    pick('Import the column Case name as', 'Title')
    jobs.start.mockResolvedValueOnce(job({ status: 'checked', mapping_report: WHOLE, summary: { ...job({}).summary, rows: 9000, create: 9000 } }))
    again()
    expect(await screen.findByText('Mapped columns: Case name as Title, Importance as Priority')).toBeInTheDocument()
    expect(jobs.start).toHaveBeenLastCalledWith('p-1', FILE, 'create', false, { columns: { 'Case name': 'Title' }, values: {} })
    pick('Import the column Importance as', 'Priority')
    expect(screen.getByRole('button', { name: 'Import 9,000 cases' })).toBeDisabled()
  })

  it('asks for the file again when its check ends without the file at hand', async () => {
    jobs.list.mockResolvedValue({ items: [], total: 0, check: job({ status: 'running' }) })
    jobs.get.mockResolvedValue(failed)
    open()
    expect(await screen.findByText(FILE_AGAIN_TEXT)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Map columns and values' })).toBeNull()
  })
})

describe('saved mappings', () => {
  it('saves the mapping for the project under a name', async () => {
    direct.mockRejectedValueOnce(noTitle())
    open()
    choose()
    await step()
    // Nothing to save yet: no empty box under the tables either.
    expect(document.querySelector('[data-import-mapping-save]')).toBeNull()
    pick('Import the column Case name as', 'Title')
    fireEvent.click(screen.getByRole('button', { name: 'Save this mapping' }))
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: ' x ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(screen.getByText('A name is 2 to 255 characters.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Old tool' } })
    views.create.mockRejectedValueOnce(refusal(422, [{ msg: 'The mapping cannot be saved.' }]))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('The mapping cannot be saved.')).toBeInTheDocument()

    const made = saved('v-1', 'Old tool', { filters: { kind: 'case_import_mapping', columns: { 'Case name': 'Title' }, values: {} } })
    views.create.mockResolvedValueOnce(made)
    views.list.mockResolvedValue([made])
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByLabelText('Saved mapping')).toHaveValue('v-1'))
    expect(views.create).toHaveBeenLastCalledWith({
      project_id: 'p-1', name: 'Old tool', page: 'test_management', is_shared: true,
      filters: { kind: 'case_import_mapping', columns: { 'Case name': 'Title' }, values: {} },
    }, { suppressToast: true })
    expect(screen.queryByRole('button', { name: /^Update “/ })).toBeNull()
  })

  it('checks a file with a chosen one, now and for the next file', async () => {
    views.list.mockResolvedValue([saved('v-2', 'Zephyr sheet', { user_id: 'u-2' }), saved('v-1', 'Old tool'), saved('v-3', 'A view', { filters: { kind: 'test_case_view' } })])
    direct.mockResolvedValue(answer(WHOLE, 3))
    open()
    const select = await screen.findByLabelText('Saved mapping')
    expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual(['None', 'Old tool', 'Zephyr sheet'])
    fireEvent.change(select, { target: { value: 'v-2' } })
    expect(direct).not.toHaveBeenCalled()
    choose()
    await waitFor(() => expect(lastDirect()).toEqual(['p-1', FILE, true, 'create', false, FULL]))
    // It answers every question of this file, so the step is not in the way.
    fireEvent.click(await screen.findByRole('button', { name: 'Map columns and values' }))
    // Somebody else saved it: it can be used and saved under another name, not changed.
    pick('Import the priority Must have as', 'high')
    expect(screen.getByRole('button', { name: 'Save this mapping' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /“Zephyr sheet”/ })).toBeNull()
    const other = new File(['x\n'], 'next.csv', { type: 'text/csv' })
    choose(other)
    await waitFor(() => expect(lastDirect()).toEqual(['p-1', other, true, 'create', false, FULL]))
    await screen.findByText(/^3 rows:/)
    fireEvent.change(select, { target: { value: '' } })
    await waitFor(() => expect(lastDirect()).toEqual(['p-1', other, true, 'create', false]))
  })

  it('is updated and deleted by the person who saved it', async () => {
    views.list.mockResolvedValue([saved('v-1', 'Old tool')])
    direct.mockResolvedValue(answer(WHOLE, 3))
    open()
    fireEvent.change(await screen.findByLabelText('Saved mapping'), { target: { value: 'v-1' } })
    choose()
    fireEvent.click(await screen.findByRole('button', { name: 'Map columns and values' }))
    pick('Import the priority Must have as', 'high')
    const filters = { kind: 'case_import_mapping', columns: COLUMNS, values: { Priority: { 'Must have': 'high' } } }
    views.update.mockResolvedValueOnce(saved('v-1', 'Old tool', { filters }))
    fireEvent.click(screen.getByRole('button', { name: 'Update “Old tool”' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Update “Old tool”' })).toBeNull())
    expect(views.update).toHaveBeenCalledWith('v-1', { filters }, { suppressToast: true })

    fireEvent.click(screen.getByRole('button', { name: 'Delete “Old tool”' }))
    expect(views.remove).not.toHaveBeenCalled()
    views.remove.mockResolvedValueOnce(undefined)
    views.list.mockResolvedValue([])
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.queryByLabelText('Saved mapping')).toBeNull())
    expect(views.remove).toHaveBeenCalledWith('v-1')
    // The mapping itself stays in the form.
    expect(screen.getByLabelText('Import the column Case name as')).toHaveValue('Title')
  })
})
