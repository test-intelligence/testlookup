/** TM-2 E4: the background export's rules: what a job's body holds, what a refusal means, what the menu says. */
import { describe, expect, it } from 'vitest'
import type { CaseExportJob } from '@/services/caseExportJobService'
import {
  BACKGROUND_FAILED,
  BACKGROUND_PREPARING,
  backgroundFormat,
  caseExportFilters,
  currentExport,
  exportRefusal,
  isLive,
  isReady,
  readyToast,
  readyUntil,
  rowsText,
  statusLine,
} from './caseExportJobModel'

const job = (over: Partial<CaseExportJob> = {}): CaseExportJob => ({
  id: 'job-1', project_id: 'p', kind: 'cases', format: 'csv', status: 'queued', row_count: null, bytes: null, file_name: null,
  error_code: null, error: null, requested_at: null, finished_at: null, expires_at: null, ...over,
})

describe('caseExportFilters', () => {
  it('keeps the list’s filters, lists as lists, and drops everything else', () => {
    expect(caseExportFilters({
      status: ['draft', '', 'active'], test_type: 'functional', priority: [], search: '  login ', owner: 'me', automation: '',
      requirement: 'REQ-1', limit: 50, offset: 0, sort: 'title', project_id: 'p',
    })).toEqual({ status: ['draft', 'active'], test_type: ['functional'], search: '  login ', owner: 'me', requirement: 'REQ-1' })
  })

  it('keeps the folder, and "without subfolders" with it', () => {
    expect(caseExportFilters({ folder: 'f-1', subfolders: false })).toEqual({ folder: 'f-1', subfolders: false })
    expect(caseExportFilters({ folder: 'none', subfolders: true })).toEqual({ folder: 'none' })
    expect(caseExportFilters({ subfolders: false })).toEqual({})
  })

  it('keeps the filters by custom field, a single one as a list too', () => {
    expect(caseExportFilters({ custom_field: 'browser:Chrome' })).toEqual({ custom_field: ['browser:Chrome'] })
    expect(caseExportFilters({ custom_field: ['browser:Chrome', 'due:'] })).toEqual({ custom_field: ['browser:Chrome', 'due:'] })
  })

  it('keeps the suite and who wrote the case (the AI drafts view)', () => {
    expect(caseExportFilters({ suite_name: 'Checkout', status: ['draft'], ai_generated: true, include_automation: true }))
      .toEqual({ suite_name: 'Checkout', status: ['draft'], ai_generated: true })
    expect(caseExportFilters({ ai_generated: false })).toEqual({ ai_generated: false })
    expect(caseExportFilters({ suite_name: ' ', ai_generated: null })).toEqual({})
  })

  it('is empty without filters', () => {
    expect(caseExportFilters()).toEqual({})
    expect(caseExportFilters({ status: null, search: '   ', owner: undefined })).toEqual({})
  })
})

describe('backgroundFormat', () => {
  it.each([
    ['excel', 'xlsx-v2'], ['xlsx-v2', 'xlsx-v2'], ['csv', 'csv'], ['json', 'json'], ['history-csv', 'csv'], ['history-xlsx', 'xlsx'],
  ])('%s is written in the background as %s', (option, format) => {
    expect(backgroundFormat(option)).toBe(format)
  })
})

describe('exportRefusal', () => {
  it('reads a coded refusal, a plain sentence, and nothing', () => {
    expect(exportRefusal({ code: 'export_running', message: ' Wait. ', job_id: 'j' })).toEqual({ code: 'export_running', message: 'Wait.', jobId: 'j' })
    expect(exportRefusal('Too long for a cell.')).toEqual({ code: null, message: 'Too long for a cell.', jobId: null })
    expect(exportRefusal(undefined)).toEqual({ code: null, message: null, jobId: null })
    expect(exportRefusal([{ msg: 'field required' }])).toEqual({ code: null, message: null, jobId: null })
    expect(exportRefusal({ code: 7, message: '', job_id: 3 })).toEqual({ code: null, message: null, jobId: null })
  })
})

describe('what the menu shows', () => {
  const ready = job({ status: 'succeeded', row_count: 12_345, file_name: 'test-cases-20261225.csv', expires_at: '2026-12-26T10:00:00Z' })

  it('an export in progress is live; a finished one with a file is ready', () => {
    expect([job(), job({ status: 'running' })].map(isLive)).toEqual([true, true])
    expect([ready, job({ status: 'failed' }), job({ status: 'expired' }), null].map(isLive)).toEqual([false, false, false, false])
    expect(isReady(ready)).toBe(true)
    // Past its expiry the server names no file: it is not offered.
    expect(isReady({ ...ready, file_name: null })).toBe(false)
    expect(isReady(job())).toBe(false)
  })

  it('on return it shows the export in progress first, else the newest that finished or failed', () => {
    const running = job({ id: 'r', status: 'running' })
    const failed = job({ id: 'f', status: 'failed' })
    expect(currentExport([ready, running])?.id).toBe('r')
    expect(currentExport([job({ id: 'e', status: 'expired' }), failed, ready])?.id).toBe('f')
    expect(currentExport([job({ id: 'e', status: 'expired' }), { ...ready, file_name: null }])).toBeNull()
    expect(currentExport([])).toBeNull()
  })

  it('counts cases or versions, one or many', () => {
    expect(rowsText({ kind: 'cases', row_count: 12_345 })).toBe('12,345 cases')
    expect(rowsText({ kind: 'cases', row_count: 1 })).toBe('1 case')
    expect(rowsText({ kind: 'history', row_count: 61_234 })).toBe('61,234 versions')
    expect(rowsText({ kind: 'history', row_count: null })).toBe('0 versions')
    expect(readyToast({ kind: 'history', row_count: 1 })).toBe('The export is ready: 1 version. The download has started.')
  })

  it('says until when the file can be downloaded, and nothing without a readable time', () => {
    expect(readyUntil('2026-12-26T10:00:00Z')).toMatch(/^ready until Dec 2\d, \d\d:\d\d$/)
    expect(readyUntil(null)).toBe('')
    expect(readyUntil('not a time')).toBe('')
  })

  it('one line per state; none for no export or an expired one', () => {
    expect(statusLine(null)).toBeNull()
    expect(statusLine(job())).toBe(BACKGROUND_PREPARING)
    expect(statusLine(job({ status: 'running' }))).toBe(BACKGROUND_PREPARING)
    expect(statusLine(ready)).toMatch(/^12,345 cases · ready until Dec 2\d, \d\d:\d\d$/)
    expect(statusLine({ ...ready, expires_at: null })).toBe('12,345 cases')
    expect(statusLine(job({ status: 'failed', error: ' The export was interrupted before it finished. Start it again. ' })))
      .toBe('The export was interrupted before it finished. Start it again.')
    expect(statusLine(job({ status: 'failed' }))).toBe(BACKGROUND_FAILED)
    expect(statusLine(job({ status: 'expired' }))).toBeNull()
    expect(statusLine({ ...ready, file_name: null })).toBeNull()
  })
})
