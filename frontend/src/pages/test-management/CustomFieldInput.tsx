/**
 * One control for a project's own test case field (TM-6 L3), by its type. Used
 * where a case is written: the create and edit forms, a template and the bulk
 * bar. It holds the raw value (`customFieldModel`), never a parsed one.
 */
import type { ProjectPerson } from '@/hooks/useProjectPeople'
import type { CaseField } from '@/types/test-library'
import { NO_VALUE_LABEL, listOf, type FieldDraft } from './customFieldModel'

/** Who a Person field can name: the project's members. */
export type FieldPerson = ProjectPerson

export interface CustomFieldInputProps {
  field: CaseField
  value: FieldDraft | undefined
  onChange: (value: FieldDraft) => void
  people: readonly FieldPerson[]
  /** What a choice offers: the field's options, with one the case has that is gone from the list. */
  options?: readonly string[]
  /** The name of the person the case has, when they are not among `people`. */
  personOutside?: string
  id?: string
  'aria-label'?: string
  className?: string
  disabled?: boolean
  /** In a bar of controls: one line for a text. */
  oneLine?: boolean
  /** The empty choice's words. */
  emptyLabel?: string
}

export default function CustomFieldInput({
  field, value, onChange, people, options = field.options, personOutside, id, 'aria-label': label,
  className = 'input w-full', disabled, oneLine = false, emptyLabel = NO_VALUE_LABEL,
}: CustomFieldInputProps) {
  const text = typeof value === 'string' ? value : ''
  const shared = { id, 'aria-label': label, className, disabled }

  if (field.type === 'multi_choice') {
    const chosen = listOf(value)
    const toggle = (option: string) => (
      onChange(chosen.includes(option) ? chosen.filter((one) => one !== option) : options.filter((one) => one === option || chosen.includes(one)))
    )
    return (
      <div
        id={id}
        role="group"
        aria-label={label ?? field.name}
        className="flex max-h-40 flex-wrap gap-x-4 gap-y-1.5 overflow-y-auto rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2"
      >
        {options.map((option) => (
          <label key={option} className="inline-flex max-w-full items-center gap-1.5 text-sm text-[var(--color-text)]">
            <input
              type="checkbox" checked={chosen.includes(option)} disabled={disabled}
              className="accent-[var(--color-accent)]" onChange={() => toggle(option)}
            />
            <span className="min-w-0 [overflow-wrap:anywhere]">{option}</span>
          </label>
        ))}
      </div>
    )
  }
  if (field.type === 'single_choice') {
    return (
      <select {...shared} value={text} onChange={(event) => onChange(event.target.value)}>
        <option value="">{emptyLabel}</option>
        {options.map((option) => <option key={option} value={option}>{option}</option>)}
      </select>
    )
  }
  if (field.type === 'user') {
    const outside = Boolean(text) && !people.some((person) => person.id === text)
    return (
      <select {...shared} value={text} onChange={(event) => onChange(event.target.value)}>
        <option value="">{emptyLabel}</option>
        {outside && <option value={text}>{personOutside ?? 'Not a member of this project'}</option>}
        {people.map((person) => <option key={person.id} value={person.id}>{person.name}</option>)}
      </select>
    )
  }
  if (field.type === 'date') {
    return <input {...shared} type="date" max="9999-12-31" value={text} onChange={(event) => onChange(event.target.value)} />
  }
  if (field.type === 'number' || oneLine) {
    return (
      <input
        {...shared} type="text" inputMode={field.type === 'number' ? 'decimal' : undefined} maxLength={2000}
        value={text} onChange={(event) => onChange(event.target.value)}
      />
    )
  }
  return (
    <textarea
      {...shared} className={`${className} min-h-9 resize-y`} rows={1} maxLength={2000}
      value={text} onChange={(event) => onChange(event.target.value)}
    />
  )
}
