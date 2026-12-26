/**
 * Two baselines side by side (TM-3 V3): how many test cases were added,
 * removed or changed from one to the other, the list of them, and for a
 * changed case what changed in it.
 */
import { Fragment, useId, useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { useBaselineComparison } from '@/hooks/useTestManagement'
import type { TestBaselineChange } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import BaselineCaseDiff from './BaselineCaseDiff'
import { CHANGES, CHANGE_LABELS, versionsText } from './baselinesModel'

const PAGE = 50
const CHANGE_INK: Record<TestBaselineChange, string> = {
  added: 'text-[var(--ui-success-ink)]',
  removed: 'text-[var(--ui-danger-ink)]',
  changed: 'text-[var(--ui-warning-ink)]',
  unchanged: 'text-[var(--color-text-muted)]',
}

interface BaselineCompareProps {
  /** Newest first. */
  options: ReadonlyArray<{ id: string; name: string }>
  from: string
  to: string
  onChange: (from: string, to: string) => void
  onBack: () => void
}

export default function BaselineCompare({ options, from, to, onChange, onBack }: BaselineCompareProps) {
  const id = useId()
  const [change, setChange] = useState<TestBaselineChange | null>(null)
  const [page, setPage] = useState(1)
  const [openCase, setOpenCase] = useState<string | null>(null)
  const { data, error, isLoading, mutate } = useBaselineComparison(from, to, { page, size: PAGE, change: change ?? undefined })

  const choose = (nextFrom: string, nextTo: string) => {
    setPage(1)
    setOpenCase(null)
    setChange(null)
    onChange(nextFrom, nextTo)
  }
  const only = (next: TestBaselineChange | null) => { setChange(next); setPage(1); setOpenCase(null) }
  const picker = (field: string, label: string, value: string, set: (next: string) => void) => (
    <div className="min-w-0">
      <label htmlFor={`${id}-${field}`} className="mb-1 block text-xs text-[var(--color-text-muted)]">{label}</label>
      <select id={`${id}-${field}`} className="input w-72 max-w-full" value={value} onChange={(e) => set(e.target.value)}>
        <option value="">Choose a baseline</option>
        {options.map((option) => <option key={option.id} value={option.id}>{option.name}</option>)}
      </select>
    </div>
  )
  const same = Boolean(from) && from === to
  // The last answer stays on screen while another page is read, never while another pair is.
  const shown = data && data.from_id === from && data.to_id === to ? data : null

  return (
    <div className="space-y-4" data-baseline-compare="">
      <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={onBack}>
        <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All baselines
      </button>
      <section className="card flex flex-wrap items-end gap-3 p-4" aria-label="Compare two baselines">
        {picker('from', 'From', from, (next) => choose(next, to))}
        {picker('to', 'To', to, (next) => choose(from, next))}
        <button type="button" className="btn-secondary" disabled={!from || !to || same} onClick={() => choose(to, from)}>Swap</button>
      </section>
      {!from || !to || same ? (
        <p className="m-0 py-8 text-center text-sm text-[var(--color-text-muted)]">Choose two different baselines.</p>
      ) : error ? (
        <DataUnavailable error={error} onRetry={() => void mutate()} />
      ) : !shown ? (
        isLoading ? <div className="flex justify-center py-12"><LoadingSpinner /></div> : null
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2" data-baseline-changes="">
            <button
              type="button" aria-pressed={change === null} onClick={() => only(null)}
              className={change === null ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm'}
            >
              All differences {formatNumber(shown.counts.added + shown.counts.removed + shown.counts.changed)}
            </button>
            {CHANGES.map((name) => (
              <button
                key={name} type="button" aria-pressed={change === name} data-baseline-change={name}
                className={change === name ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm'}
                onClick={() => only(name)}
              >
                {CHANGE_LABELS[name]} {formatNumber(shown.counts[name])}
              </button>
            ))}
          </div>
          <div className="card overflow-x-auto p-0">
            {shown.items.length === 0 ? (
              <p className="m-0 py-8 text-center text-sm text-[var(--color-text-muted)]">
                {change === null ? 'Both baselines hold the same test cases at the same versions.' : `No ${CHANGE_LABELS[change].toLowerCase()} test case.`}
              </p>
            ) : (
              <Table density="dense">
                <thead>
                  <tr><Th>Test case</Th><Th>Suite</Th><Th>Change</Th><Th>Version</Th><Th><span className="sr-only">Difference</span></Th></tr>
                </thead>
                <tbody>
                  {shown.items.map((item) => (
                    <Fragment key={item.test_case_id}>
                      <tr className="table-row" data-baseline-compared={item.test_case_id}>
                        <td className="td max-w-md [overflow-wrap:anywhere]">{item.case_title}</td>
                        <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{item.suite_name || '—'}</td>
                        <td className={`td font-medium ${CHANGE_INK[item.change]}`}>{CHANGE_LABELS[item.change]}</td>
                        <td className="td whitespace-nowrap tabular-nums">{versionsText(item)}</td>
                        <td className="td whitespace-nowrap text-right">
                          {item.change === 'changed' && (
                            <button
                              type="button" className="text-xs text-[var(--color-accent-ink)] hover:underline" aria-expanded={openCase === item.test_case_id}
                              onClick={() => setOpenCase((open) => (open === item.test_case_id ? null : item.test_case_id))}
                            >
                              {openCase === item.test_case_id ? 'Hide changes' : 'Show changes'}
                            </button>
                          )}
                        </td>
                      </tr>
                      {openCase === item.test_case_id && item.from_version && item.to_version && (
                        <tr><td colSpan={5} className="td bg-[var(--color-bg-secondary)]">
                          <BaselineCaseDiff caseId={item.test_case_id} from={item.from_version} to={item.to_version} />
                        </td></tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </Table>
            )}
            <Pagination page={shown.page} pages={shown.pages} total={shown.total} onChange={(next) => { setPage(next); setOpenCase(null) }} />
          </div>
        </>
      )}
    </div>
  )
}
