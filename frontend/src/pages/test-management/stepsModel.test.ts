import { describe, expect, it } from 'vitest'
import { LOGIN_ID, LOGIN_STEPS, LOGIN_USE, LOGOUT_ID, LONGER_STEPS, from, numbered, step } from '@/test/sharedStepsFixtures'
import {
  UNNAMED, addShared, addStep, blocksOf, moveStep, removeStep, rowBlocks, sameSteps, stepForms, stepsBody, unlinkShared, updateShared, updateStep,
  type StepForm,
} from './stepsModel'

const LOGIN_NOW = { id: LOGIN_ID, name: 'Log in', version: 3, steps: LONGER_STEPS }
const actions = (steps: ReadonlyArray<{ action: string }>) => steps.map((one) => one.action)
const uses = (steps: readonly StepForm[]) => rowBlocks(steps).map((block) => block.steps[0].shared?.version ?? null)
/** Which use the second row is of. */
const useOf = (steps: readonly StepForm[]) => steps[1].shared?.use ?? -1
/** Pay, Log in, Log in, Read the bill. */
const saved = numbered([step(1, 'Pay'), ...from(LOGIN_STEPS), ...from(LOGIN_STEPS), step(1, 'Read the bill')])
const form = () => stepForms(saved, [LOGIN_USE])

describe('saved steps', () => {
  it('are cut into own steps and whole uses of shared steps, each saying where it starts', () => {
    const steps = numbered([step(1, 'Open'), step(1, 'Pay'), ...from(LOGIN_STEPS), ...from(LOGIN_STEPS), ...from([step(1, 'Log out')], LOGOUT_ID)])
    expect(blocksOf(steps, [LOGIN_USE]).map((block) => [block.start, block.steps.length, block.shared?.name ?? null])).toEqual([
      [0, 2, null], [2, 2, 'Log in'], [4, 2, 'Log in'], [6, 1, UNNAMED],
    ])
  })

  it('of two versions of the same shared steps are two uses', () => {
    const blocks = blocksOf([...from(LOGIN_STEPS), ...from(LONGER_STEPS, LOGIN_ID, 3)], [LOGIN_USE, { ...LOGIN_USE, version: 3, step_count: 3 }])
    expect(blocks.map((block) => [block.shared?.version, block.steps.length])).toEqual([[1, 2], [3, 3]])
  })

  it('without names still stand together', () => {
    expect(blocksOf(from(LONGER_STEPS), null).map((block) => block.steps.length)).toEqual([3])
    expect(blocksOf([...from(LOGIN_STEPS), ...from(LONGER_STEPS, LOGIN_ID, 3)], null).map((block) => block.steps.length)).toEqual([2, 3])
    expect(blocksOf(null, null)).toEqual([])
  })
})

describe('the form', () => {
  it('sends back what it was given, with the shared steps named', () => {
    expect(stepsBody(form())).toEqual(saved)
    expect(sameSteps(form(), form())).toBe(true)
    expect(uses(form())).toEqual([null, 1, 1, null])
  })

  it('leaves out a step without an action and numbers the others from 1', () => {
    expect(stepsBody([{ action: '  ', expected_result: 'x' }, { action: ' Pay ', expected_result: ' Done ' }])).toEqual([step(1, 'Pay', 'Done')])
  })

  it('is another one when a step is linked, unlinked or typed over', () => {
    const [, login] = rowBlocks(form())
    expect(sameSteps(form(), unlinkShared(form(), 0))).toBe(true)
    const steps = form()
    expect(sameSteps(steps, unlinkShared(steps, useOf(steps)))).toBe(false)
    expect(sameSteps(steps, updateStep(steps, 0, 'action', 'Pay '))).toBe(false)
    expect(login.steps).toHaveLength(2)
  })
})

describe('the buttons', () => {
  it('move a step past shared steps, and shared steps as one', () => {
    const steps = form()
    expect(actions(moveStep(steps, 0, 1))).toEqual(['Open the sign-in page', 'Sign in', 'Pay', 'Open the sign-in page', 'Sign in', 'Read the bill'])
    expect(actions(moveStep(steps, 4, 1))).toEqual(['Pay', 'Open the sign-in page', 'Sign in', 'Read the bill', 'Open the sign-in page', 'Sign in'])
    expect(moveStep(steps, 0, -1)).toBe(steps)
    expect(moveStep(steps, 5, 1)).toBe(steps)
  })

  it('remove a step alone and one use of shared steps whole', () => {
    expect(actions(removeStep(form(), 0))).toEqual([...actions(LOGIN_STEPS), ...actions(LOGIN_STEPS), 'Read the bill'])
    expect(actions(removeStep(form(), 2))).toEqual(['Pay', ...actions(LOGIN_STEPS), 'Read the bill'])
  })

  it('put shared steps at the end, in place of empty steps there', () => {
    const started = addShared(addStep(addStep([])), LOGIN_NOW)
    expect(stepsBody(started)).toEqual(from(LONGER_STEPS, LOGIN_ID, 3))
    const typed = updateStep(addStep([]), 0, 'expected_result', 'It is paid')
    expect(addShared(typed, LOGIN_NOW)).toHaveLength(4)
    expect(addShared(form(), LOGIN_NOW)).toHaveLength(9)
    expect(uses(addShared(started, LOGIN_NOW))).toEqual([3, 3])
  })

  it('take one use to the newest version and leave the other', () => {
    const steps = form()
    const now = updateShared(steps, useOf(steps), LOGIN_NOW)
    expect(uses(now)).toEqual([null, 3, 1, null])
    expect(actions(now)).toEqual(['Pay', ...actions(LONGER_STEPS), ...actions(LOGIN_STEPS), 'Read the bill'])
    expect(now[1].shared?.current_version).toBe(3)
  })

  it('unlink one use: the same text, as own steps', () => {
    const steps = form()
    const now = unlinkShared(steps, useOf(steps))
    expect(actions(now)).toEqual(actions(steps))
    expect(uses(now)).toEqual([null, null, null, 1, null])
    expect(stepsBody(now)[1]).toEqual(step(2, 'Open the sign-in page', 'The form is shown'))
  })
})
