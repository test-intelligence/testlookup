/** TM-6 L5: what a template fills into the New Test Case form, and what the form sends. */
import { describe, expect, it } from 'vitest'
import { ALL_FIELDS, API_CHECK, EMPTY_TEMPLATE, caseTemplate } from '@/test/caseFieldFixtures'
import { LOGIN_STEPS, LOGIN_USE, from } from '@/test/sharedStepsFixtures'
import { applyTemplate, createBody, emptyDraft, type CreateCaseDraft } from './caseCreateModel'
import { unlinkShared } from './stepsModel'

const blankStep = { key: 1, action: '', expected_result: '' }
/** Rows without their React keys. */
const plain = (draft: CreateCaseDraft) => ({ ...draft, steps: draft.steps.map(({ key: _key, ...step }) => step) })

describe('a template', () => {
  it('fills in the empty form, and leaves it empty again when it is taken back', () => {
    const start = emptyDraft('folder-1')
    const filled = applyTemplate(start, null, API_CHECK, ALL_FIELDS)
    expect(plain(filled)).toEqual({
      ...start, testType: 'integration', priority: 'high', preconditions: 'The service is up', tags: 'api, smoke',
      steps: [{ action: 'Send the request', expected_result: '200' }, { action: 'Read the body', expected_result: '' }],
      customFields: { browser: 'Chrome', price: '5' },
    })
    expect(plain(applyTemplate(filled, API_CHECK, null, ALL_FIELDS))).toEqual(plain(start))
  })

  it('keeps everything the reader typed, field by field', () => {
    const typed = {
      ...emptyDraft(), title: 'Mine', priority: 'low', tags: 'mine', steps: [{ ...blankStep, action: 'My step' }],
      customFields: { browser: 'Safari', platforms: [] },
    }
    const filled = applyTemplate(typed, null, API_CHECK, ALL_FIELDS)
    expect(filled).toMatchObject({ title: 'Mine', priority: 'low', tags: 'mine', steps: typed.steps, testType: 'integration', preconditions: 'The service is up' })
    expect(filled.customFields).toEqual({ browser: 'Safari', price: '5' })
  })

  it('another one replaces what the first filled in, and nothing that was changed since', () => {
    const first = applyTemplate(emptyDraft(), null, API_CHECK, ALL_FIELDS)
    const changed = { ...first, preconditions: 'Mine', customFields: { ...first.customFields, price: '9' } }
    const other = caseTemplate('Other', { test_type: 'smoke', custom_fields: { platforms: ['Web'], price: 1 } })
    expect(plain(applyTemplate(changed, API_CHECK, other, ALL_FIELDS))).toEqual({
      ...plain(emptyDraft()), testType: 'smoke', preconditions: 'Mine', customFields: { platforms: ['Web'], price: '9' },
    })
  })

  it('brings its shared steps with their name and version', () => {
    const template = caseTemplate('Payment', { steps: from(LOGIN_STEPS), shared_steps: [LOGIN_USE] })
    const filled = applyTemplate(emptyDraft(), null, template, ALL_FIELDS)
    expect(filled.steps.map((one) => [one.shared?.name, one.shared?.version, one.shared?.current_version])).toEqual([['Log in', 1, 3], ['Log in', 1, 3]])
    expect(createBody('project-1', filled, ALL_FIELDS).steps).toEqual(from(LOGIN_STEPS))
    // The same text as the test case's own is a change of the reader's: another template leaves it.
    const own = { ...filled, steps: unlinkShared(filled.steps, filled.steps[0].shared?.use ?? -1) }
    expect(applyTemplate(own, template, null, ALL_FIELDS).steps).toBe(own.steps)
  })

  it('without content it fills in nothing, and a field the reader emptied stays empty', () => {
    expect(plain(applyTemplate(emptyDraft(), null, EMPTY_TEMPLATE, ALL_FIELDS))).toEqual(plain(emptyDraft()))
    const first = applyTemplate(emptyDraft(), null, API_CHECK, ALL_FIELDS)
    const emptied = { ...first, preconditions: '', customFields: { ...first.customFields, browser: '' } }
    const again = applyTemplate(emptied, API_CHECK, caseTemplate('Other', { preconditions: 'B', custom_fields: { browser: 'Firefox' } }), ALL_FIELDS)
    expect(again.preconditions).toBe('')
    expect(again.customFields.browser).toBe('')
  })
})

describe('createBody', () => {
  it('sends the least when only a title was typed', () => {
    const body = createBody('project-1', { ...emptyDraft(), title: '  Pay by card ' }, ALL_FIELDS)
    expect(JSON.parse(JSON.stringify(body))).toEqual({
      project_id: 'project-1', title: 'Pay by card', test_type: 'functional', priority: 'medium', steps: [], severity: 'medium',
      is_automated: false, automation_status: 'not_automated',
    })
  })

  it('sends tags, the fields with a value, and the steps that have an action', () => {
    const body = createBody('project-1', {
      ...emptyDraft(), title: 'Pay', tags: 'smoke, , pay,smoke', estimatedDuration: '2.6', customFields: { browser: 'Chrome', price: '1.5', notes: '' },
      steps: [{ ...blankStep, expected_result: 'lost' }, { key: 2, action: 'Pay', expected_result: '' }],
    }, ALL_FIELDS)
    expect(body).toMatchObject({
      tags: ['smoke', 'pay'], custom_fields: { browser: 'Chrome', price: 1.5 }, estimated_duration_minutes: 3,
      steps: [{ step_number: 1, action: 'Pay', expected_result: '' }],
    })
  })

  it('sends what the case is called in another system, and nothing for a blank one', () => {
    const sent = (externalRef: string) => createBody('project-1', { ...emptyDraft(), title: 'Pay', externalRef }, []).external_ref
    expect([sent(' testrail:C1234 '), sent('  '), sent('')]).toEqual(['testrail:C1234', undefined, undefined])
  })
})
