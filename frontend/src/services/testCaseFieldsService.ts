/**
 * TM-6 L3 and L5 — a project's own test case fields and its test case
 * templates.
 *
 * A module of its own, as the folders' is: `testManagementService` is mocked
 * by hand in many test files. Every write opts out of the global error toast:
 * the form says the server's sentence where it is.
 */
import type {
  CaseField,
  CaseFieldCreate,
  CaseFieldDeleted,
  CaseFieldList,
  CaseFieldUpdate,
  CaseTemplate,
  CaseTemplateContent,
  CaseTemplateList,
} from '@/types/test-library'
import { deleteData, getData, patchData, postData, putData } from './http'

const QUIET = { suppressToast: true } as const

export const testCaseFieldsService = {
  /** `usage`: also how many test cases have a value of each field. */
  list: (projectId: string, usage = false) =>
    getData<CaseFieldList>('/api/v1/test-management/case-fields', {
      params: { project_id: projectId, ...(usage ? { usage: true } : {}) },
    }),

  create: (projectId: string, field: CaseFieldCreate) =>
    postData<CaseField>('/api/v1/test-management/case-fields', { project_id: projectId, ...field }, QUIET),

  update: (fieldId: string, change: CaseFieldUpdate) =>
    patchData<CaseField>(`/api/v1/test-management/case-fields/${encodeURIComponent(fieldId)}`, change, QUIET),

  remove: (fieldId: string) =>
    deleteData<CaseFieldDeleted>(`/api/v1/test-management/case-fields/${encodeURIComponent(fieldId)}`, QUIET),

  /** Every field in use, once, in the order the forms are to show them. */
  reorder: (projectId: string, fieldIds: string[]) =>
    putData<CaseFieldList>('/api/v1/test-management/case-fields/order', { project_id: projectId, field_ids: fieldIds }, QUIET),

  listTemplates: (projectId: string) =>
    getData<CaseTemplateList>('/api/v1/test-management/case-templates', { params: { project_id: projectId } }),

  createTemplate: (projectId: string, template: CaseTemplateContent) =>
    postData<CaseTemplate>('/api/v1/test-management/case-templates', { project_id: projectId, ...template }, QUIET),

  updateTemplate: (templateId: string, change: Partial<CaseTemplateContent>) =>
    patchData<CaseTemplate>(`/api/v1/test-management/case-templates/${encodeURIComponent(templateId)}`, change, QUIET),

  removeTemplate: (templateId: string) =>
    deleteData<void>(`/api/v1/test-management/case-templates/${encodeURIComponent(templateId)}`, QUIET),
}
