/**
 * TM-1 I4 — the import's **Map columns and values** step: every column of the
 * file with what it is imported as, and its different priorities and types
 * with what each means here. It opens by itself when the file has no Title
 * column or has a priority or a type TestLookup does not know; the import
 * section holds the mapping and checks the file again with it.
 *
 * Every name and value of the file is React TEXT.
 */
import { useId, useState } from 'react'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import type { ImportMapping, ImportMappingReport } from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'
import {
  CHANGED_TEXT,
  CHECK_AGAIN_LABEL,
  CLEAR_LABEL,
  EMPTY_MAPPING,
  HIDE_LABEL,
  MAP_TEXT,
  MAP_TITLE,
  SHOW_ALL_LABEL,
  SHOW_FEWER_LABEL,
  TITLE_MISSING_TEXT,
  columnRows,
  hasTitle,
  isEmptyMapping,
  valueRows,
  withColumn,
  withValue,
  type MatchOption,
} from './importMappingModel'
import SaveMapping, { type SaveMappingProps } from './SaveMapping'

export interface ImportMappingStepProps extends Omit<SaveMappingProps, 'mapping'> {
  report: ImportMappingReport
  draft: ImportMapping
  /** The draft differs from what the file was checked with. */
  unsent: boolean
  onChange: (next: ImportMapping) => void
  onCheck: () => void
  onHide: () => void
}

function Choice({ label, value, options, disabled, onChange }: {
  label: string
  value: string
  options: MatchOption[]
  disabled: boolean
  onChange: (next: string) => void
}) {
  return (
    <select
      aria-label={label} className="input w-full !py-1 text-xs" value={value} disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
    </select>
  )
}

const BOX = 'max-h-80 overflow-y-auto rounded-md border border-[var(--color-border)]'
const NAME = 'min-w-0 [overflow-wrap:anywhere]'

export default function ImportMappingStep({ report, draft, unsent, busy, onChange, onCheck, onHide, ...save }: ImportMappingStepProps) {
  const headingId = useId()
  const [all, setAll] = useState(false)
  const columns = columnRows(report, draft)
  const values = valueRows(report, draft)
  const shownColumns = all ? columns : columns.filter((row) => row.attention)
  const shownValues = all ? values : values.filter((row) => row.attention)
  const more = shownColumns.length + shownValues.length < columns.length + values.length

  return (
    <section aria-labelledby={headingId} data-import-mapping="" className="space-y-3 rounded-md border border-[var(--color-border)] p-3">
      <div>
        <h3 id={headingId} className="m-0 text-sm font-semibold text-[var(--color-text)]">{MAP_TITLE}</h3>
        <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)]">{MAP_TEXT}</p>
        {!hasTitle(report) && !unsent && (
          <p className="m-0 mt-1 text-sm text-[var(--color-text)]" data-import-mapping-title="">{TITLE_MISSING_TEXT}</p>
        )}
      </div>
      <div className="grid grid-cols-2 items-start gap-4">
        {shownColumns.length > 0 && (
          <div className={BOX}>
            <Table density="dense" className="table-fixed">
              <thead><tr><Th>Column in the file</Th><Th>Imported as</Th></tr></thead>
              <tbody>
                {shownColumns.map((row) => (
                  <Tr key={row.name} interactive={false} data-import-column={row.name}>
                    <Td className={NAME}>{row.name}</Td>
                    <Td>
                      <Choice
                        label={`Import the column ${row.name} as`} value={row.choice} options={row.options} disabled={busy}
                        onChange={(next) => onChange(withColumn(draft, row.name, next))}
                      />
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </div>
        )}
        {shownValues.length > 0 && (
          <div className={BOX}>
            <Table density="dense" className="table-fixed">
              <thead><tr><Th>Value in the file</Th><Th numeric className="w-20">Rows</Th><Th>Imported as</Th></tr></thead>
              <tbody>
                {shownValues.map((row) => (
                  <Tr key={`${row.column}:${row.value}`} interactive={false} data-import-value={`${row.column}:${row.value}`}>
                    <Td className={NAME}>
                      <span className="text-[var(--color-text-muted)]">{row.column}:</span> {row.value}
                    </Td>
                    <Td numeric>{formatNumber(row.rows)}</Td>
                    <Td>
                      <Choice
                        label={`Import the ${row.column.toLowerCase()} ${row.value} as`} value={row.choice} options={row.options} disabled={busy}
                        onChange={(next) => onChange(withValue(draft, row.column, row.value, next))}
                      />
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </div>
        )}
      </div>
      {(all || more) && (
        <button type="button" className="btn-ghost btn-sm !px-0" onClick={() => setAll((was) => !was)}>
          {all ? SHOW_FEWER_LABEL : SHOW_ALL_LABEL}
        </button>
      )}
      {/* No `m-0`: it would cancel the section's gap below the line. */}
      {unsent && <p className="mx-0 text-sm text-[var(--color-text)]" data-import-mapping-changed="">{CHANGED_TEXT}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" data-import-check-again="" className="btn-primary btn-sm" disabled={busy || !unsent} onClick={onCheck}>
          {CHECK_AGAIN_LABEL}
        </button>
        {!isEmptyMapping(draft) && (
          <button type="button" className="btn-ghost btn-sm" disabled={busy} onClick={() => onChange(EMPTY_MAPPING)}>{CLEAR_LABEL}</button>
        )}
        {hasTitle(report) && !unsent && (
          <button type="button" className="btn-ghost btn-sm" disabled={busy} onClick={onHide}>{HIDE_LABEL}</button>
        )}
      </div>
      <SaveMapping mapping={draft} busy={busy} {...save} />
    </section>
  )
}
