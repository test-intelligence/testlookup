/**
 * What an import does with each row of its file: the header report, the new
 * folders, the outcome chips and the dense table (W13 TCL-04, TM-1). The
 * direct import holds every row; a background one reads them page by page.
 *
 * Every cell is React TEXT: a title `=HYPERLINK("…")` is shown as those
 * characters; no `href` or `style` is built from a cell.
 */
import { useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { clsx } from 'clsx'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import type { ImportHeaderReport, ImportRowResult } from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'
import {
  OUTCOME_TONE,
  changedFieldsLine,
  duplicateTarget,
  headerReportLines,
  numberedByLine,
  outcomeLabel,
  sourceLine,
  type ImportOutcomeFilter,
  type OutcomeChip,
} from './importCasesModel'
import { toFieldChanges } from './baselinesModel'
import CaseChangeList from './CaseChangeList'
import { statusLabel } from './caseStatusModel'

export interface ImportRowsProps {
  /** `gherkin`: the rows are the scenarios of a feature file (TM-1 I6). */
  format?: string
  /** Several feature files: the rows are numbered over all of them, and each says its file and line. */
  archive?: boolean
  /** TM-1 I5: the tool whose export the file is, as the server named it. It is what says so of a workbook (qTest). */
  tool?: string | null
  headers: ImportHeaderReport | undefined
  /** What the file, or its own columns and words (TM-1 I4), were read as, a line each. */
  mapped?: string[]
  /** Under the unknown columns: the button that opens their mapping. */
  mapping?: ReactNode
  /** "2 new folders: …", or null. */
  newFolders: string | null
  chips: OutcomeChip[]
  filter: ImportOutcomeFilter
  onFilter: (next: ImportOutcomeFilter) => void
  rows: readonly ImportRowResult[]
  onOpenCase: (caseId: string) => void
  /** Under the table: the next page's button, or why there are no rows. */
  after?: ReactNode
}

const LINK_BUTTON = 'text-left text-[var(--color-accent-ink)] hover:underline [overflow-wrap:anywhere]'
const CHIP =
  'inline-flex items-center gap-1 rounded-full border border-[var(--color-border)] px-2.5 py-0.5 text-xs text-[var(--color-text-secondary)] ' +
  'hover:bg-[var(--color-bg-hover)] aria-pressed:border-[var(--color-accent)] aria-pressed:bg-[var(--color-accent-bg-soft)] aria-pressed:text-[var(--color-accent-ink)]'
const PILL = 'inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium'

/** "Changes: Title, Steps", which opens to the old and the new value of each. */
function RowChanges({ row, line }: { row: ImportRowResult; line: string }) {
  const [open, setOpen] = useState(false)
  if (!row.changes?.length) return <>{line}</>
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <>
      <button
        type="button" aria-expanded={open} data-import-changes-toggle=""
        className="inline-flex items-start gap-1 text-left hover:text-[var(--color-text)]"
        onClick={() => setOpen((was) => !was)}
      >
        <Chevron aria-hidden="true" className="mt-0.5 h-3 w-3 shrink-0" />
        {line}
      </button>
      {open && (
        <div className="mt-1 border-l border-[var(--color-border)] pl-2">
          <CaseChangeList changes={toFieldChanges(row.changes)} testId={`import-changes-${row.row}`} />
        </div>
      )}
    </>
  )
}

