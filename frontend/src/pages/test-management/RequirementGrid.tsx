/**
 * TM-7 — the matrix: the requirements of the page against their test cases,
 * a mark where one links the other. Its columns are the first 40 test cases
 * of the page (the table has them all); a click opens the test case or the
 * requirement.
 */
import { useNavigate } from 'react-router-dom'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import type { RequirementMatrixItem } from '@/types/requirements'
import { ResultChip, CoverageChip } from './requirementUi'
import { linkTypeLabel } from './requirementsModel'
import { GRID_COLUMNS, GRID_MARKS, count, gridColumns, gridMark, runLine, type GridMark } from './requirementMatrixModel'

/** The first column stays in view, on the header's own colour so that the marks pass behind it. */
const FIRST = 'sticky left-0 z-10 bg-[var(--color-bg-secondary)]'

function Mark({ mark, partly, title }: { mark: GridMark; partly?: boolean; title?: string }) {
  const { sign, label, token } = GRID_MARKS[mark]
  return (
    <span
      className="inline-flex h-6 w-6 items-center justify-center rounded text-xs font-semibold" role="img" aria-label={title ?? label} title={title}
      data-grid-mark={mark} style={{ color: token.ink, background: token.tint, border: `1px ${partly ? 'dashed' : 'solid'} ${partly ? token.hue : token.border}` }}
    >
      {sign}
    </span>
  )
}

export default function RequirementGrid({ items, measured, onOpen }: {
  items: readonly RequirementMatrixItem[]
  measured: boolean
  onOpen: (key: string) => void
}) {
  const navigate = useNavigate()
  const { columns, total } = gridColumns(items)
  const marks: GridMark[] = measured ? ['passed', 'failed', 'blocked', 'not_run', 'related'] : ['linked', 'related']
  if (columns.length === 0) {
    return <p className="m-0 py-8 text-center text-sm text-[var(--color-text-muted)]">None of these requirements is linked to a test case.</p>
  }
  return (
    <div className="space-y-3" data-requirement-grid="">
      <div className="card overflow-x-auto p-0">
        <Table density="compact">
          <thead>
            <tr>
              <Th className={`${FIRST} min-w-72 align-bottom`}>Requirement</Th>
              <Th className="align-bottom">{measured ? 'Result' : 'Coverage'}</Th>
              {columns.map((column) => (
                <Th key={column.id} className="align-bottom font-normal normal-case tracking-normal">
                  <button
                    type="button" title={column.title} onClick={() => navigate(`/test-management?tab=cases&case=${encodeURIComponent(column.id)}`)}
                    className="[margin:0_auto] block max-h-56 rotate-180 overflow-hidden text-ellipsis whitespace-nowrap text-left text-xs text-[var(--color-text-secondary)] [writing-mode:vertical-rl] hover:text-[var(--color-text)] hover:underline"
                  >
                    {column.title}
                  </button>
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              const cells = new Map(item.cases.map((cell) => [cell.test_case_id, cell]))
              return (
                <Tr key={item.normalized_key} interactive={false} data-grid-row={item.normalized_key}>
                  <Td className={`${FIRST} max-w-96`}>
                    <button type="button" className="block w-full text-left hover:underline" onClick={() => onOpen(item.normalized_key)}>
                      <span className="block font-mono text-xs text-[var(--color-accent-ink)] [overflow-wrap:anywhere]">{item.key}</span>
                      {item.title && <span className="block truncate text-xs text-[var(--color-text-secondary)]" title={item.title}>{item.title}</span>}
                    </button>
                  </Td>
                  <Td className="whitespace-nowrap">
                    {measured && item.result ? <ResultChip state={item.result} /> : <CoverageChip state={item.coverage} />}
                  </Td>
                  {columns.map((column) => {
                    const cell = cells.get(column.id)
                    if (!cell) return <Td key={column.id} />
                    const mark = gridMark(cell, measured)
                    const said = [cell.title, linkTypeLabel(cell.link_type), mark === 'related' || mark === 'linked' ? '' : GRID_MARKS[mark].label.toLowerCase(), runLine(cell)]
                    return (
                      <Td key={column.id} className="text-center">
                        <Mark mark={mark} partly={cell.link_type === 'partially_verifies'} title={said.filter(Boolean).join(' · ')} />
                      </Td>
                    )
                  })}
                </Tr>
              )
            })}
          </tbody>
        </Table>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--color-text-muted)]" data-requirement-grid-key="">
        {marks.map((mark) => (
          <span key={mark} className="inline-flex items-center gap-1.5"><Mark mark={mark} />{GRID_MARKS[mark].label}</span>
        ))}
        <span className="inline-flex items-center gap-1.5"><Mark mark={measured ? 'passed' : 'linked'} partly />Partly verifies</span>
        {total > columns.length && <span>The first {GRID_COLUMNS} of {count(total, 'test case')} are shown. The list has them all.</span>}
      </div>
    </div>
  )
}
