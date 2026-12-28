/** TM-6 L3 / L5: one project's own test case fields and templates for the vitests, as the server answers them. */
import type { CaseField, CaseFieldList, CaseTemplate, CaseTemplateList } from '@/types/test-library'

export const PRIYA = '11111111-1111-4111-8111-111111111111'

export function caseField(key: string, over: Partial<CaseField> = {}): CaseField {
  return {
    id: `field-${key}`, project_id: 'project-1', key, name: key.charAt(0).toUpperCase() + key.slice(1).replace(/_/g, ' '),
    type: 'text', options: [], required: false, help_text: null, position: 0, removed: false, ...over,
  }
}

export const BROWSER = caseField('browser', { type: 'single_choice', options: ['Chrome', 'Firefox', 'Safari'], required: true, cases: 12 })
export const PLATFORMS = caseField('platforms', { type: 'multi_choice', options: ['Web', 'iOS', 'Android'], position: 1, cases: 1 })
export const PRICE = caseField('price', { type: 'number', position: 2, cases: 0, help_text: 'In euros' })
export const DUE = caseField('due', { type: 'date', position: 3, cases: 3 })
export const SIGNED_BY = caseField('signed_by', { type: 'user', position: 4, cases: 0 })
export const NOTES = caseField('notes', { position: 5, cases: 0 })
/** Removed: only the history names it. */
export const OLD_ZONE = caseField('zone', { name: 'Zone', position: 6, removed: true, cases: 2 })

export const ALL_FIELDS: readonly CaseField[] = [BROWSER, PLATFORMS, PRICE, DUE, SIGNED_BY, NOTES]
export const FIELD_LIST: CaseFieldList = { project_id: 'project-1', items: [...ALL_FIELDS, OLD_ZONE], max_fields: 30 }
export const NO_FIELD_LIST: CaseFieldList = { project_id: 'project-1', items: [], max_fields: 30 }

export function caseTemplate(name: string, over: Partial<CaseTemplate> = {}): CaseTemplate {
  return {
    id: `template-${name.toLowerCase().replace(/ /g, '-')}`, project_id: 'project-1', name, description: null, test_type: null, priority: null,
    preconditions: null, steps: null, expected_result: null, tags: null, custom_fields: null,
    created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', ...over,
  }
}

export const API_CHECK = caseTemplate('API check', {
  description: 'One endpoint, one answer', test_type: 'integration', priority: 'high', preconditions: 'The service is up',
  steps: [{ step_number: 1, action: 'Send the request', expected_result: '200' }, { step_number: 2, action: 'Read the body', expected_result: '' }],
  tags: ['api', 'smoke'], custom_fields: { browser: 'Chrome', price: 5 },
})
export const EMPTY_TEMPLATE = caseTemplate('Blank')
export const TEMPLATE_LIST: CaseTemplateList = { project_id: 'project-1', items: [API_CHECK, EMPTY_TEMPLATE], max_templates: 50 }
export const NO_TEMPLATE_LIST: CaseTemplateList = { project_id: 'project-1', items: [], max_templates: 50 }
