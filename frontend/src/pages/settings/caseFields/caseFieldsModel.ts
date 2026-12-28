/**
 * Settings › Test case fields: what its two forms hold and send, and the
 * sentences of its tables. Pure: no React, no request. The rules of a name, an
 * option and a value are the server's; its sentence is shown where they break.
 */
import { addStep, parseTags, updateStep, type StepForm } from '@/pages/test-management/caseEditModel'
import { isChoice, usableDrafts, valuesFrom, type FieldDrafts } from '@/pages/test-management/customFieldModel'
import type {
  CaseField, CaseFieldCreate, CaseFieldType, CaseFieldUpdate, CaseTemplate, CaseTemplateContent,
} from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'

export const PAGE_TITLE = 'Test case fields'
export const PAGE_SUBTITLE = "This project's own test case fields, and the templates a new test case can start from"
export const PROJECT_PROMPT = 'Fields and templates belong to one project. Pick a project to see them.'
export const FLAG_OFF = 'Custom fields and templates are off for this project. An administrator turns them on under Settings › Feature flags.'
export const FIELDS_TITLE = 'Fields'
export const TEMPLATES_TITLE = 'Templates'
export const FIELDS_ERROR = 'The fields could not be loaded.'
export const TEMPLATES_ERROR = 'The templates could not be loaded.'
export const NO_FIELDS = 'No fields yet. A field you add here is in every test case form, in the filters of the Cases tab, and in imports and exports.'
export const NO_TEMPLATES = 'No templates yet. A template fills in a new test case: its type, preconditions, steps, tags and your own fields.'

// ── Fields ───────────────────────────────────────────────────────────────────

export interface FieldForm {
  name: string
  type: CaseFieldType
  /** One per line. */
  options: string
  helpText: string
  required: boolean
}

export function fieldForm(field: CaseField | null): FieldForm {
  return {
    name: field?.name ?? '',
    type: field?.type ?? 'text',
    options: (field?.options ?? []).join('\n'),
    helpText: field?.help_text ?? '',
    required: field?.required ?? false,
  }
}

export function optionLines(text: string): string[] {
  return text.split('\n').map((line) => line.trim()).filter(Boolean)
}

export function fieldCreateBody(form: FieldForm): CaseFieldCreate {
  return {
    name: form.name.trim(),
    type: form.type,
    required: form.required,
    ...(isChoice(form.type) ? { options: optionLines(form.options) } : {}),
    ...(form.helpText.trim() ? { help_text: form.helpText.trim() } : {}),
  }
}

/** Only what differs; the type of a field never changes. */
export function fieldUpdateBody(field: CaseField, form: FieldForm): CaseFieldUpdate {
  const change: CaseFieldUpdate = {}
  const now = fieldCreateBody(form)
  if (now.name !== field.name) change.name = now.name
  if (now.required !== field.required) change.required = now.required
  if (isChoice(field.type) && JSON.stringify(now.options) !== JSON.stringify(field.options)) change.options = now.options
  if ((now.help_text ?? '') !== (field.help_text ?? '')) change.help_text = now.help_text ?? null
  return change
}

const caseCount = (count: number) => `${formatNumber(count)} test case${count === 1 ? '' : 's'}`

export const casesWithValue = (field: CaseField) => (typeof field.cases === 'number' ? formatNumber(field.cases) : '—')

/** What Remove will do, said before it is done. */
export function removeText(field: CaseField): string {
  const count = field.cases ?? 0
  if (count === 0) return 'It leaves the forms, the filters and the exports.'
  const values = count === 1 ? '1 test case keeps its value' : `${caseCount(count)} keep their values`
  return `It leaves the forms, the filters and the exports. ${values}, shown again if you bring the field back.`
}

/** The fields' ids with one of them moved up or down. */
export function movedOrder(fields: readonly CaseField[], id: string, by: -1 | 1): string[] {
  const ids = fields.map((field) => field.id)
  const from = ids.indexOf(id)
  const to = from + by
  if (from < 0 || to < 0 || to >= ids.length) return ids
  const [moved] = ids.splice(from, 1)
  ids.splice(to, 0, moved)
  return ids
}

// ── Templates ────────────────────────────────────────────────────────────────

export interface TemplateForm {
  name: string
  description: string
  /** '' = not set, as every other field. */
  testType: string
  priority: string
  preconditions: string
  steps: StepForm[]
  expectedResult: string
  tags: string
  customFields: FieldDrafts
}

function stepForms(template: CaseTemplate | null): StepForm[] {
  return (template?.steps ?? []).reduce<StepForm[]>((steps, step, index) => (
    updateStep(updateStep(addStep(steps), index, 'action', step.action ?? ''), index, 'expected_result', step.expected_result ?? '')
  ), [])
}

export function templateForm(template: CaseTemplate | null, fields: readonly CaseField[]): TemplateForm {
  return {
    name: template?.name ?? '',
    description: template?.description ?? '',
    testType: template?.test_type ?? '',
    priority: template?.priority ?? '',
    preconditions: template?.preconditions ?? '',
    steps: template ? stepForms(template) : addStep([]),
    expectedResult: template?.expected_result ?? '',
    tags: (template?.tags ?? []).join(', '),
    customFields: usableDrafts(fields, template?.custom_fields),
  }
}

/** The whole template, for a new one and for an edit: what is empty is sent as nothing. */
export function templateBody(form: TemplateForm, fields: readonly CaseField[]): CaseTemplateContent {
  const steps = form.steps.filter((step) => step.action.trim())
  const tags = parseTags(form.tags)
  const values = valuesFrom(fields, form.customFields)
  return {
    name: form.name.trim(),
    description: form.description.trim() || null,
    test_type: form.testType || null,
    priority: form.priority || null,
    preconditions: form.preconditions.trim() || null,
    steps: steps.length ? steps.map((step, index) => ({ step_number: index + 1, action: step.action, expected_result: step.expected_result })) : null,
    expected_result: form.expectedResult.trim() || null,
    tags: tags.length ? tags : null,
    custom_fields: Object.keys(values).length ? values : null,
  }
}

/** What a template fills in, in words: "Test type, 3 steps, Browser"; '' for nothing. */
export function filledInText(template: CaseTemplate, fields: readonly CaseField[]): string {
  const steps = template.steps?.length ?? 0
  const own = fields.filter((field) => template.custom_fields?.[field.key] !== undefined).map((field) => field.name)
  const parts = [
    template.test_type && 'Test type',
    template.priority && 'Priority',
    template.preconditions && 'Preconditions',
    steps > 0 && (steps === 1 ? '1 step' : `${steps} steps`),
    template.expected_result && 'Expected result',
    template.tags?.length && 'Tags',
    ...own,
  ].filter(Boolean) as string[]
  return parts.join(', ')
}
