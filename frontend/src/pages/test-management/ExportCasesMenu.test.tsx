/**
 * TM-2 E1: the Cases Export menu — four formats, each written under the
 * list's filters; a refusal toasted in the server's own sentence.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiGet = vi.fn()
const downloadBlob = vi.fn()
const toastError = vi.fn()

vi.mock('@/services/api', () => ({ api: { get: (...args: unknown[]) => apiGet(...args) } }))
vi.mock('@/utils/download', () => ({ downloadBlob: (...args: unknown[]) => downloadBlob(...args) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: (...a: unknown[]) => toastError(...a) }) }))

import ExportCasesMenu from './ExportCasesMenu'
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
})
