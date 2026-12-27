import { describe, expect, it } from 'vitest'
import { counts, refused } from '@/test/planRunMocks'
import {
  EMPTY_DRAFT,
  ENVIRONMENTS_PER_START,
  FAILED_STEP_NEEDS_NOTE,
  assignedText,
  burndownText,
  draftProblem,
  effectiveStatus,
  environmentType,
  environmentsChosenText,
  hasInput,
  leftText,
  minutesOf,
  originText,
  passRemaining,
  progressText,
  resultBody,
  resultsText,
  saysRunsAreOff,
  shownOf,
  startedText,
  statusFromSteps,
  statusToken,
  unassignedText,
  versionText,
  wholeRunText,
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

describe('environments, assignment and the report', () => {
  it('says what a start does with the chosen environments, and when no more can be chosen', () => {
    expect(environmentsChosenText(0)).toBe('Choose several to start one run for each.')
    expect(environmentsChosenText(1)).toBe('One run is started, on this environment.')
    expect(environmentsChosenText(2)).toBe('2 runs are started, one for each environment. The plan shows the last one.')
    expect(environmentsChosenText(ENVIRONMENTS_PER_START)).toMatch(/At most 10 can be started at a time\.$/)
  })

  it('names one started run, and counts several', () => {
    expect(startedText({ name: 'Run 3', started: ['a'] })).toBe('Run 3 started')
    expect(startedText({ name: 'Run 5', started: ['a', 'b', 'c'] })).toBe('3 runs started')
  })

  it('has a word for every type, and shows a type it does not know as it is', () => {
    expect(environmentType('browser')).toBe('Browser')
    expect(environmentType('satellite')).toBe('satellite')
  })

  it('only the server\'s own sentence means that runs are off', () => {
    expect(saysRunsAreOff(refused(409, 'Test plan runs are off for this project.'))).toBe(true)
    expect(saysRunsAreOff(refused(409, '"Run 2" is closed.'))).toBe(false)
    expect(saysRunsAreOff(new Error('Network Error'))).toBe(false)
  })

  it('counts one and many in an assignment', () => {
    expect(assignedText({ assigned: 1, assignee_name: 'Tess Tester' })).toBe('1 test case assigned to Tess Tester')
    expect(assignedText({ assigned: 12, assignee_name: null })).toBe('12 test cases assigned to nobody')
    expect(assignedText({ assigned: 0, assignee_name: 'Tess Tester' })).toBe('Already assigned to Tess Tester')
    expect(wholeRunText(1)).toBe('The one test case of the run')
    expect(wholeRunText(1200)).toBe('All 1,200 test cases of the run')
  })

  it('says where the burndown stands, of an open and of a closed run', () => {
    expect(burndownText({ state: 'open', counts: counts() })).toBe('2 of 4 test cases have no result yet.')
    expect(burndownText({ state: 'closed', counts: counts({ not_run: 1 }) })).toBe('1 of 4 test cases has no result.')
    expect(burndownText({ state: 'closed', counts: counts({ not_run: 0 }) })).toBe('Every one of 4 test cases has a result.')
  })

  it('says when a list is not all of them, and what nobody is assigned to', () => {
    expect(shownOf(200, 200, 'suite')).toBeNull()
    expect(shownOf(200, 1342, 'suite')).toBe('The first 200 of 1,342 suites. Export the run for all of them.')
    expect(unassignedText(0)).toBeNull()
    expect(unassignedText(1)).toBe('1 test case without a result is assigned to nobody.')
    expect(unassignedText(3)).toBe('3 test cases without a result are assigned to nobody.')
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
