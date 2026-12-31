/**
 * Issue 994: the Inbox's triage words, the bounded runner behind a bulk
 * change, the sentences that report a change, and the defect a failure
 * starts from.
 */
import { describe, expect, it } from 'vitest'
import type { MyFailureItem } from '@/types/myFailures'
import {
  BULK_CONCURRENCY, TRIAGE_CHOICES, TRIAGE_LABEL, bulkChoices, bulkQuestion, defectDraft, defectNote, reportParts,
  runLimited, sortParam, triageBefore, triageLabel,
} from './triageModel'

const failure = (over: Partial<MyFailureItem> = {}): MyFailureItem => ({
  id: 'f-1', test_name: 'test_pay', suite_name: 'Checkout', status: 'FAILED', created_at: '2026-10-05T12:00:00Z',
  test_run_id: 'run-1', project_id: 'p-1', navigation_url: '/runs/run-1/tests/f-1', ...over,
})
const before = (id: string, status: 'PENDING_REVIEW' | 'FLAKY_TEST' = 'PENDING_REVIEW') => ({ id, testName: `test ${id}`, status, notes: null })

describe('triage words', () => {
  it('"Reviewed & approved" is called "No action needed"; the stored value is unchanged', () => {
    expect(TRIAGE_LABEL.REVIEWED_APPROVED).toBe('No action needed')
    expect(TRIAGE_CHOICES[0]).toMatchObject({ value: 'REVIEWED_APPROVED', label: 'No action needed' })
    expect(Object.values(TRIAGE_LABEL)).not.toContain('Reviewed & approved')
  })

  it('names every status, a missing one as pending, and an unknown one by its own words', () => {
    expect(triageLabel('WONT_FIX')).toBe("Won't fix")
    expect(triageLabel(undefined)).toBe('Pending review')
    expect(triageLabel('SOMETHING_NEW')).toBe('something new')
  })

  it('a bulk change never offers "Defect created"; the Triaged list adds the way back, first', () => {
    expect(bulkChoices(false).map((choice) => choice.value)).toEqual(['REVIEWED_APPROVED', 'AUTOMATION_SCRIPT_ISSUE', 'FLAKY_TEST', 'WONT_FIX'])
    expect(bulkChoices(true).map((choice) => choice.value)).toEqual(['PENDING_REVIEW', 'REVIEWED_APPROVED', 'AUTOMATION_SCRIPT_ISSUE', 'FLAKY_TEST', 'WONT_FIX'])
  })
})

