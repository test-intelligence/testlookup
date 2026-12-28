/** The project's own fields in a form that writes a test case or a template (TM-6 L3), in the project's order. */
import { useId } from 'react'
import type { CaseField, CustomFieldValues } from '@/types/test-library'
import CustomFieldInput, { type FieldPerson } from './CustomFieldInput'
import { FIELDS_LABEL, optionsFor, type FieldDraft, type FieldDrafts } from './customFieldModel'

const LABEL = 'mb-1 block text-xs font-medium text-[var(--color-text-secondary)]'

export default function CustomFieldInputs({
  fields, drafts, onChange, people, stored, storedPeople, columns = 1, markRequired = true, labelClassName = LABEL,
}: {
  fields: readonly CaseField[]
  drafts: FieldDrafts
  onChange: (key: string, value: FieldDraft) => void
  people: readonly FieldPerson[]
  /** What the case has now, for an option or a person that can no longer be chosen. */
  stored?: CustomFieldValues | null
  storedPeople?: Record<string, string> | null
  columns?: 1 | 2
  /** A template never needs a value, so it marks none. */
  markRequired?: boolean
  /** The form's own label style. */
  labelClassName?: string
}) {
  const id = useId()
  if (fields.length === 0) return null
  return (
    <fieldset className="min-w-0" data-custom-fields="">
      <legend className="mb-2 p-0 text-sm font-medium text-[var(--color-text)]">{FIELDS_LABEL}</legend>
      <div className={columns === 2 ? 'grid grid-cols-2 gap-4' : 'space-y-4'}>
        {fields.map((field) => {
          const value = drafts[field.key]
          const label = (
            <>
              {field.name}
              {markRequired && field.required && <span aria-hidden="true"> *</span>}
            </>
          )
          return (
            <div key={field.key} className={`min-w-0 ${columns === 2 && field.type === 'multi_choice' ? 'col-span-2' : ''}`} data-custom-field={field.key}>
              {field.type === 'multi_choice'
                ? <span className={`${labelClassName} [overflow-wrap:anywhere]`}>{label}</span>
                : <label htmlFor={`${id}-${field.key}`} className={`${labelClassName} [overflow-wrap:anywhere]`}>{label}</label>}
              <CustomFieldInput
                id={`${id}-${field.key}`}
                field={field}
                value={value}
                onChange={(next) => onChange(field.key, next)}
                people={people}
                options={optionsFor(field, stored?.[field.key])}
                personOutside={typeof value === 'string' ? storedPeople?.[value] : undefined}
              />
              {field.help_text && <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">{field.help_text}</p>}
            </div>
          )
        })}
      </div>
    </fieldset>
  )
}
