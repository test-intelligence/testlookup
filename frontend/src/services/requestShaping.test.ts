/**
 * Services that decide WHAT goes on the wire (optional params left out, lists
 * repeated the way FastAPI reads them) or what a caller gets back (404 as
 * "none", a named file). The query string is rendered by the real shared axios
 * instance; only the send is replaced.
 */
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { exportActivity, listActivity } from './activityService'
import { analyticsService } from './analyticsService'
import { api } from './api'
import { myFailuresService } from './myFailuresService'
import { upsertTeamChannel } from './ownershipService'
import { releasesService } from './releasesService'
import { downloadEvidenceBundle, downloadPdf } from './reportExportService'
import { getSavedView, listSavedViews, withRelease } from './savedViewsService'
import { suitesService } from './suitesService'

const get = vi.spyOn(api, 'get')
const send = { post: vi.spyOn(api, 'post'), put: vi.spyOn(api, 'put'), delete: vi.spyOn(api, 'delete') }
const click = vi.spyOn(HTMLAnchorElement.prototype, 'click')

/** Path + query of the last GET, as the browser would send it. */
function sent(): string {
  const [url, config] = get.mock.calls[get.mock.calls.length - 1]
  return api.getUri({ url, params: config?.params }).replace(/^https?:\/\/[^/]+/, '')
}

let savedAs: string | null
beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue({ data: {}, headers: {} })
  for (const method of Object.values(send)) method.mockResolvedValue({ data: {} })
  savedAs = null
  Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
  click.mockImplementation(function (this: HTMLAnchorElement) { savedAs = this.download })
})
afterEach(() => { vi.useRealTimers() })
afterAll(() => {
  vi.restoreAllMocks()
  Reflect.deleteProperty(URL, 'createObjectURL')
  Reflect.deleteProperty(URL, 'revokeObjectURL')
})

describe('myFailuresService', () => {
  it('leaves out what is absent: never project_id=null', async () => {
    await myFailuresService.list({ project_id: null, release_id: [], suite_name: null })
    expect(sent()).toBe('/api/v1/me/assigned-failures')
  })

  it('sends zero days, and repeats several releases as a bare key', async () => {
    await myFailuresService.list({ project_id: 'p1', days: 0, page: 2, size: 10, scope: 'team', release_id: ['r2', 'r1'], suite_name: 'Login' })
    expect(sent()).toBe('/api/v1/me/assigned-failures?project_id=p1&days=0&page=2&size=10&scope=team&release_id=r1&release_id=r2&suite_name=Login')
  })

  it('the badge count carries the same scope as the list', async () => {
    await myFailuresService.count({ project_id: 'p1', days: 7, scope: 'mine', release_id: 'r1', suite_name: ['b', 'a'] })
    expect(sent()).toBe('/api/v1/me/assigned-failures/count?project_id=p1&days=7&scope=mine&release_id=r1&suite_name=a&suite_name=b')
  })
})

describe('activityService', () => {
  it('several categories go out as a repeated bare key', async () => {
    await listActivity('p1', { category: ['run', 'defect'], limit: 5 })
    expect(sent()).toBe('/api/v1/projects/p1/activity?category=run&category=defect&limit=5')
  })

  it('an export is saved under the project and format, and reports truncation', async () => {
    get.mockResolvedValue({ data: 'a,b', headers: { 'x-truncated': 'true', 'x-row-count': '5000' } })
    expect(await exportActivity('p1', { format: 'csv', q: 'x' })).toEqual({ truncated: true, rowCount: 5000 })
    expect(savedAs).toBe('activity-p1.csv')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:x')
  })

  it('a server that sends no export headers reads as complete with no count', async () => {
    get.mockResolvedValue({ data: '' })
    expect(await exportActivity('p1', { format: 'ndjson' })).toEqual({ truncated: false, rowCount: 0 })
  })
})

describe('savedViewsService', () => {
  it('lists with only the filters given', async () => {
    await listSavedViews()
    expect(sent()).toBe('/api/v1/saved-views')
    await listSavedViews('p1', 'trends')
    expect(sent()).toBe('/api/v1/saved-views?project_id=p1&page=trends')
  })

  it('opening a view says which project the reader is in, when there is one', async () => {
    await getSavedView('v1', 'p1')
    expect(sent()).toBe('/api/v1/saved-views/v1?active_project_id=p1')
    await getSavedView('v1', null)
    expect(sent()).toBe('/api/v1/saved-views/v1')
  })

  it('withRelease stores the release, removes the key for none, and leaves its input alone', () => {
    const filters = { days: 7, release_id: 'old' }
    expect(withRelease(filters, 'new')).toEqual({ days: 7, release_id: 'new' })
    expect(withRelease(filters, null)).toEqual({ days: 7 })
    expect(withRelease(filters, '')).toEqual({ days: 7 })
    expect(filters).toEqual({ days: 7, release_id: 'old' })
  })
})

