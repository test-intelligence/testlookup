import { describe, expect, it } from 'vitest'
import { counts } from '@/test/planRunMocks'
import {
  EMPTY_DRAFT,
  FAILED_STEP_NEEDS_NOTE,
  draftProblem,
  effectiveStatus,
  hasInput,
  leftText,
  minutesOf,
  originText,
  passRemaining,
  progressText,
  resultBody,
  resultsText,
  statusFromSteps,
  statusToken,
  versionText,
  type ResultDraft,
} from './planRunsModel'

const draft = (over: Partial<ResultDraft> = {}): ResultDraft => ({ ...EMPTY_DRAFT, ...over })
const step = (status: 'passed' | 'failed' | 'blocked' | 'skipped' | null, note = '') => ({ status, note })

describe('the words of a run', () => {
  it('says how far it is and names only the results it has', () => {
    expect(progressText(counts())).toBe('2 of 4 run: 1 passed, 1 failed')
    expect(progressText(counts({ total: 3, not_run: 3, passed: 0, failed: 0 }))).toBe('0 of 3 run')
    expect(resultsText(counts())).toBe('1 passed, 1 failed')
    expect(resultsText(counts({ total: 3, not_run: 3, passed: 0, failed: 0 }))).toBe('No results yet')
  })

  it('counts one test case as one', () => {
    expect(leftText(counts({ not_run: 1 }))).toBe('1 test case has no result.')
    expect(leftText(counts())).toBe('2 test cases have no result.')
    expect(leftText(counts({ not_run: 0 }))).toBeNull()
  })

  it('says where a run came from only when no person started it', () => {
    expect(originText({ source: 'person' })).toBeNull()
    expect(originText({ source: 'result' })).toBe('Started by its first result')
    expect(originText({ source: 'import' })).toBe('Results from before test plan runs')
  })

  it('names the version of the run, and today\'s when it differs', () => {
    expect(versionText({ case_version: 3, current_version: 3 })).toBe('v3')
    expect(versionText({ case_version: 3, current_version: 5 })).toBe('v3, case now v5')
    expect(versionText({ case_version: 3, current_version: null })).toBe('v3, no longer in the project')
  })

  it('a status it does not know has the colours of not run', () => {
    expect(statusToken('paused')).toBe(statusToken('not_run'))
    expect(statusToken('failed')).not.toBe(statusToken('not_run'))
  })
})

describe('a result', () => {
  it.each([
    [['passed', 'failed', 'blocked'], 'failed'], [['passed', 'blocked'], 'blocked'], [['skipped', 'passed'], 'passed'],
    [['skipped'], 'skipped'], [[], null],
  ] as const)('the steps %j say %s', (statuses, expected) => {
    expect(statusFromSteps(statuses.map((status) => ({ status })))).toBe(expected)
  })

  it('the tester\'s choice wins over the steps', () => {
    const steps = { 1: step('passed'), 2: step('failed') }
    expect(effectiveStatus(draft({ steps }))).toBe('failed')
    expect(effectiveStatus(draft({ steps, status: 'blocked' }))).toBe('blocked')
    expect(effectiveStatus(draft())).toBeNull()
  })

  it('a failed step with another result needs a note', () => {
    const steps = { 1: step('failed') }
    expect(draftProblem(draft({ steps }))).toBeNull()
    expect(draftProblem(draft({ steps, status: 'passed' }))).toBe(FAILED_STEP_NEEDS_NOTE)
    expect(draftProblem(draft({ steps, status: 'passed', notes: '   ' }))).toBe(FAILED_STEP_NEEDS_NOTE)
    expect(draftProblem(draft({ steps, status: 'passed', notes: 'Known typo' }))).toBeNull()
  })

  it.each([['', null], ['  ', null], ['0', 0], ['12', 12], ['100000', 100000], ['100001', undefined], ['1.5', undefined], ['-1', undefined], ['ten', undefined]])(
    'minutes %j are read as %j', (text, expected) => { expect(minutesOf(text)).toBe(expected) },
  )

  it('posts only what was entered, in the order of the steps', () => {
    expect(resultBody(draft())).toBeNull()
    expect(resultBody(draft({ notes: 'just a note' }))).toBeNull()
    expect(resultBody(draft({ status: 'passed' }))).toEqual({ status: 'passed' })
    expect(resultBody(draft({ minutes: '4', notes: ' slow ', steps: { 2: step('failed', ' 500 '), 1: step('passed'), 3: step(null, 'x') } }))).toEqual({
      notes: 'slow', duration_minutes: 4,
      steps: [{ step_number: 1, status: 'passed' }, { step_number: 2, status: 'failed', note: '500' }],
    })
    expect(resultBody(draft({ status: 'passed', minutes: 'ten' }))).toBeNull()
  })

  it('passes the steps without a result and leaves the others', () => {
    const next = passRemaining(draft({ steps: { 2: step('failed', 'no receipt') } }), [1, 2, 3])
    expect(next.steps).toEqual({ 1: step('passed'), 2: step('failed', 'no receipt'), 3: step('passed') })
  })

  it('knows whether something would be lost', () => {
    expect(hasInput(EMPTY_DRAFT)).toBe(false)
    expect(hasInput(draft({ steps: { 1: step(null) } }))).toBe(false)
    expect(hasInput(draft({ steps: { 1: step('passed') } }))).toBe(true)
    expect(hasInput(draft({ notes: 'x' }))).toBe(true)
    expect(hasInput(draft({ minutes: '3' }))).toBe(true)
    expect(hasInput(draft({ status: 'skipped' }))).toBe(true)
  })
})
