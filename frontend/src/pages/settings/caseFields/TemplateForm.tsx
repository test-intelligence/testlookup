/** What a new test case can start from: a new template, or a change of one. Only its name is needed. */
import { useId, useState } from 'react'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useProjectPeople } from '@/hooks/useProjectPeople'
import { PRIORITIES, TEST_TYPES } from '@/pages/test-management/caseEditModel'
import CustomFieldInputs from '@/pages/test-management/CustomFieldInputs'
import StepsEditor from '@/pages/test-management/StepsEditor'
import { errorSentence } from '@/services/testCaseEditingService'
import type { CaseField, CaseTemplate } from '@/types/test-library'
import { templateForm, type TemplateForm as Form } from './caseFieldsModel'

const LABEL = 'mb-1 block text-xs font-medium text-[var(--color-text-secondary)]'
const NOT_SET = 'Not set'
const capitalised = (value: string) => value.charAt(0).toUpperCase() + value.slice(1)

export default function TemplateForm({ projectId, template, fields, slot, onSave }: {
  projectId: string
  /** Null: a new template. */
  template: CaseTemplate | null
  /** The project's own fields in use. */
  fields: readonly CaseField[]
  slot: InlineSlot
  onSave: (form: Form) => Promise<void>
}) {
  const id = useId()
  const [form, setForm] = useState(() => templateForm(template, fields))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const people = useProjectPeople(fields.some((field) => field.type === 'user') ? projectId : null)
  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((was) => ({ ...was, [key]: value }))
    setError(null)
  }
  const types = form.testType && !(TEST_TYPES as readonly string[]).includes(form.testType) ? [...TEST_TYPES, form.testType] : TEST_TYPES
  const priorities = form.priority && !(PRIORITIES as readonly string[]).includes(form.priority) ? [...PRIORITIES, form.priority] : PRIORITIES

  const submit = async () => {
    setSaving(true)
    setError(null)
    try {
      await onSave(form)
    } catch (err) {
      setError(errorSentence(err, 'The template could not be saved.'))
    } finally {
      setSaving(false)
    }
  }

  const area = (key: 'preconditions' | 'expectedResult', label: string) => (
    <div>
      <label htmlFor={`${id}-${key}`} className={LABEL}>{label}</label>
      <textarea id={`${id}-${key}`} className="input h-16 w-full resize-y" value={form[key]} onChange={(event) => set(key, event.target.value)} />
    </div>
  )

  return (
    <InlineFormSection
      title={template ? <>Edit {template.name}</> : 'Add template'} headingLevel={3} slot={slot} onClose={slot.close} canClose={!saving}
      busy={saving} testId="case-template-form"
      onSubmit={(event) => { event.preventDefault(); void submit() }}
      footer={(
        <>
          <button type="button" className="btn-secondary btn-sm" disabled={saving} onClick={slot.close}>Cancel</button>
          <button type="submit" className="btn-primary btn-sm" disabled={saving}>{saving ? 'Saving…' : template ? 'Save' : 'Add template'}</button>
        </>
      )}
    >
      <div className="flex flex-col gap-4">
        <div>
          <label htmlFor={`${id}-name`} className={LABEL}>Name</label>
          <input
            id={`${id}-name`} className="input w-full" maxLength={100} placeholder="e.g. API check" value={form.name}
            onChange={(event) => set('name', event.target.value)}
          />
        </div>
        <div>
          <label htmlFor={`${id}-description`} className={LABEL}>Description (optional)</label>
          <input
            id={`${id}-description`} className="input w-full" maxLength={300} placeholder="When to use it" value={form.description}
            onChange={(event) => set('description', event.target.value)}
          />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor={`${id}-type`} className={LABEL}>Test type</label>
            <select id={`${id}-type`} className="input w-full" value={form.testType} onChange={(event) => set('testType', event.target.value)}>
              <option value="">{NOT_SET}</option>
              {types.map((type) => <option key={type} value={type}>{capitalised(type)}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor={`${id}-priority`} className={LABEL}>Priority</label>
            <select id={`${id}-priority`} className="input w-full" value={form.priority} onChange={(event) => set('priority', event.target.value)}>
              <option value="">{NOT_SET}</option>
              {priorities.map((priority) => <option key={priority} value={priority}>{capitalised(priority)}</option>)}
            </select>
          </div>
        </div>
        {area('preconditions', 'Preconditions')}
        <StepsEditor
          projectId={projectId} steps={form.steps} onButton={() => slot.setDirty(true)}
          onChange={(change) => { setForm((was) => ({ ...was, steps: change(was.steps) })); setError(null) }}
        />
        {area('expectedResult', 'Expected result')}
        <div>
          <label htmlFor={`${id}-tags`} className={LABEL}>Tags</label>
          <input
            id={`${id}-tags`} className="input w-full" placeholder="Comma-separated, e.g. smoke, checkout" value={form.tags}
            onChange={(event) => set('tags', event.target.value)}
          />
        </div>
        <CustomFieldInputs
          fields={fields} drafts={form.customFields} people={people} columns={2} markRequired={false}
          onChange={(key, value) => set('customFields', { ...form.customFields, [key]: value })}
        />
        {error && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{error}</p>}
      </div>
    </InlineFormSection>
  )
}
