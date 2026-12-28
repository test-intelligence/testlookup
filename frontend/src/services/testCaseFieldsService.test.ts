/** TM-6 L3 / L5: the requests for a project's own fields and templates; every write keeps its refusal for the form. */
import { beforeEach, expect, it, vi } from 'vitest'

const http = vi.hoisted(() => ({ getData: vi.fn(), postData: vi.fn(), patchData: vi.fn(), putData: vi.fn(), deleteData: vi.fn() }))
vi.mock('./http', () => http)

import { testCaseFieldsService } from './testCaseFieldsService'

const FIELDS = '/api/v1/test-management/case-fields'
const TEMPLATES = '/api/v1/test-management/case-templates'
const QUIET = { suppressToast: true }
const template = {
  name: 'API', description: null, test_type: null, priority: null, preconditions: null, steps: null, expected_result: null, tags: null, custom_fields: null,
}

beforeEach(() => vi.clearAllMocks())

it('reads the fields, with their use only when asked, and the templates', () => {
  testCaseFieldsService.list('p-1')
  testCaseFieldsService.list('p-1', true)
  testCaseFieldsService.listTemplates('p-1')
  expect(http.getData.mock.calls).toEqual([
    [FIELDS, { params: { project_id: 'p-1' } }], [FIELDS, { params: { project_id: 'p-1', usage: true } }], [TEMPLATES, { params: { project_id: 'p-1' } }],
  ])
})

it('writes name the project in the body, or the one thing in the address', () => {
  testCaseFieldsService.create('p-1', { name: 'Browser', type: 'text', required: true })
  testCaseFieldsService.createTemplate('p-1', template)
  expect(http.postData.mock.calls).toEqual([
    [FIELDS, { project_id: 'p-1', name: 'Browser', type: 'text', required: true }, QUIET], [TEMPLATES, { project_id: 'p-1', ...template }, QUIET],
  ])
  testCaseFieldsService.update('a/b', { removed: false })
  testCaseFieldsService.updateTemplate('t-1', { name: 'New' })
  expect(http.patchData.mock.calls).toEqual([[`${FIELDS}/a%2Fb`, { removed: false }, QUIET], [`${TEMPLATES}/t-1`, { name: 'New' }, QUIET]])
  testCaseFieldsService.reorder('p-1', ['b', 'a'])
  expect(http.putData.mock.calls).toEqual([[`${FIELDS}/order`, { project_id: 'p-1', field_ids: ['b', 'a'] }, QUIET]])
  testCaseFieldsService.remove('f-1')
  testCaseFieldsService.removeTemplate('t-1')
  expect(http.deleteData.mock.calls).toEqual([[`${FIELDS}/f-1`, QUIET], [`${TEMPLATES}/t-1`, QUIET]])
})
