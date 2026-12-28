/**
 * Filter the case list, or what a baseline takes, by the project's own fields
 * (TM-6 L3): choose a field, give a value, add it. Several values of one field
 * are alternatives; different fields all have to match. What is set shows as
 * chips (`FieldFilterChips`), which take a filter off again.
 */
import { useId, useState } from 'react'
import type { CaseField } from '@/types/test-library'
import type { FieldPerson } from './CustomFieldInput'
import {
  FIELD_FILTER_MAX,
  FIELD_FILTER_VALUE_MAX,
  NO_VALUE_LABEL,
  fieldFilter,
  fieldFilterText,
  isChoice,
  rangeValue,
  usableFieldFilters,
} from './customFieldModel'

const CONTROL = 'input w-auto max-w-[16rem] py-1.5 text-xs'
/** The select's value for "No value": no option can hold a semicolon. */
const NONE = ';none'

export default function CustomFieldFilter({ fields, people, filters, onChange }: {
  fields: readonly CaseField[]
  people: readonly FieldPerson[]
  filters: readonly string[]
  onChange: (next: string[]) => void
}) {
  const id = useId()
  const [key, setKey] = useState('')
  const [value, setValue] = useState('')
  const [to, setTo] = useState('')
  const field = fields.find((one) => one.key === key)
  const listed = field && (isChoice(field.type) || field.type === 'user')
  const range = field && (field.type === 'number' || field.type === 'date')
  const written = field ? fieldFilter(field, range ? rangeValue(value, to) : value === NONE ? '' : value) : ''
  const given = Boolean(field && (value.trim() || (range && to.trim())))
  const full = filters.length >= FIELD_FILTER_MAX
  const valid = Boolean(field) && usableFieldFilters(fields, [written]).length === 1

  const add = (text: string) => {
    if (!filters.includes(text)) onChange([...filters, text])
    setValue('')
    setTo('')
  }

  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter by custom field" data-field-filter="">
      <label htmlFor={`${id}-field`} className="text-xs text-[var(--color-text-muted)]">Field</label>
      <select id={`${id}-field`} className={CONTROL} value={field?.key ?? ''} onChange={(event) => { setKey(event.target.value); setValue(''); setTo('') }}>
        <option value="">Choose a field…</option>
        {fields.map((one) => <option key={one.key} value={one.key}>{one.name}</option>)}
      </select>
      {field && listed && (
        <select aria-label={`${field.name} is`} className={CONTROL} value={value} onChange={(event) => setValue(event.target.value)}>
          <option value="">Choose a value…</option>
          {(field.type === 'user' ? people : field.options.map((option) => ({ id: option, name: option }))).map((option) => (
            <option key={option.id} value={option.id}>{option.name}</option>
          ))}
          <option value={NONE}>{NO_VALUE_LABEL}</option>
        </select>
      )}
      {field && field.type === 'text' && (
        <input
          type="text" aria-label={`${field.name} contains`} placeholder="Contains…" className={CONTROL} maxLength={FIELD_FILTER_VALUE_MAX}
          value={value} onChange={(event) => setValue(event.target.value)}
        />
      )}
      {field && range && (
        <>
          <input
            type={field.type === 'date' ? 'date' : 'text'} inputMode={field.type === 'number' ? 'decimal' : undefined} aria-label={`${field.name} from`}
            placeholder="From" className={`${CONTROL} ${field.type === 'number' ? 'w-24' : ''}`} value={value} onChange={(event) => setValue(event.target.value)}
          />
          <span className="text-xs text-[var(--color-text-muted)]">to</span>
          <input
            type={field.type === 'date' ? 'date' : 'text'} inputMode={field.type === 'number' ? 'decimal' : undefined} aria-label={`${field.name} to`}
            placeholder="To" className={`${CONTROL} ${field.type === 'number' ? 'w-24' : ''}`} value={to} onChange={(event) => setTo(event.target.value)}
          />
        </>
      )}
      {field && (
        <>
          <button type="button" className="btn-secondary btn-sm" disabled={!given || !valid || full} onClick={() => add(written)}>
            Add filter
          </button>
          {!listed && (
            <button type="button" className="btn-ghost btn-sm" disabled={full} onClick={() => add(fieldFilter(field, ''))}>
              {NO_VALUE_LABEL}
            </button>
          )}
        </>
      )}
      {full && <span className="text-xs text-[var(--color-text-muted)]">At most {FIELD_FILTER_MAX} at a time.</span>}
    </div>
  )
}

/** The filters that are set, each with a button that takes it off. */
export function FieldFilterChips({ fields, people, filters, onChange }: {
  fields: readonly CaseField[]
  people: readonly FieldPerson[]
  filters: readonly string[]
  onChange: (next: string[]) => void
}) {
  return filters.map((text) => {
    const words = fieldFilterText(fields, text, (id) => people.find((person) => person.id === id)?.name)
    return (
      <span key={text} className="inline-flex items-center gap-1 rounded-full border border-[var(--color-border)] px-2 py-0.5 text-xs text-[var(--color-text)]" data-field-chip="">
        <span className="max-w-[36ch] truncate" title={words}>{words}</span>
        <button
          type="button" className="text-[var(--color-text-muted)] hover:text-[var(--color-text)]" aria-label={`Remove the filter ${words}`}
          onClick={() => onChange(filters.filter((one) => one !== text))}
        >
          ×
        </button>
      </span>
    )
  })
}
