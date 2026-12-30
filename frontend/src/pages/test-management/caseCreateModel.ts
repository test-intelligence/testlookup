/**
 * The New Test Case form's model: what it holds, what a template fills in, and
 * what is sent. Pure: no React, no request.
 *
 * A template (TM-6 L5) fills in only what is still as the form, or the template
 * chosen before it, left it. What the reader typed stays.
 */
import type { CaseField, CaseTemplate, TestCaseFile } from '@/types/test-library'
import type { ManagedTestCase } from '@/types/test-management'
import { parseTags } from './caseEditModel'
import { usableDrafts, valuesFrom, type FieldDraft, type FieldDrafts } from './customFieldModel'
import { addStep, sameSteps, stepForms, stepsBody, type StepForm } from './stepsModel'

export interface CreateCaseDraft {
  title: string
  testType: string
  priority: string
  assigneeId: string
  featureArea: string
  suiteName: string
  /** TM-2 E1: the case in another system. */
  externalRef: string
  folderId: string
  objective: string
  preconditions: string
  steps: StepForm[]
  expectedResult: string
  testData: string
  estimatedDuration: string
  /** Comma-separated as typed. */
  tags: string
  customFields: FieldDrafts
  /** TM-6 L4 */
  files: TestCaseFile[]
}

export const DEFAULT_TYPE = 'functional'
export const DEFAULT_PRIORITY = 'medium'
export const CREATE_FAILED = 'Failed to create test case'

const FILLED = ['testType', 'priority', 'preconditions', 'steps', 'expectedResult', 'tags'] as const

/** What the form holds for a template; without one, what an empty form holds. */
function filledIn(template: CaseTemplate | null, fields: readonly CaseField[]): Pick<CreateCaseDraft, (typeof FILLED)[number] | 'customFields'> {
  const steps = stepForms(template?.steps, template?.shared_steps)
  return {
    testType: template?.test_type || DEFAULT_TYPE,
    priority: template?.priority || DEFAULT_PRIORITY,
    preconditions: template?.preconditions ?? '',
    steps: steps.length ? steps : addStep([]),
    expectedResult: template?.expected_result ?? '',
    tags: (template?.tags ?? []).join(', '),
    customFields: usableDrafts(fields, template?.custom_fields),
  }
}

export function emptyDraft(folderId = ''): CreateCaseDraft {
  return {
    title: '', assigneeId: '', featureArea: '', suiteName: '', externalRef: '', folderId, objective: '', testData: '', estimatedDuration: '', files: [],
    ...filledIn(null, []),
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? '') === JSON.stringify(b ?? '')

export function applyTemplate(
  draft: CreateCaseDraft, from: CaseTemplate | null, to: CaseTemplate | null, fields: readonly CaseField[],
): CreateCaseDraft {
  const was = filledIn(from, fields)
  const now = filledIn(to, fields)
  const next: CreateCaseDraft = { ...draft, customFields: { ...draft.customFields } }
  for (const key of FILLED) {
    if (key === 'steps' ? sameSteps(draft.steps, was.steps) : same(draft[key], was[key])) Object.assign(next, { [key]: now[key] })
  }
  const blank = (value: FieldDraft | undefined) => (Array.isArray(value) && value.length === 0 ? '' : value)
  for (const { key } of fields) {
    if (!same(blank(draft.customFields[key]), was.customFields[key])) continue
    if (now.customFields[key] === undefined) delete next.customFields[key]
    else next.customFields[key] = now.customFields[key]
  }
  return next
}

/** What is sent: nothing empty, the steps that have an action numbered from 1. */
export function createBody(projectId: string, draft: CreateCaseDraft, fields: readonly CaseField[]): Partial<ManagedTestCase> {
  const tags = parseTags(draft.tags)
  const values = valuesFrom(fields, draft.customFields)
  return {
    project_id: projectId,
    title: draft.title.trim(),
    test_type: draft.testType,
    priority: draft.priority,
    assignee_id: draft.assigneeId || undefined,
    feature_area: draft.featureArea || undefined,
    suite_name: draft.suiteName || undefined,
    external_ref: draft.externalRef.trim() || undefined,
    folder_id: draft.folderId || undefined,
    objective: draft.objective || undefined,
    preconditions: draft.preconditions || undefined,
    steps: stepsBody(draft.steps),
    expected_result: draft.expectedResult || undefined,
    test_data: draft.testData || undefined,
    tags: tags.length ? tags : undefined,
    custom_fields: Object.keys(values).length ? values : undefined,
    file_ids: draft.files.length ? draft.files.map((file) => file.id) : undefined,
    estimated_duration_minutes: draft.estimatedDuration ? Math.max(1, Math.round(Number(draft.estimatedDuration))) : undefined,
    severity: 'medium',
    is_automated: false,
    automation_status: 'not_automated',
  }
}
