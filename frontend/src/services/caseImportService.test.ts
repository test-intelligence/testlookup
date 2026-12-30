/** TM-1 I3, I7: the requests of background imports, the list and undo. */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiGet = vi.fn()
const apiPost = vi.fn()
vi.mock('@/services/api', () => ({
  api: { get: (...args: unknown[]) => apiGet(...args), post: (...args: unknown[]) => apiPost(...args) },
}))

import { caseImportService } from './caseImportService'

const BASE = '/api/v1/test-management/case-imports'
const QUIET = { suppressToast: true }

beforeEach(() => {
  apiGet.mockReset().mockResolvedValue({ data: 'answer' })
  apiPost.mockReset().mockResolvedValue({ data: 'answer' })
})

describe('caseImportService', () => {
  it('sends the file as a form, the choices in the query, without a time limit', async () => {
    const file = new File(['Title\n'], 'big.csv')
    expect(await caseImportService.start('p-1', file, 'upsert', true)).toBe('answer')
    const [url, form, config] = apiPost.mock.calls[0]
    expect(url).toBe(BASE)
    expect((form as FormData).get('file')).toBe(file)
    expect(config).toEqual({
      ...QUIET, params: { project_id: 'p-1', mode: 'upsert', apply_status: true }, headers: { 'Content-Type': undefined }, timeout: 0,
    })
    await caseImportService.start('p-1', file, 'create', false)
    expect(apiPost.mock.calls[1][2].params).toEqual({ project_id: 'p-1', mode: 'create' })
    expect([...(apiPost.mock.calls[1][1] as FormData).keys()]).toEqual(['file'])
    // TM-1 I4: the mapping of the file goes with it.
    const mapping = { columns: { 'Case name': 'Title' }, values: {} }
    await caseImportService.start('p-1', file, 'create', false, mapping)
    expect(JSON.parse((apiPost.mock.calls[2][1] as FormData).get('mapping') as string)).toEqual(mapping)
  })

  it('reads the list, one import, its rows and its report', async () => {
    await caseImportService.list('p-1', 10, 20)
    expect(apiGet).toHaveBeenLastCalledWith(BASE, { ...QUIET, params: { project_id: 'p-1', limit: 10, offset: 20 } })
    await caseImportService.get('i-1')
    expect(apiGet).toHaveBeenLastCalledWith(`${BASE}/i-1`, QUIET)
    await caseImportService.rows('i-1', 100, 101, 'invalid')
    expect(apiGet).toHaveBeenLastCalledWith(`${BASE}/i-1/rows`, { ...QUIET, params: { limit: 100, after: 101, outcome: 'invalid' } })
    await caseImportService.rows('i-1', 100)
    expect(apiGet).toHaveBeenLastCalledWith(`${BASE}/i-1/rows`, { ...QUIET, params: { limit: 100, after: 0 } })
    await caseImportService.report('i-1')
    expect(apiGet).toHaveBeenLastCalledWith(`${BASE}/i-1/report`, { ...QUIET, responseType: 'blob' })
  })

  it.each(['apply', 'cancel', 'undo'] as const)('posts %s to its own route', async (step) => {
    expect(await caseImportService[step]('i-1')).toBe('answer')
    expect(apiPost).toHaveBeenCalledWith(`${BASE}/i-1/${step}`, undefined, QUIET)
  })
})
