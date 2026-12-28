import { describe, expect, it } from 'vitest'
import { CASE_IDS, LOGIN, LOGIN_DETAIL, LOGOUT, LONGER_STEPS, step } from '@/test/sharedStepsFixtures'
import type { SharedStepsTestCase } from '@/types/test-library'
import type { TestCaseBulkResponse } from '@/types/test-management'
import {
  NAME_MISSING, STEP_MISSING, changeBody, createBody, deletedText, formProblem, hasText, isNewVersion, notUpdated, optionText, updateRequests, usedByText,
  type SharedStepsForm,
} from './sharedStepsModel'
import { addStep, stepForms, updateStep } from './stepsModel'

const formOf = (over: Partial<SharedStepsForm> = {}): SharedStepsForm => ({
  name: LOGIN.name, description: LOGIN.description ?? '', steps: stepForms(LONGER_STEPS), summary: '', ...over,
})

it('counts read as sentences', () => {
  expect([optionText(LOGIN), optionText(LOGOUT)]).toEqual(['Log in (3 steps)', 'Log out (1 step)'])
  expect([usedByText(LOGIN), usedByText(LOGOUT), usedByText({ used_by: 1200, outdated: 0 })]).toEqual(['4 (2 to update)', '0', '1,200'])
  expect([hasText([]), hasText([2]), hasText([1, 2]), hasText([1, 2, 3])]).toEqual(['Version —', 'Version 2', 'Versions 1 and 2', 'Versions 1, 2 and 3'])
  expect([deletedText('Log in', 0), deletedText('Log in', 1), deletedText('Log in', 4)]).toEqual([
    'Log in deleted', 'Log in deleted. 1 test case keeps the steps.', 'Log in deleted. 4 test cases keep the steps.',
  ])
})

describe('the form', () => {
  it('needs a name and a step with an action', () => {
    expect(formProblem(formOf())).toBeNull()
    expect(formProblem(formOf({ name: ' ' }))).toBe(NAME_MISSING)
    expect(formProblem(formOf({ steps: addStep([]) }))).toBe(STEP_MISSING)
  })

  it('sends new shared steps whole, without numbers', () => {
    expect(createBody(formOf({ name: ' Log in ', description: ' ', steps: stepForms([step(1, 'Open', 'It opens'), step(2, 'Sign in')]) }))).toEqual({
      name: 'Log in', description: null, steps: [{ action: 'Open', expected_result: 'It opens' }, { action: 'Sign in', expected_result: null }],
    })
  })

  it('sends only what changed, and the reason only with other steps', () => {
    expect(changeBody(LOGIN_DETAIL, formOf({ summary: 'nothing' }))).toBeNull()
    expect(changeBody(LOGIN_DETAIL, formOf({ description: '', summary: 'x' }))).toEqual({ description: null })
    expect(changeBody({ ...LOGIN_DETAIL, description: undefined }, formOf({ description: '' }))).toBeNull()
    const other = updateStep(stepForms(LONGER_STEPS), 2, 'action', 'Close the message')
    expect(isNewVersion(LOGIN_DETAIL, { steps: other })).toBe(true)
    expect(isNewVersion(LOGIN_DETAIL, { steps: addStep(stepForms(LONGER_STEPS)) })).toBe(false)      // an empty one is left out
    expect(changeBody(LOGIN_DETAIL, formOf({ steps: other, summary: ' Shorter ' }))).toEqual({
      steps: createBody(formOf({ steps: other })).steps, change_summary: 'Shorter',
    })
    expect(changeBody(LOGIN_DETAIL, formOf({ steps: other, summary: ' ' }))).toStrictEqual({ steps: createBody(formOf({ steps: other })).steps })
    expect(changeBody(LOGIN_DETAIL, formOf({ name: 'Sign in' }))).toEqual({ name: 'Sign in' })
  })
})

describe('updating the test cases', () => {
  it('sends each with the version that was read, 200 at a time', () => {
    const many: SharedStepsTestCase[] = Array.from({ length: 201 }, (_, n) => ({ ...LOGIN_DETAIL.test_cases[0], id: `case-${n}`, version: n + 1 }))
    const requests = updateRequests(many)
    expect(requests.map((one) => Object.keys(one).length)).toEqual([200, 1])
    expect([requests[0]['case-0'], requests[1]['case-200']]).toEqual([1, 201])
    expect(updateRequests([])).toEqual([])
  })

  it('names those that were not, and why', () => {
    const answer = (rows: Array<Partial<TestCaseBulkResponse['results'][number]>>) => ({ changed: 0, results: rows }) as TestCaseBulkResponse
    expect(notUpdated(LOGIN_DETAIL.test_cases, [
      answer([{ id: CASE_IDS[0], outcome: 'changed' }, { id: CASE_IDS[1], outcome: 'skipped', reason: 'Somebody changed it' }]),
      answer([{ id: CASE_IDS[3], outcome: 'not_found' }, { id: 'abcdefgh-1', outcome: 'skipped', reason: ' ' }, { id: CASE_IDS[2], outcome: 'unchanged' }]),
    ])).toEqual([
      { id: CASE_IDS[1], title: 'Pay by cheque', reason: 'Somebody changed it' },
      { id: CASE_IDS[3], title: 'Return an order', reason: 'No longer in this project' },
      { id: 'abcdefgh-1', title: 'abcdefgh', reason: 'It could not be changed' },
    ])
  })
})
