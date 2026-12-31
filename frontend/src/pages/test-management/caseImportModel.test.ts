/** TM-1 I3, I7: the words and the rules of background imports, the list of imports and undo. */
import { describe, expect, it } from 'vitest'
import type { CaseImport, CaseImportUndo } from '@/types/test-library'
import {
  STOPPING_TEXT, WAITING_TEXT, importResult, isLive, percentDone, progressText, refusalCode, reportFileName, stoppedLine,
  summaryChips, undoProgressText, undoQuestion, undoneLine,
} from './caseImportModel'

const summary = (over: Partial<CaseImport['summary']> = {}): CaseImport['summary'] => ({
  rows: 0, create: 0, duplicate: 0, invalid: 0, created: 0, update: 0, unchanged: 0, conflict: 0, updated: 0, skipped: 0, ...over,
})
const job = (over: Partial<CaseImport> = {}) =>
  ({ kind: 'import', status: 'running', mode: 'create', done_rows: 0, total_rows: 10, cancelling: false, error: null, undo: null, summary: summary(), ...over }) as CaseImport
const undo = (over: Partial<CaseImportUndo> = {}) => ({
  id: 'u', status: 'succeeded', requested_by: 'Lena Marsh', requested_at: '2026-09-18T12:05:00Z', finished_at: null, total_rows: 3,
  done_rows: 3, cancelling: false, deprecated: 1, restored: 0, skipped: 0, error: null, ...over,
}) as CaseImportUndo

describe('how far it is', () => {
  it.each([
    [job({ status: 'queued' }), WAITING_TEXT],
    [job({ status: 'queued', done_rows: 400, total_rows: 50000 }), 'Importing: 400 of 50,000 rows'],
    [job({ kind: 'check', total_rows: null, done_rows: 1200 }), 'Checking the file: 1,200 rows checked'],
    [job({ kind: 'check', total_rows: null, done_rows: 1 }), 'Checking the file: 1 row checked'],
    [job({ kind: 'check', total_rows: null, done_rows: 1200, format: 'gherkin' }), 'Checking the file: 1,200 scenarios checked'],
    [job({ done_rows: 400, total_rows: 9000, format: 'gherkin' }), 'Importing: 400 of 9,000 scenarios'],
    [job({ done_rows: 400, total_rows: 9000, format: 'gherkin', file_name: 'features.zip' }), 'Importing: 400 of 9,000 rows'],
    [job({ cancelling: true, done_rows: 5 }), STOPPING_TEXT],
  ])('%#', (one, text) => expect(progressText(one)).toBe(text))

  it('says what an undo has done', () => {
    expect(undoProgressText(undo({ status: 'queued', done_rows: 0 }))).toBe(WAITING_TEXT)
    expect(undoProgressText(undo({ status: 'running', done_rows: 1, total_rows: 1 }))).toBe('Undoing: 1 of 1 test case')
    expect(undoProgressText(undo({ status: 'running', cancelling: true }))).toBe(STOPPING_TEXT)
  })

  it('has a percentage only once the size is known, never above 100', () => {
    expect(percentDone({ done_rows: 5, total_rows: null })).toBeNull()
    expect(percentDone({ done_rows: 0, total_rows: 0 })).toBeNull()
    expect(percentDone({ done_rows: 1, total_rows: 3 })).toBe(33)
    expect(percentDone({ done_rows: 9, total_rows: 3 })).toBe(100)
  })

  it('is live while the import or its undo is', () => {
    expect(isLive(null)).toBe(false)
    expect(isLive(job())).toBe(true)
    expect(isLive(job({ status: 'checked' }))).toBe(false)
    expect(isLive(job({ status: 'succeeded', undo: undo() }))).toBe(false)
    expect(isLive(job({ status: 'succeeded', undo: undo({ status: 'queued' }) }))).toBe(true)
  })
})

describe('what came of it', () => {
  it.each([
    [{ rows: 3, created: 3 }, '3 added'],
    [{ rows: 3, updated: 3 }, '3 updated'],
    [{ rows: 3, unchanged: 3 }, '0 added · 3 unchanged'],
    [{ rows: 12000, created: 4000, skipped: 8000 }, '4,000 added · 8,000 not imported'],
    [{ rows: 9, created: 1, updated: 2, unchanged: 3, duplicate: 1, conflict: 1, invalid: 1 }, '1 added · 2 updated · 3 unchanged · 3 not imported'],
  ])('%#', (counts, text) => expect(importResult({ summary: summary(counts) })).toBe(text))

  it('says why it is not whole', () => {
    expect(stoppedLine(job({ status: 'succeeded' }))).toBeNull()
    expect(stoppedLine(job({ status: 'cancelled' }))).toBe('The import was cancelled.')
    expect(stoppedLine(job({ status: 'cancelled', kind: 'check' }))).toBe('The check was cancelled.')
    expect(stoppedLine(job({ status: 'cancelled', error: 'Kept.' }))).toBe('The import was cancelled. Kept.')
    expect(stoppedLine(job({ status: 'failed', error: 'It broke.' }))).toBe('It broke.')
  })

  it('counts the chips from the server, "Not imported" only for an import that stopped', () => {
    const counts = summary({ rows: 9, created: 1, updated: 2, unchanged: 3, conflict: 1, invalid: 2 })
    expect(summaryChips({ mode: 'upsert', summary: counts }, true).map((chip) => `${chip.label} ${chip.count}`))
      .toEqual(['All 9', 'Created 1', 'Updated 2', 'Unchanged 3', 'Conflict 1', 'Duplicate 0', 'Invalid 2'])
    expect(summaryChips({ mode: 'create', summary: { ...counts, skipped: 4 } }, true).slice(-1)).toEqual([{ id: 'skipped', label: 'Not imported', count: 4 }])
  })
})

describe('undo', () => {
  it('asks with what it will do', () => {
    const rest = 'A test case that was changed after the import stays as it is.'
    expect(undoQuestion({ summary: summary({ created: 1 }) })).toBe(`The 1 test case it added is deprecated. ${rest}`)
    expect(undoQuestion({ summary: summary({ updated: 2 }) })).toBe(`The 2 test cases it updated go back to the earlier version. ${rest}`)
  })

  it('says what it did, also when it stopped', () => {
    expect(undoneLine(null)).toBeNull()
    expect(undoneLine(undo({ status: 'running' }))).toBeNull()
    expect(undoneLine(undo({ skipped: 2 }))).toMatch(/^Undone .+ by Lena Marsh: 1 deprecated, 0 restored, 2 left as they are$/)
    expect(undoneLine(undo({ status: 'cancelled', requested_by: null }))).toMatch(/^Undo cancelled [^:]+:\d\d: 1 deprecated, 0 restored$/)
    expect(undoneLine(undo({ status: 'failed' }))).toMatch(/^Undo stopped /)
  })
})

describe('small things', () => {
  it('names the report after the file, whatever the name holds', () => {
    expect(reportFileName({ file_name: 'my cases.v2.xlsx' })).toBe('import-report-my-cases.v2.csv')
    expect(reportFileName({ file_name: '../../x.csv' })).toBe('import-report-..-..-x.csv')
  })

  it('reads the code of a structured refusal only', () => {
    const error = (detail: unknown) => ({ response: { data: { detail } } })
    expect(refusalCode(error({ code: 'import_too_large', message: 'x' }))).toBe('import_too_large')
    expect(refusalCode(error('import_too_large'))).toBeNull()
    expect(refusalCode(error([{ msg: 'x' }]))).toBeNull()
    expect(refusalCode(new Error('network'))).toBeNull()
  })
})
