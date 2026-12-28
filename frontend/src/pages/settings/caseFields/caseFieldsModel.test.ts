import { describe, expect, it } from 'vitest'
import { ALL_FIELDS } from '@/test/caseFieldFixtures'
import { templateBody, templateForm } from './caseFieldsModel'

describe('a template as it is saved', () => {
  it('leaves out a step without an action and numbers the others from 1', () => {
    const form = templateForm(null, ALL_FIELDS)
    const step = (action: string, expected: string) => ({ ...form.steps[0], action, expected_result: expected })
    const body = templateBody({ ...form, name: ' Smoke ', steps: [step(' ', 'Nothing done'), step('Open', ''), step('Pay', 'Paid')] }, ALL_FIELDS)
    expect(body.name).toBe('Smoke')
    expect(body.steps).toEqual([
      { step_number: 1, action: 'Open', expected_result: '' },
      { step_number: 2, action: 'Pay', expected_result: 'Paid' },
    ])
  })

  it('sends nothing for what was left empty', () => {
    expect(templateBody({ ...templateForm(null, ALL_FIELDS), name: 'Empty' }, ALL_FIELDS)).toEqual({
      name: 'Empty', description: null, test_type: null, priority: null, preconditions: null, steps: null,
      expected_result: null, tags: null, custom_fields: null,
    })
  })
})
