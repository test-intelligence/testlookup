/**
 * TM-2 E2 / E3 / E5: the data exports' menu and the option lists it is given —
 * each option reads its own route, the file is saved under the server's name,
 * and a refusal is toasted in the server's own sentence.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiGet = vi.fn()
const downloadBlob = vi.fn()
const toastError = vi.fn()

vi.mock('@/services/api', () => ({ api: { get: (...args: unknown[]) => apiGet(...args) } }))
vi.mock('@/utils/download', () => ({ downloadBlob: (...args: unknown[]) => downloadBlob(...args) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: (...a: unknown[]) => toastError(...a) }) }))

import DataExportMenu from './DataExportMenu'
import {
  caseHistoryExportOptions,
  casesHistoryExportOptions,
  HISTORY_EXPORT_FAILED,
  HISTORY_EXPORT_LABEL,
  HISTORY_EXPORT_NOTE,
  planResultsExportOptions,
  traceabilityExportOptions,
} from './dataExportModel'

const CASE = '1a2b3c4d-0000-4000-8000-000000000001'
const trigger = () => screen.getByRole('button', { name: HISTORY_EXPORT_LABEL })
const items = () => screen.queryAllByRole('menuitem')
const item = (label: string) => items().find((el) => el.querySelector('span')?.textContent === label) as HTMLElement

function renderMenu(props: Partial<Parameters<typeof DataExportMenu>[0]> = {}) {
  return render(
    <DataExportMenu
      name="case-history"
      label={HISTORY_EXPORT_LABEL}
      menuLabel={HISTORY_EXPORT_LABEL}
      options={caseHistoryExportOptions(CASE)}
      note={HISTORY_EXPORT_NOTE}
      failedText={HISTORY_EXPORT_FAILED}
      {...props}
    />,
  )
}

beforeEach(() => {
  apiGet.mockReset()
  downloadBlob.mockReset()
  toastError.mockReset()
  apiGet.mockResolvedValue({ data: new Blob(['file']), headers: {} })
})

describe('the option lists', () => {
  const paths = (options: { url: string }[]) => options.map((o) => {
    const url = new URL(o.url, 'http://x')
    return `${url.pathname}?${url.searchParams.toString()}`
  })

  it('one case: its own history route, as CSV, a workbook or JSON', () => {
    const options = caseHistoryExportOptions(CASE)
    expect(options.map((o) => [o.label, o.fileName])).toEqual([
      ['CSV', 'test-case-history.csv'], ['Excel', 'test-case-history.xlsx'], ['JSON', 'test-case-history.json'],
    ])
    expect(paths(options)).toEqual(['csv', 'xlsx', 'json'].map((f) => `/api/v1/test-management/cases/${CASE}/history/export?format=${f}`))
  })

  it('the cases a list shows: the bulk route, under the list’s filters, one key per value', () => {
    const options = casesHistoryExportOptions('project-1', { status: ['draft', 'approved'], owner: 'me', search: '' })
    expect(options.map((o) => o.label)).toEqual(['History, CSV', 'History, Excel'])
    const url = new URL(options[0].url, 'http://x')
    expect(url.pathname).toBe('/api/v1/test-management/cases/history/export')
    expect(url.searchParams.get('project_id')).toBe('project-1')
    expect(url.searchParams.getAll('status')).toEqual(['draft', 'approved'])
    expect(url.searchParams.get('owner')).toBe('me')
    expect(url.searchParams.has('search')).toBe(false)
    expect(url.searchParams.get('format')).toBe('csv')
    expect(new URL(options[1].url, 'http://x').searchParams.get('format')).toBe('xlsx')
    // The two ids differ from the case formats' ids, which share the Cases Export menu.
    expect(options.map((o) => o.id)).toEqual(['history-csv', 'history-xlsx'])
  })

  it('a plan’s results: the workbook first, then CSV, each its own route', () => {
    const options = planResultsExportOptions('plan-9')
    expect(options.map((o) => [o.label, o.url, o.fileName])).toEqual([
      ['Excel', '/api/v1/test-management/plans/plan-9/export/xlsx', 'test-plan-results.xlsx'],
      ['CSV', '/api/v1/test-management/plans/plan-9/export/csv', 'test-plan-results.csv'],
    ])
  })

  it('the requirement links: one project, three formats', () => {
    expect(paths(traceabilityExportOptions('p 1'))).toEqual(
      ['csv', 'xlsx', 'json'].map((f) => `/api/v1/test-management/traceability/export?project_id=p+1&format=${f}`),
    )
  })
})

describe('DataExportMenu', () => {
  it('asks for nothing until a format is picked, and says what the file holds', () => {
    renderMenu()
    expect(items()).toHaveLength(0)
    fireEvent.click(trigger())
    expect(trigger()).toHaveAttribute('aria-expanded', 'true')
    expect(items().map((el) => el.querySelector('span')?.textContent)).toEqual(['CSV', 'Excel', 'JSON'])
    expect(screen.getByText(HISTORY_EXPORT_NOTE)).toBeInTheDocument()
    expect(apiGet).not.toHaveBeenCalled()
  })

  it('reads the picked format as a blob and saves it under the name the server sent', async () => {
    apiGet.mockResolvedValue({
      data: new Blob(['a,b']),
      headers: { 'content-disposition': 'attachment; filename="test-case-history-1a2b3c4d.csv"' },
    })
    renderMenu()
    fireEvent.click(trigger())
    fireEvent.click(item('CSV'))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    expect(apiGet).toHaveBeenCalledWith(
      `/api/v1/test-management/cases/${CASE}/history/export?format=csv`, { responseType: 'blob', suppressToast: true },
    )
    const [blob, name] = downloadBlob.mock.calls[0] as [Blob, string]
    expect(name).toBe('test-case-history-1a2b3c4d.csv')
    expect(blob.type).toBe('text/csv;charset=utf-8')
    expect(items()).toHaveLength(0)          // picking a format closes the menu
    expect(toastError).not.toHaveBeenCalled()
  })

  it('falls back to its own file name when the browser cannot read the header', async () => {
    renderMenu()
    fireEvent.click(trigger())
    fireEvent.click(item('Excel'))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    expect((downloadBlob.mock.calls[0] as [Blob, string])[1]).toBe('test-case-history.xlsx')
  })

  it('toasts a refusal in the server’s own sentence, and saves nothing', async () => {
    const sentence = '51,204 rows match: an export holds at most 50,000. Narrow the filters and export each part.'
    apiGet.mockRejectedValue({ response: { status: 422, data: new Blob([JSON.stringify({ detail: sentence })]) } })
    renderMenu()
    fireEvent.click(trigger())
    fireEvent.click(item('JSON'))
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(sentence))
    expect(downloadBlob).not.toHaveBeenCalled()
    await waitFor(() => expect(trigger()).not.toBeDisabled())
  })

  it('says its own sentence when the failure carried none', async () => {
    apiGet.mockRejectedValue(new Error('Network Error'))
    renderMenu()
    fireEvent.click(trigger())
    fireEvent.click(item('CSV'))
    await waitFor(() => expect(toastError).toHaveBeenCalledWith(HISTORY_EXPORT_FAILED))
  })

  it('is busy while a file is on its way: no second request', async () => {
    let finish: (value: unknown) => void = () => undefined
    apiGet.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    renderMenu()
    fireEvent.click(trigger())
    fireEvent.click(item('CSV'))
    const busy = await screen.findByRole('button', { name: 'Exporting…' })
    expect(busy).toBeDisabled()
    fireEvent.click(busy)
    expect(items()).toHaveLength(0)
    expect(apiGet).toHaveBeenCalledTimes(1)
    finish({ data: new Blob(['x']), headers: {} })
    await waitFor(() => expect(trigger()).not.toBeDisabled())
  })

  it('stays out of the way while its host is exporting something else', () => {
    renderMenu({ disabled: true })
    expect(trigger()).toBeDisabled()
  })
})
