/** TM-2 E4: the background export's requests, and the one link a download may follow. */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiGet = vi.fn()
const apiPost = vi.fn()

vi.mock('@/services/api', () => ({
  api: { get: (...args: unknown[]) => apiGet(...args), post: (...args: unknown[]) => apiPost(...args) },
}))

import { CASE_EXPORT_TICKET_UNAVAILABLE, caseExportJobService, caseExportTicketLink } from './caseExportJobService'

const JOB = 'f3b0c4d2-9c1e-4e55-8d27-0a1b2c3d4e5f'
const LINK = `/api/v1/test-management-downloads/${JOB}?ticket=bgxL9LRLxqmwK39TbJJy_RPuaqL-xdla6CoT04l4N2I`

let followed: string[]

beforeEach(() => {
  apiGet.mockReset()
  apiPost.mockReset()
  followed = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) {
    followed.push(this.getAttribute('href') ?? '')
  })
})

describe('caseExportJobService', () => {
  it('starts a cases export with the format and the filters in the body, the project in the query', async () => {
    apiPost.mockResolvedValue({ data: { id: JOB, status: 'queued' } })
    const created = await caseExportJobService.start('project-1', 'cases', 'csv', { status: ['active'], owner: 'me' })
    expect(created).toEqual({ id: JOB, status: 'queued' })
    expect(apiPost).toHaveBeenCalledWith(
      '/api/v1/test-management/case-exports/cases',
      { format: 'csv', status: ['active'], owner: 'me' },
      { suppressToast: true, params: { project_id: 'project-1' } },
    )
  })

  it('starts a history export on its own route', async () => {
    apiPost.mockResolvedValue({ data: { id: JOB } })
    await caseExportJobService.start('project-1', 'history', 'xlsx', {})
    expect(apiPost).toHaveBeenCalledWith(
      '/api/v1/test-management/case-exports/history', { format: 'xlsx' }, { suppressToast: true, params: { project_id: 'project-1' } },
    )
  })

  it('starts an export of the audit trail with the filters of the Audit tab', async () => {
    apiPost.mockResolvedValue({ data: { id: JOB } })
    await caseExportJobService.start('project-1', 'audit', 'json', { action: ['updated'], from: '2026-12-01T00:00:00.000Z' })
    expect(apiPost).toHaveBeenCalledWith(
      '/api/v1/test-management/case-exports/audit',
      { format: 'json', action: ['updated'], from: '2026-12-01T00:00:00.000Z' },
      { suppressToast: true, params: { project_id: 'project-1' } },
    )
  })

  it('reads one export and lists this account’s exports of a project', async () => {
    apiGet.mockResolvedValueOnce({ data: { id: JOB, status: 'running' } })
    expect(await caseExportJobService.get(JOB)).toEqual({ id: JOB, status: 'running' })
    expect(apiGet).toHaveBeenLastCalledWith(`/api/v1/test-management/case-exports/${JOB}`, { suppressToast: true })

    apiGet.mockResolvedValueOnce({ data: { items: [{ id: JOB }] } })
    expect(await caseExportJobService.list('project-1')).toEqual([{ id: JOB }])
    expect(apiGet).toHaveBeenLastCalledWith('/api/v1/test-management/case-exports', { suppressToast: true, params: { project_id: 'project-1' } })

    // A body that is not the list (a proxy's page, an older server) is no exports, not a crash.
    apiGet.mockResolvedValueOnce({ data: '<html>' })
    expect(await caseExportJobService.list('project-1')).toEqual([])
  })

  it('downloads through one ticket and a navigation to its link', async () => {
    apiPost.mockResolvedValue({ data: { ticket: 't', expires_in: 60, url: LINK } })
    expect(await caseExportJobService.download(JOB)).toBe(LINK)
    expect(apiPost).toHaveBeenCalledWith(`/api/v1/test-management/case-exports/${JOB}/download-ticket`, undefined, { suppressToast: true })
    expect(followed).toEqual([LINK])
    // The link element does not stay in the page.
    expect(document.querySelector(`a[href="${LINK}"]`)).toBeNull()
  })

  it.each([
    ['another origin', `https://elsewhere.example${LINK}`],
    ['another job', LINK.replace(JOB, '00000000-0000-4000-8000-000000000000')],
    ['another path', `/api/v1/project-data-downloads/${JOB}?ticket=abc`],
    ['a second parameter', `${LINK}&next=https://elsewhere.example`],
    ['a script', 'javascript:alert(1)'],
    ['no link', undefined],
  ])('never follows %s', async (_name, url) => {
    apiPost.mockResolvedValue({ data: { url } })
    await expect(caseExportJobService.download(JOB)).rejects.toThrow(CASE_EXPORT_TICKET_UNAVAILABLE)
    expect(followed).toEqual([])
    expect(caseExportTicketLink(url, JOB)).toBeNull()
  })

  it('a refused ticket rejects with the server’s answer and follows nothing', async () => {
    const refusal = { response: { status: 410, data: { detail: { code: 'export_expired', message: 'This export has expired. Start it again.' } } } }
    apiPost.mockRejectedValue(refusal)
    await expect(caseExportJobService.download(JOB)).rejects.toBe(refusal)
    expect(followed).toEqual([])
  })
})