function WhatHappens({ row, format, archive }: { row: ImportRowResult; format?: string; archive?: boolean }) {
  const target = duplicateTarget(row.duplicate_of, format, archive)
  const reasons = row.reasons ?? []
  const warnings = row.warnings ?? []
  const changes = row.outcome === 'update' || row.outcome === 'updated' ? changedFieldsLine(row.changed_fields) : null
  // An update says its status among its changes.
  const status = (row.outcome === 'create' || row.outcome === 'created') && row.new_status ? statusLabel(row.new_status) : null
  if (!reasons.length && !warnings.length && !target && !changes && !status) return <span className="text-[var(--color-text-faint)]">—</span>
  return (
    <ul className="m-0 list-none space-y-0.5 p-0 text-xs [overflow-wrap:anywhere]">
      {changes && (
        <li data-import-changes="" className="text-[var(--color-text-secondary)]"><RowChanges row={row} line={changes} /></li>
      )}
      {status && <li data-import-status="" className="text-[var(--color-text-secondary)]">Status: {status}</li>}
      {reasons.map((reason, i) => (
        <li key={`r${i}`} data-import-reason="" className="text-[var(--ui-danger-ink)]">{reason}</li>
      ))}
      {target && (
        <li data-import-duplicate-of="" className="text-[var(--color-text-secondary)]">Duplicate of {target}</li>
      )}
      {warnings.map((warning, i) => (
        <li key={`w${i}`} data-import-warning="" className="text-[var(--color-text-muted)]">{warning}</li>
      ))}
    </ul>
  )
}

export default function ImportRows({ format, archive = false, tool, headers, mapped = [], mapping, newFolders, chips, filter, onFilter, rows, onOpenCase, after }: ImportRowsProps) {
  const headerLines = headerReportLines(headers, format, tool)
  return (
    <>
      {(headerLines.ignored || headerLines.unknown || mapped.length > 0) && (
        <div className="space-y-0.5 text-xs text-[var(--color-text-muted)]" data-import-headers="">
          {mapped.map((line) => <p key={line} className="m-0 [overflow-wrap:anywhere]">{line}</p>)}
          {headerLines.ignored && <p className="m-0 [overflow-wrap:anywhere]">{headerLines.ignored}</p>}
          {headerLines.unknown && <p className="m-0 [overflow-wrap:anywhere]">{headerLines.unknown}</p>}
        </div>
      )}
      {mapping}
      {newFolders && (
        <p className="m-0 text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]" data-import-folders="">{newFolders}</p>
      )}
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Show rows">
        {chips.map((chip) => (
          <button
            key={chip.id}
            type="button"
            data-import-chip={chip.id}
            aria-pressed={filter === chip.id}
            className={CHIP}
            onClick={() => onFilter(chip.id)}
          >
            {chip.label}{' '}
            <span className="tabular-nums">{formatNumber(chip.count)}</span>
          </button>
        ))}
      </div>
      <div className="max-h-[28rem] overflow-y-auto rounded-md border border-[var(--color-border)]">
        <Table density="dense" className="table-fixed">
          <thead>
            <tr>
              <Th numeric className="w-14">{numberedByLine(format, archive) ? 'Line' : 'Row'}</Th>
              <Th>Title</Th>
              <Th className="w-24">Outcome</Th>
              <Th>What happens</Th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <Tr key={row.row} interactive={false} data-import-row={String(row.row)} data-outcome={row.outcome}>
                <Td numeric>{row.row}</Td>
                <Td className="min-w-0 [overflow-wrap:anywhere]">
                  {(row.outcome === 'created' || row.outcome === 'updated') && row.case_id ? (
                    <button type="button" className={LINK_BUTTON} onClick={() => onOpenCase(row.case_id as string)}>
                      {row.title || 'Untitled'}
                    </button>
                  ) : (
                    row.title || <span className="text-[var(--color-text-faint)]">—</span>
                  )}
                  {sourceLine(row) && (
                    <span data-import-source="" className="block text-xs text-[var(--color-text-muted)]">{sourceLine(row)}</span>
                  )}
                </Td>
                <Td>
                  <span className={clsx(PILL, OUTCOME_TONE[row.outcome] ?? 'border border-[var(--color-border)] text-[var(--color-text-muted)]')}>
                    {outcomeLabel(row.outcome)}
                  </span>
                </Td>
                <Td className="min-w-0"><WhatHappens row={row} format={format} archive={archive} /></Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      </div>
      {after}
    </>
  )
}