describe('runLimited', () => {
  it('never has more than the limit in flight, answers in the items\' order, and one failure does not stop the rest', async () => {
    let inFlight = 0
    let most = 0
    const settled = await runLimited([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], BULK_CONCURRENCY, async (n) => {
      inFlight += 1
      most = Math.max(most, inFlight)
      // Later items finish sooner, so the order of the answers is not the order of completion.
      await new Promise((done) => setTimeout(done, 12 - n))
      inFlight -= 1
      if (n % 4 === 0) throw new Error(`no ${n}`)
      return n * 10
    })
    expect(BULK_CONCURRENCY).toBe(4)
    expect(most).toBe(4)
    expect(settled.map((result) => result.item)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    expect(settled.filter((result) => result.ok).map((result) => result.ok && result.value)).toEqual([10, 20, 30, 50, 60, 70, 90, 100])
    expect(settled.filter((result) => !result.ok).map((result) => result.item)).toEqual([4, 8])
  })

  it('nothing to do sends nothing', async () => {
    let calls = 0
    expect(await runLimited([], 4, async () => { calls += 1 })).toEqual([])
    expect(calls).toBe(0)
  })
})

describe('what a change says', () => {
  it('one row names the test and the new status', () => {
    expect(reportParts({ kind: 'set', to: 'FLAKY_TEST', done: [before('a')], failed: [] }))
      .toEqual({ done: '"test a" set to "Flaky test".', failed: '', note: '' })
  })

  it('a bulk change counts what changed and what was refused, with the first reason', () => {
    const report = {
      kind: 'set' as const, to: 'REVIEWED_APPROVED' as const, done: [before('a'), before('b'), before('c')],
      failed: [{ id: 'd', testName: 'test d', reason: 'Only the assignee or a QA lead can triage this failure' }],
    }
    expect(reportParts(report)).toEqual({
      done: '3 of 4 failures set to "No action needed".',
      failed: '1 of 4 could not be changed: Only the assignee or a QA lead can triage this failure',
      note: '',
    })
    expect(reportParts({ ...report, done: [] }).done).toBe('')
    expect(reportParts({ ...report, done: [] }).failed).toBe('"test d" could not be changed: Only the assignee or a QA lead can triage this failure')
  })

  it('an undo says what each failure is back to', () => {
    expect(reportParts({ kind: 'undo', done: [before('a')], failed: [] }).done).toBe('"test a" is back to "Pending review".')
    expect(reportParts({ kind: 'undo', done: [before('a', 'FLAKY_TEST')], failed: [] }).done).toBe('"test a" is back to "Flaky test".')
    expect(reportParts({ kind: 'undo', done: [before('a'), before('b')], failed: [{ id: 'c', testName: 'test c', reason: 'gone' }] }))
      .toEqual({ done: '2 of 3 failures put back.', failed: '1 of 3 could not be put back: gone', note: '' })
  })

  it('after a defect was created, Undo is said to leave the defect', () => {
    expect(reportParts({ kind: 'set', to: 'DEFECT_CREATED', done: [before('a')], failed: [], defectCreated: true }).note)
      .toBe('Undo puts the status back; the defect stays on the Defects page.')
  })

  it('the question before a bulk change states the number of rows and what happens to them', () => {
    expect(bulkQuestion(3, 'FLAKY_TEST', false)).toBe('Set 3 failures to "Flaky test"? They leave this list; you can undo it afterwards.')
    expect(bulkQuestion(1, 'WONT_FIX', false)).toBe('Set 1 failure to "Won\'t fix"? It leaves this list; you can undo it afterwards.')
    expect(bulkQuestion(2, 'PENDING_REVIEW', true)).toBe('Set 2 failures to "Pending review"? They go back to the failures waiting for triage.')
    expect(bulkQuestion(2, 'WONT_FIX', true)).toBe('Set 2 failures to "Won\'t fix"?')
  })
})

describe('what Undo sends back', () => {
  it('is the status and notes the failure had; a failure never triaged was pending with none', () => {
    expect(triageBefore(failure())).toEqual({ id: 'f-1', testName: 'test_pay', status: 'PENDING_REVIEW', notes: null })
    expect(triageBefore(failure({ triage_status: 'WONT_FIX', triage_notes: 'old checkout' })))
      .toEqual({ id: 'f-1', testName: 'test_pay', status: 'WONT_FIX', notes: 'old checkout' })
  })
})

describe('the defect a failure starts from', () => {
  it('names the test and the first line of its error, and describes where it failed', () => {
    const draft = defectDraft(
      failure({ error_message: '\n  TimeoutError: gateway took 5012 ms\n  at pay()', last_failure_step: 'Click "Pay"', build_number: 'main-412' }),
      'https://tl.example.test',
    )
    expect(draft.title).toBe('test_pay: TimeoutError: gateway took 5012 ms')
    expect(draft.description.split('\n')).toEqual([
      'Test: test_pay', 'Suite: Checkout', 'Build: main-412', 'Error: TimeoutError: gateway took 5012 ms', '  at pay()',
      'Failed at: Click "Pay"', 'Test result: https://tl.example.test/runs/run-1/tests/f-1',
    ])
  })

  it('a failure with no message still gets a title, and a long one is cut to the form\'s 255', () => {
    expect(defectDraft(failure({ error_message: null })).title).toBe('test_pay fails')
    expect(defectDraft(failure({ error_message: 'x'.repeat(400) })).title).toHaveLength(255)
  })

  it('the triage note names the defect, its Jira link and what was typed, within the 2000 the server takes', () => {
    expect(defectNote({ id: 'd-123456789', title: 'Pay times out', jira_ticket_url: 'https://jira.example.test/browse/SHOP-7' }, '  seen twice '))
      .toBe('Defect d-123456: Pay times out\nhttps://jira.example.test/browse/SHOP-7\nseen twice')
    expect(defectNote({ id: 'd-123456789', title: 'Pay times out' }, '')).toBe('Defect d-123456: Pay times out')
    expect(defectNote({ id: 'd-1', title: 't' }, 'y'.repeat(3000))).toHaveLength(2000)
  })
})

describe('the header sort as the list\'s sort value', () => {
  it('Age ascending is the newest failure first; no column is the list\'s own order', () => {
    expect(sortParam('age', 'asc')).toBe('newest')
    expect(sortParam('age', 'desc')).toBe('oldest')
    expect(sortParam('suite', 'asc')).toBe('suite_asc')
    expect(sortParam('suite', 'desc')).toBe('suite_desc')
    expect(sortParam(null, 'asc')).toBeUndefined()
  })
})
