/** TM-6 L5: what a template fills into the New Test Case form, and what the form sends. */
import { describe, expect, it } from 'vitest'
import { ALL_FIELDS, API_CHECK, EMPTY_TEMPLATE, caseTemplate } from '@/test/caseFieldFixtures'
import { applyTemplate, createBody, emptyDraft } from './caseCreateModel'

const blankStep = { step_number: 1, action: '', expected_result: '' }

describe('a template', () => {
  it('fills in the empty form, and leaves it empty again when it is taken back', () => {
    const start = emptyDraft('folder-1')
    const filled = applyTemplate(start, null, API_CHECK, ALL_FIELDS)
    expect(filled).toEqual({
      ...start, testType: 'integration', priority: 'high', preconditions: 'The service is up', tags: 'api, smoke',
      steps: [{ step_number: 1, action: 'Send the request', expected_result: '200' }, { step_number: 2, action: 'Read the body', expected_result: '' }],
      customFields: { browser: 'Chrome', price: '5' },
    })
    expect(applyTemplate(filled, API_CHECK, null, ALL_FIELDS)).toEqual(start)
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
    expect(applyTemplate(changed, API_CHECK, other, ALL_FIELDS)).toEqual({
      ...emptyDraft(), testType: 'smoke', preconditions: 'Mine', customFields: { platforms: ['Web'], price: '9' },
    })
  })

  it('without content it fills in nothing, and a field the reader emptied stays empty', () => {
    expect(applyTemplate(emptyDraft(), null, EMPTY_TEMPLATE, ALL_FIELDS)).toEqual(emptyDraft())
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
      steps: [{ ...blankStep, expected_result: 'lost' }, { step_number: 2, action: 'Pay', expected_result: '' }],
    }, ALL_FIELDS)
    expect(body).toMatchObject({
      tags: ['smoke', 'pay'], custom_fields: { browser: 'Chrome', price: 1.5 }, estimated_duration_minutes: 3,
      steps: [{ step_number: 1, action: 'Pay', expected_result: '' }],
    })
  })
})