describe('reportExportService', () => {
  it('names the PDF by run and layout and leaves the refusal to the caller', async () => {
    get.mockResolvedValue({ data: new Blob(['pdf']) })
    await downloadPdf('12345678-abcd', 'executive')
    expect(sent()).toBe('/api/v1/reports/runs/12345678-abcd/pdf?layout=executive')
    expect(get.mock.calls[0][1]).toMatchObject({ responseType: 'blob', suppressToast: true })
    expect(savedAs).toBe('report-12345678-executive.pdf')
  })

  it('a refused bundle saves no file', async () => {
    get.mockRejectedValue(new Error('403'))
    await expect(downloadEvidenceBundle('12345678-abcd')).rejects.toThrow('403')
    expect(savedAs).toBeNull()
    expect(get.mock.calls[0][1]).toMatchObject({ responseType: 'blob', suppressToast: true })
  })
})

describe('releasesService', () => {
  it('a release never evaluated has no gate; any other failure stays a failure', async () => {
    get.mockRejectedValueOnce({ response: { status: 404 } })
    expect(await releasesService.getGate('r1')).toBeNull()
    get.mockRejectedValueOnce({ response: { status: 500 } })
    await expect(releasesService.getGate('r1')).rejects.toEqual({ response: { status: 500 } })
  })

  it.each([
    [`attachment; filename="plan.ics"`, 'plan.ics'],
    [`attachment; filename=plan.ics`, 'plan.ics'],
    [`attachment; filename="x.ics"; filename*=UTF-8''caf%C3%A9.ics`, 'café.ics'],
    [`attachment; filename*=UTF-8''%E0%A4%A`, 'testlookup-releases.ics'],
    [undefined, 'testlookup-releases.ics'],
  ])('the schedule for %j is saved as %s', async (header, name) => {
    vi.useFakeTimers()
    get.mockResolvedValue({ data: new Blob(['x']), headers: { 'content-disposition': header } })
    await releasesService.exportSchedule('ics', 'p1')
    expect(sent()).toBe('/api/v1/releases/schedule.ics?project_id=p1')
    expect(savedAs).toBe(name)
  })

  it("reads a release's test plan runs at their own address", async () => {
    get.mockResolvedValue({ data: { enabled: false, blocking: false, truncated: false, runs: [] } })
    expect(await releasesService.getManualRuns('r1')).toEqual({ enabled: false, blocking: false, truncated: false, runs: [] })
    expect(sent()).toBe('/api/v1/releases/r1/manual-runs')
  })

  it('a phase draft sends the file OR the text, as multipart', async () => {
    const file = new File(['# PRD'], 'prd.md')
    await releasesService.draftPhases('r1', { file, text: 'ignored' })
    await releasesService.draftPhases('r1', { text: 'pasted' })
    const [withFile, withText] = send.post.mock.calls.map(([, body]) => body as FormData)
    expect((withFile.get('file') as File).name).toBe('prd.md')
    expect(withFile.has('text')).toBe(false)
    expect(withText.get('text')).toBe('pasted')
    expect(send.post.mock.calls[0][2]?.headers).toEqual({ 'Content-Type': undefined })
  })
})

describe('analyticsService', () => {
  it('kind evidence is looked up by test case, else by fingerprint in a project', async () => {
    await analyticsService.getKindEvidence({ projectId: 'p1', testFingerprint: 'fp', testCaseId: 'c1' })
    expect(sent()).toBe('/api/v1/analytics/kind-evidence?test_case_id=c1')
    await analyticsService.getKindEvidence({ projectId: 'p1', testFingerprint: 'fp' })
    expect(sent()).toBe('/api/v1/analytics/kind-evidence?project_id=p1&test_fingerprint=fp')
  })

  it('a release match goes out only with a release', async () => {
    await analyticsService.getDefectTrend('p1', { days: 7, releaseMatch: 'affects', releaseIds: [] })
    expect(sent()).toBe('/api/v1/analytics/defects/trend?project_id=p1&days=7')
    await analyticsService.getDefectTrend('p1', { days: 7, releaseMatch: 'affects', releaseIds: ['r1', 'r2'] })
    expect(sent()).toBe('/api/v1/analytics/defects/trend?project_id=p1&days=7&release_id=r1&release_id=r2&release_match=affects')
  })
})

describe('paths and bodies built from data', () => {
  it('a team name with a slash stays one path segment', async () => {
    await upsertTeamChannel('p1', 'Core/API team', { channel_type: 'slack' })
    expect(send.put.mock.calls[0][0]).toBe('/api/v1/projects/p1/ownership/team-channels/Core%2FAPI%20team')
  })

  it('a managed-link removal carries its reason in the DELETE body', async () => {
    await suitesService.unlinkManagedCase('c1', 'wrong match')
    expect(send.delete).toHaveBeenCalledWith('/api/v1/canonical-test-cases/c1/managed-link', { data: { reason: 'wrong match' } })
  })

  it('orphaned tests for every project send no project', async () => {
    await suitesService.listOrphanedCanonicals(null, { page: 2 })
    expect(sent()).toBe('/api/v1/canonical-test-cases/orphaned?page=2')
  })
})
