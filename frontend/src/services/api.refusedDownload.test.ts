/**
 * A request for a file gets the API's JSON refusal as a file (a Blob) as well. Through the real interceptor: the
 * reason must reach the toast and `serverReason`, as for any other request.
 */
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const toastError = vi.hoisted(() => vi.fn())

vi.mock('@/store/authStore', () => ({
  useAuthStore: { getState: () => ({ token: 'access-token', refreshAccessToken: vi.fn() }) },
}))
vi.mock('react-hot-toast', () => ({ default: { error: toastError, success: vi.fn() } }))

const { api } = await import('./api')
const { serverReason } = await import('./apiErrors')
const { summaryReportService: report } = await import('./summaryReportService')

const answerWith = (data: unknown) => {
  api.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    throw new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST', config, {}, { status: 409, data, headers: {}, config } as AxiosResponse)
  }
}
const download = (options = {}) =>
  api.get('/api/v1/file', { responseType: 'blob', ...options }).then(() => null, (error: unknown) => error)

beforeEach(() => toastError.mockReset())
afterEach(() => { api.defaults.adapter = undefined })

describe('a refused download', () => {
  it('has the reason of the API, for the toast and for the page', async () => {
    answerWith(new Blob([JSON.stringify({ detail: 'The report awaits review' })]))
    expect(serverReason(await download())).toBe('The report awaits review')
    expect(toastError.mock.calls).toEqual([['The report awaits review']])
  })

  it('has it without a toast where the page speaks for itself', async () => {
    answerWith(new Blob([JSON.stringify({ detail: { code: 'gone', message: 'The file has expired' } })]))
    expect(serverReason(await download({ suppressToast: true }))).toBe('The file has expired')
    expect(toastError).not.toHaveBeenCalled()
  })

  it.each([
    ['the PDF', () => report.downloadPdf({ mode: 'window', project_id: 'p-1', days: 7 })],
    ['the workbook', () => report.downloadXlsx({ mode: 'window', project_id: 'p-1', days: 7 })],
    ['a second try of an export', () => report.retryExport('e-1')],
    ['a finished export', () => report.downloadExport('e-1')],
    ['the analysis report', () => report.downloadAnalysisReport({ project_id: 'p-1', window: '7d' })],
  ])('of the summary report is said once, by the page: %s', async (_name, call) => {
    answerWith({ detail: 'The report awaits review' })
    expect(serverReason(await call().then(() => null, (error: unknown) => error))).toBe('The report awaits review')
    expect(toastError).not.toHaveBeenCalled()
  })

  it('is still a refusal when a gateway answered with a page of its own', async () => {
    const page = new Blob(['<html>Bad gateway</html>'])
    answerWith(page)
    const error = await download()
    expect(serverReason(error)).toBeUndefined()
    expect((error as AxiosError).response?.data).toBe(page)
    // Issue 983: a sentence, not the HTTP library's "Request failed with status code 409".
    expect(toastError.mock.calls).toEqual([['This conflicts with a change made in the meantime. Reload the page and try again.']])
  })
})
