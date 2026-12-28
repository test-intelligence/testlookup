/** One of a project's own test case fields: a new one, or a change of one (its type stays). */
import { useId, useState } from 'react'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { FIELD_TYPE_OPTIONS, isChoice } from '@/pages/test-management/customFieldModel'
import { errorSentence } from '@/services/testCaseEditingService'
import type { CaseField, CaseFieldType } from '@/types/test-library'
import { fieldForm, type FieldForm as Form } from './caseFieldsModel'

const LABEL = 'mb-1 block text-xs font-medium text-[var(--color-text-secondary)]'
const HINT = 'm-0 mt-1 text-xs text-[var(--color-text-muted)]'

export default function FieldForm({ field, slot, onSave }: {
  /** Null: a new field. */
  field: CaseField | null
  slot: InlineSlot
  onSave: (form: Form) => Promise<void>
}) {
  const id = useId()
  const [form, setForm] = useState(() => fieldForm(field))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((was) => ({ ...was, [key]: value }))
    setError(null)
  }

  const submit = async () => {
    setSaving(true)
    setError(null)
    try {
      await onSave(form)
    } catch (err) {
      setError(errorSentence(err, 'The field could not be saved.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <InlineFormSection
      title={field ? <>Edit {field.name}</> : 'Add field'} headingLevel={3} slot={slot} onClose={slot.close} canClose={!saving} busy={saving}
      testId="case-field-form"
      onSubmit={(event) => { event.preventDefault(); void submit() }}
      footer={(
        <>
          <button type="button" className="btn-secondary btn-sm" disabled={saving} onClick={slot.close}>Cancel</button>
          <button type="submit" className="btn-primary btn-sm" disabled={saving}>{saving ? 'Saving…' : field ? 'Save' : 'Add field'}</button>
        </>
      )}
    >
      <div className="flex flex-col gap-4">
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor={`${id}-name`} className={LABEL}>Name</label>
            <input
              id={`${id}-name`} className="input w-full" maxLength={100} placeholder="e.g. Browser" value={form.name}
              onChange={(event) => set('name', event.target.value)}
            />
          </div>
          <div>
            <label htmlFor={`${id}-type`} className={LABEL}>Type</label>
            <select
              id={`${id}-type`} className="input w-full" value={form.type} disabled={field !== null}
              onChange={(event) => set('type', event.target.value as CaseFieldType)}
            >
              {FIELD_TYPE_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
            {field && <p className={HINT}>The type cannot be changed.</p>}
          </div>
        </div>
        {isChoice(form.type) && (
          <div>
            <label htmlFor={`${id}-options`} className={LABEL}>Options</label>
            <textarea
              id={`${id}-options`} className="input h-28 w-full resize-y" value={form.options} placeholder={'Chrome\nFirefox\nSafari'}
              onChange={(event) => set('options', event.target.value)}
            />
            <p className={HINT}>
              One per line.
              {field && ' A test case keeps an option you take out until its field is edited.'}
            </p>
          </div>
        )}
        <div>
          <label htmlFor={`${id}-help`} className={LABEL}>Help text (optional)</label>
          <input
            id={`${id}-help`} className="input w-full" maxLength={300} placeholder="Shown under the field in the forms" value={form.helpText}
            onChange={(event) => set('helpText', event.target.value)}
          />
        </div>
        <div>
          <label className="inline-flex items-center gap-2 text-sm text-[var(--color-text)]">
            <input
              type="checkbox" className="accent-[var(--color-accent)]" checked={form.required}
              onChange={(event) => set('required', event.target.checked)}
            />
            Required
          </label>
          <p className={HINT}>A new or imported test case needs a value. Test cases without one stay as they are.</p>
        </div>
        {error && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{error}</p>}
      </div>
    </InlineFormSection>
  )
}
