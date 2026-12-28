/**
 * TM-2 E1: the Cases Export menu — four formats, each written under the
 * list's filters; a refusal toasted in the server's own sentence.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiGet = vi.fn()
const downloadBlob = vi.fn()
const toastError = vi.fn()
const toastInfo = vi.fn()
const toastSuccess = vi.fn()
// TM-2 E4: the background export's requests, apart from the file requests `apiGet` counts.
const jobs = { start: vi.fn(), get: vi.fn(), list: vi.fn(), download: vi.fn() }

vi.mock('@/services/api', () => ({ api: { get: (...args: unknown[]) => apiGet(...args) } }))
vi.mock('@/utils/download', () => ({ downloadBlob: (...args: unknown[]) => downloadBlob(...args) }))
vi.mock('react-hot-toast', () => ({
  default: Object.assign((...a: unknown[]) => toastInfo(...a), {
    success: (...a: unknown[]) => toastSuccess(...a),
    error: (...a: unknown[]) => toastError(...a),
  }),
}))
vi.mock('@/services/caseExportJobService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/caseExportJobService')>()),
  caseExportJobService: {
    start: (...a: unknown[]) => jobs.start(...a),
    get: (...a: unknown[]) => jobs.get(...a),
    list: (...a: unknown[]) => jobs.list(...a),
    download: (...a: unknown[]) => jobs.download(...a),
  },
}))
// A queued export is read again after 5 ms here, not 2 s.
vi.mock('./caseExportJobModel', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./caseExportJobModel')>()),
  CASE_EXPORT_POLL_MS: 5,
}))

import type { CaseExportJob } from '@/services/caseExportJobService'
import ExportCasesMenu from './ExportCasesMenu'
import {
  BACKGROUND_DOWNLOAD_FAILED,
  BACKGROUND_NEEDS_PROJECT,
  BACKGROUND_PREPARING,
  BACKGROUND_STARTED,
  BACKGROUND_STARTED_ALL_FIELDS,
} from './caseExportJobModel'
import { CASE_EXPORT_OPTIONS, EXPORT_FAILED } from './exportCasesModel'

const FILTERS = { status: ['draft', 'review_requested'], owner: 'me', search: '' }

const trigger = () => screen.getByRole('button', { name: 'Export' })
const items = () => screen.queryAllByRole('menuitem')
const item = (label: string) => items().find((el) => el.textContent?.startsWith(label)) as HTMLElement

function open() {
  fireEvent.click(trigger())
}

beforeEach(() => {
  apiGet.mockReset()
  downloadBlob.mockReset()
  toastError.mockReset()
  toastInfo.mockReset()
  toastSuccess.mockReset()
  Object.values(jobs).forEach((fn) => fn.mockReset())
  jobs.list.mockResolvedValue([])
  apiGet.mockResolvedValue({ data: new Blob(['file']) })
})

describe('ExportCasesMenu', () => {
  it('asks for nothing until a format is picked, and lists the four formats with what each is for', () => {
    render(<ExportCasesMenu projectId="project-1" params={FILTERS} />)
    expect(items()).toHaveLength(0)
    expect(trigger()).toHaveAttribute('aria-expanded', 'false')
    open()
    expect(trigger()).toHaveAttribute('aria-expanded', 'true')
    expect(items().map((el) => el.querySelector('span')?.textContent)).toEqual(['Excel', 'Excel, all fields', 'CSV, all fields', 'JSON'])
    expect(item('Excel, all fields')).toHaveTextContent('Can be edited and imported again.')
    expect(screen.getByText('The file holds the cases the filters show.')).toBeInTheDocument()
    expect(apiGet).not.toHaveBeenCalled()
  })

  it('Excel is the workbook the page has always written, under the same filters', async () => {
    render(<ExportCasesMenu projectId="project-1" params={FILTERS} />)
    open()
    fireEvent.click(item('Excel'))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    const [url, config] = apiGet.mock.calls[0] as [string, Record<string, unknown>]
    const parsed = new URL(url, 'http://x')
    expect(parsed.pathname).toBe('/api/v1/test-management/cases/export/excel')
    expect(parsed.searchParams.getAll('status')).toEqual(['draft', 'review_requested'])
    expect(parsed.searchParams.has('format')).toBe(false)
    expect(config).toEqual({ responseType: 'blob', suppressToast: true })
    expect((downloadBlob.mock.calls[0] as [Blob, string])[1]).toBe('test-cases.xlsx')
    // Picking a format closes the menu.
    expect(items()).toHaveLength(0)
  })

  it.each([
    ['Excel, all fields', 'xlsx-v2', 'test-cases-v2.xlsx'],
    ['CSV, all fields', 'csv', 'test-cases.csv'],
    ['JSON', 'json', 'test-cases.json'],
  ])('%s reads the all-fields export as %s and saves %s', async (label, format, fileName) => {
    render(<ExportCasesMenu projectId="project-1" params={FILTERS} />)
    open()
    fireEvent.click(item(label))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    const parsed = new URL(apiGet.mock.calls[0][0] as string, 'http://x')
    expect(parsed.pathname).toBe('/api/v1/test-management/cases/export/v2')
    expect(parsed.searchParams.get('format')).toBe(format)
    expect(parsed.searchParams.get('project_id')).toBe('project-1')
    expect(parsed.searchParams.getAll('status')).toEqual(['draft', 'review_requested'])
    expect(parsed.searchParams.get('owner')).toBe('me')
    const [blob, name] = downloadBlob.mock.calls[0] as [Blob, string]
    expect(name).toBe(fileName)
    expect(blob.type).toBe(CASE_EXPORT_OPTIONS.find((option) => option.id === format)?.mime)
  })

  it('toasts the server sentence of a refusal (its body is a Blob), and saves nothing', async () => {
    const sentence = "A test case's steps or parameters are longer than one Excel cell holds (32,767 characters): export as csv or json instead."
    apiGet.mockRejectedValueOnce({ response: { status: 422, data: new Blob([JSON.stringify({ detail: sentence })]) } })
    render(<ExportCasesMenu projectId="project-1" />)
    open()
    fireEvent.click(item('Excel, all fields'))
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(sentence))
    expect(downloadBlob).not.toHaveBeenCalled()
    // The button is usable again.
    await waitFor(() => expect(trigger()).toBeEnabled())
  })

  it('falls back to one plain sentence when the failure has no readable body', async () => {
    apiGet.mockRejectedValueOnce(new Error('Network Error'))
    render(<ExportCasesMenu projectId={null} />)
    open()
    fireEvent.click(item('JSON'))
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(EXPORT_FAILED))
    expect(new URL(apiGet.mock.calls[0][0] as string, 'http://x').searchParams.has('project_id')).toBe(false)
  })

  it('beside a case it is the icon alone, still named Export', () => {
    const { rerender } = render(<ExportCasesMenu projectId="project-1" />)
    expect(trigger()).toHaveTextContent('Export')
    rerender(<ExportCasesMenu projectId="project-1" compact />)
    expect(trigger()).not.toHaveTextContent('Export')
    expect(trigger()).toHaveAccessibleName('Export')
  })

  describe('version history (TM-2 E2)', () => {
    const group = () => screen.queryByRole('group', { name: 'Version history' })

    it('is not offered unless the host says the account may export it', () => {
      render(<ExportCasesMenu projectId="project-1" params={FILTERS} />)
      open()
      expect(group()).toBeNull()
      expect(items()).toHaveLength(CASE_EXPORT_OPTIONS.length)
    })

    it('adds the history of the same cases under the case formats, as CSV or a workbook', () => {
      render(<ExportCasesMenu projectId="project-1" params={FILTERS} canExportHistory />)
      open()
      expect(group()).not.toBeNull()
      expect(items().map((el) => el.querySelector('span')?.textContent)).toEqual(
        ['Excel', 'Excel, all fields', 'CSV, all fields', 'JSON', 'History, CSV', 'History, Excel'],
      )
      expect(screen.getByText('Every saved version of the cases the filters show.')).toBeInTheDocument()
      expect(apiGet).not.toHaveBeenCalled()
    })

    it.each([['History, CSV', 'csv'], ['History, Excel', 'xlsx']])('%s reads the history route under the list’s filters', async (label, format) => {
      apiGet.mockResolvedValue({ data: new Blob(['h']), headers: { 'content-disposition': `attachment; filename="test-case-history.${format}"` } })
      render(<ExportCasesMenu projectId="project-1" params={FILTERS} canExportHistory />)
      open()
      fireEvent.click(item(label))
      await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
      const [url, config] = apiGet.mock.calls[0] as [string, Record<string, unknown>]
      const parsed = new URL(url, 'http://x')
      expect(parsed.pathname).toBe('/api/v1/test-management/cases/history/export')
      expect(parsed.searchParams.get('project_id')).toBe('project-1')
      expect(parsed.searchParams.getAll('status')).toEqual(['draft', 'review_requested'])
      expect(parsed.searchParams.get('owner')).toBe('me')
      expect(parsed.searchParams.get('format')).toBe(format)
      expect(config).toEqual({ responseType: 'blob', suppressToast: true })
      expect((downloadBlob.mock.calls[0] as [Blob, string])[1]).toBe(`test-case-history.${format}`)
      expect(items()).toHaveLength(0)
    })

    it('toasts the server’s refusal of a selection that is too large', async () => {
      const sentence = '61,000 rows match: an export holds at most 50,000. Narrow the filters and export each part.'
      apiGet.mockRejectedValue({ response: { status: 422, data: new Blob([JSON.stringify({ detail: sentence })]) } })
      render(<ExportCasesMenu projectId="project-1" params={FILTERS} canExportHistory />)
      open()
      fireEvent.click(item('History, CSV'))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith(sentence))
      expect(downloadBlob).not.toHaveBeenCalled()
    })
  })

  describe('background export (TM-2 E4)', () => {
    const tooLarge = (rows: number | null = null, noun = 'cases', limit = 10_000) => ({
      response: {
        status: 422,
        data: new Blob([JSON.stringify({
          detail: {
            code: 'export_too_large',
            message: `More than ${limit} ${noun} match: a direct export holds at most ${limit}. Export them in the background.`,
            limit,
            ...(rows === null ? {} : { rows }),
          },
        })]),
      },
    })
    const job = (over: Partial<CaseExportJob> = {}): CaseExportJob => ({
      id: 'job-1', project_id: 'project-1', kind: 'cases', format: 'csv', status: 'queued', row_count: null, bytes: null,
      file_name: null, error_code: null, error: null, requested_at: '2026-12-25T10:00:00Z', finished_at: null, expires_at: null,
      ...over,
    })
    const done = (over: Partial<CaseExportJob> = {}) =>
      job({ status: 'succeeded', row_count: 23_456, bytes: 9_000_000, file_name: 'test-cases-20261225.csv', expires_at: '2026-12-26T10:00:00Z', ...over })
    const section = () => screen.queryByRole('group', { name: 'Background export' })

    it('a selection too large for a direct export is exported in the background and downloads when it is ready', async () => {
      apiGet.mockRejectedValueOnce(tooLarge())
      jobs.start.mockResolvedValue(job())
      jobs.get.mockResolvedValueOnce(job({ status: 'running' })).mockResolvedValue(done())
      jobs.download.mockResolvedValue('/api/v1/test-management-downloads/job-1?ticket=t')
      render(<ExportCasesMenu projectId="project-1"
        params={{ ...FILTERS, suite_name: 'Checkout', ai_generated: true, limit: 50, offset: 100 }} />)
      open()
      fireEvent.click(item('CSV, all fields'))

      await waitFor(() => expect(jobs.start).toHaveBeenCalledTimes(1))
      // The list's filters, as lists; nothing empty, and none of the list read's paging.
      expect(jobs.start).toHaveBeenCalledWith('project-1', 'cases', 'csv',
        { status: ['draft', 'review_requested'], owner: 'me', suite_name: 'Checkout', ai_generated: true })
      await waitFor(() => expect(toastInfo).toHaveBeenCalledWith(BACKGROUND_STARTED))
      expect(toastError).not.toHaveBeenCalled()
      expect(downloadBlob).not.toHaveBeenCalled()

      // Read until it settles, then one download of that export.
      await waitFor(() => expect(jobs.download).toHaveBeenCalledWith('job-1'))
      expect(jobs.get.mock.calls.length).toBeGreaterThanOrEqual(2)
      await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith('The export is ready: 23,456 cases. The download has started.'))
      expect(jobs.download).toHaveBeenCalledTimes(1)

      // It is not read again once it has settled, and the menu keeps its Download.
      const reads = jobs.get.mock.calls.length
      await new Promise((resolve) => setTimeout(resolve, 30))
      expect(jobs.get.mock.calls.length).toBe(reads)
      open()
      expect(section()).toHaveTextContent('23,456 cases · ready until')
      fireEvent.click(screen.getByRole('button', { name: 'Download' }))
      await waitFor(() => expect(jobs.download).toHaveBeenCalledTimes(2))
    })

    it('says an export is being prepared: on the button and at the top of the menu', async () => {
      apiGet.mockRejectedValueOnce(tooLarge())
      jobs.start.mockResolvedValue(job())
      jobs.get.mockResolvedValue(job({ status: 'running' }))
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      expect(section()).toBeNull()
      fireEvent.click(item('JSON'))
      await waitFor(() => expect(trigger()).toHaveAttribute('title', 'An export is being prepared in the background'))
      // The button stays usable: another format can still be asked for.
      expect(trigger()).toBeEnabled()
      open()
      expect(section()).toHaveTextContent(BACKGROUND_PREPARING)
      // Queued when it was started; the next read says running.
      await waitFor(() => expect(section()).toHaveAttribute('data-export-background', 'running'))
      expect(section()).toHaveTextContent(BACKGROUND_PREPARING)
      expect(screen.queryByRole('button', { name: 'Download' })).toBeNull()
      expect(jobs.download).not.toHaveBeenCalled()
    })

    it('the plain workbook is written in the background as the all-fields workbook, and the toast says so', async () => {
      apiGet.mockRejectedValueOnce(tooLarge())
      jobs.start.mockResolvedValue(job({ format: 'xlsx-v2' }))
      jobs.get.mockResolvedValue(job({ format: 'xlsx-v2', status: 'running' }))
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      fireEvent.click(item('Excel'))
      await waitFor(() => expect(jobs.start).toHaveBeenCalledWith('project-1', 'cases', 'xlsx-v2', {}))
      await waitFor(() => expect(toastInfo).toHaveBeenCalledWith(BACKGROUND_STARTED_ALL_FIELDS))
    })

    it('a version history too large for a direct export is exported in the background too', async () => {
      apiGet.mockRejectedValueOnce(tooLarge(61_234, 'versions', 50_000))
      jobs.start.mockResolvedValue(job({ kind: 'history' }))
      jobs.get.mockResolvedValue(done({ kind: 'history', row_count: 61_234, file_name: 'test-case-history-20261225.csv' }))
      jobs.download.mockResolvedValue('x')
      render(<ExportCasesMenu projectId="project-1" params={FILTERS} canExportHistory />)
      open()
      fireEvent.click(item('History, CSV'))
      await waitFor(() => expect(jobs.start).toHaveBeenCalledWith('project-1', 'history', 'csv', { status: ['draft', 'review_requested'], owner: 'me' }))
      await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith('The export is ready: 61,234 versions. The download has started.'))
    })

    it('with every project shown it asks for one project instead of starting an export', async () => {
      apiGet.mockRejectedValueOnce(tooLarge())
      render(<ExportCasesMenu projectId={null} />)
      open()
      fireEvent.click(item('JSON'))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith(BACKGROUND_NEEDS_PROJECT))
      expect(jobs.start).not.toHaveBeenCalled()
      // Nothing is looked for either: there is no project to look in.
      expect(jobs.list).not.toHaveBeenCalled()
    })

    it('an export already in progress is waited for instead of failing', async () => {
      const sentence = 'You already have an export of this project in progress. Wait for it to finish.'
      apiGet.mockRejectedValueOnce(tooLarge())
      jobs.start.mockRejectedValue({ response: { status: 409, data: { detail: { code: 'export_running', message: sentence, job_id: 'job-9' } } } })
      jobs.get.mockResolvedValueOnce(job({ id: 'job-9', status: 'running' })).mockResolvedValue(done({ id: 'job-9' }))
      jobs.download.mockResolvedValue('x')
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      fireEvent.click(item('JSON'))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith(sentence))
      expect(jobs.get).toHaveBeenCalledWith('job-9')
      await waitFor(() => expect(jobs.download).toHaveBeenCalledWith('job-9'))
    })

    it('a refused start is said in the server sentence and nothing is waited for', async () => {
      const sentence = '123,456 cases match: a background export holds at most 100,000. Narrow the filters and export each part.'
      apiGet.mockRejectedValueOnce(tooLarge())
      jobs.start.mockRejectedValue({ response: { status: 422, data: { detail: { code: 'job_too_large', message: sentence, rows: 123_456, limit: 100_000 } } } })
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      fireEvent.click(item('JSON'))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith(sentence))
      await waitFor(() => expect(trigger()).toBeEnabled())
      expect(jobs.get).not.toHaveBeenCalled()
      open()
      expect(section()).toBeNull()
    })

    it('an export that fails says why, in a toast and in the menu, and downloads nothing', async () => {
      const why = 'The export could not be stored (ConnectionError). Start it again.'
      apiGet.mockRejectedValueOnce(tooLarge())
      jobs.start.mockResolvedValue(job())
      jobs.get.mockResolvedValue(job({ status: 'failed', error_code: 'export_write', error: why }))
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      fireEvent.click(item('JSON'))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith(why))
      expect(jobs.download).not.toHaveBeenCalled()
      expect(toastSuccess).not.toHaveBeenCalled()
      open()
      expect(section()).toHaveTextContent(why)
      expect(screen.queryByRole('button', { name: 'Download' })).toBeNull()
    })

    it('opening the menu finds an export started earlier: it waits for its Download and is looked for once', async () => {
      jobs.list.mockResolvedValue([job({ id: 'old', status: 'expired' }), done({ id: 'job-7' })])
      jobs.download.mockResolvedValue('x')
      render(<ExportCasesMenu projectId="project-1" />)
      expect(jobs.list).not.toHaveBeenCalled()
      open()
      expect(jobs.list).toHaveBeenCalledWith('project-1')
      await waitFor(() => expect(section()).toHaveTextContent('23,456 cases · ready until'))
      // Found, not started here: nothing downloads by itself.
      expect(jobs.download).not.toHaveBeenCalled()
      expect(toastSuccess).not.toHaveBeenCalled()
      fireEvent.click(screen.getByRole('button', { name: 'Download' }))
      await waitFor(() => expect(jobs.download).toHaveBeenCalledWith('job-7'))
      fireEvent.click(trigger())
      open()
      expect(jobs.list).toHaveBeenCalledTimes(1)
      expect(apiGet).not.toHaveBeenCalled()
    })

    it('an export found still running is read until it finishes, and then waits for its Download', async () => {
      jobs.list.mockResolvedValue([job({ id: 'job-7', status: 'running' })])
      jobs.get.mockResolvedValue(done({ id: 'job-7' }))
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      await waitFor(() => expect(section()).toHaveTextContent('23,456 cases · ready until'))
      expect(jobs.get).toHaveBeenCalledWith('job-7')
      // Started on an earlier visit: saving a file now would be a surprise.
      await new Promise((resolve) => setTimeout(resolve, 30))
      expect(jobs.download).not.toHaveBeenCalled()
      expect(toastSuccess).not.toHaveBeenCalled()
      expect(screen.getByRole('button', { name: 'Download' })).toBeEnabled()
    })

    it('a download refused because the export expired says so and withdraws the button', async () => {
      const sentence = 'This export has expired. Start it again.'
      jobs.list.mockResolvedValue([done()])
      jobs.download.mockRejectedValue({ response: { status: 410, data: { detail: { code: 'export_expired', message: sentence } } } })
      jobs.get.mockResolvedValue(job({ status: 'expired' }))
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      fireEvent.click(await screen.findByRole('button', { name: 'Download' }))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith(sentence))
      await waitFor(() => expect(section()).toBeNull())
    })

    it('a download link that is not this export’s is not followed', async () => {
      jobs.list.mockResolvedValue([done()])
      jobs.download.mockRejectedValue(new Error('A download link cannot be issued right now. Try again in a moment.'))
      jobs.get.mockResolvedValue(done())
      render(<ExportCasesMenu projectId="project-1" />)
      open()
      fireEvent.click(await screen.findByRole('button', { name: 'Download' }))
      await waitFor(() => expect(toastError).toHaveBeenCalledWith('A download link cannot be issued right now. Try again in a moment.'))
      expect(toastError).not.toHaveBeenCalledWith(BACKGROUND_DOWNLOAD_FAILED)
      // Still ready: the button stays.
      expect(await screen.findByRole('button', { name: 'Download' })).toBeEnabled()
    })

    it('another project’s export is not this project’s', async () => {
      jobs.list.mockResolvedValueOnce([done()]).mockResolvedValue([])
      const { rerender } = render(<ExportCasesMenu projectId="project-1" />)
      open()
      await waitFor(() => expect(section()).not.toBeNull())
      fireEvent.click(trigger())
      rerender(<ExportCasesMenu projectId="project-2" />)
      open()
      expect(jobs.list).toHaveBeenLastCalledWith('project-2')
      expect(section()).toBeNull()
    })
  })
})
