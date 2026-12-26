/** What the test plan run screens share: a result's chip, the bar of a run's counts, and the result buttons. */
import { clsx } from 'clsx'
import type { PlanRunResultStatus, TestPlanRunCounts } from '@/types/test-management'
import { ITEM_STATUS_LABELS, RESULT_STATUSES, resultsText, statusToken } from './planRunsModel'

export function RunStatusChip({ status }: { status: string }) {
  const token = statusToken(status)
  return (
    <span
      className="inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium" data-run-status={status}
      style={{ color: token.ink, background: token.tint, border: `1px solid ${token.border}` }}
    >
      {ITEM_STATUS_LABELS[status as PlanRunResultStatus] ?? status}
    </span>
  )
}

export function RunStateChip({ state }: { state: string }) {
  return (
    <span
      data-run-state={state}
      className={clsx(
        'inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap',
        state === 'open'
          ? 'border-[var(--ui-info-bd)] bg-[var(--ui-info-bg)] text-[var(--ui-info-ink)]'
          : 'border-[var(--color-border-light)] bg-[var(--color-bg-secondary)] text-[var(--color-text-secondary)]',
      )}
    >
      {state === 'open' ? 'Open' : 'Closed'}
    </span>
  )
}

/** The share of each result; what is not run stays the track. */
export function RunCountsBar({ counts }: { counts: TestPlanRunCounts }) {
  const total = counts.total || 1
  return (
    <div className="flex h-2 w-full overflow-hidden rounded-full bg-[var(--color-bg-hover)]" title={resultsText(counts)} data-run-bar="">
      {RESULT_STATUSES.map((status) => counts[status] > 0 && (
        <div key={status} className="h-full" style={{ width: `${(counts[status] / total) * 100}%`, background: statusToken(status).hue }} />
      ))}
    </div>
  )
}

interface ResultButtonsProps {
  /** What the group is for: "Step 2", "Result". */
  label: string
  value: PlanRunResultStatus | null
  /** The chosen one again clears it. */
  onChange: (status: PlanRunResultStatus | null) => void
  disabled?: boolean
  /** A value that is shown but was not chosen here: the result the steps give. */
  implied?: PlanRunResultStatus | null
}

export function ResultButtons({ label, value, onChange, disabled = false, implied = null }: ResultButtonsProps) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1">
      {RESULT_STATUSES.map((status) => {
        const chosen = value === status
        const token = statusToken(status)
        const marked = chosen || (value === null && implied === status)
        return (
          <button
            key={status} type="button" aria-pressed={chosen} disabled={disabled} data-implied={!chosen && marked ? '' : undefined}
            className="rounded-md border px-2 py-0.5 text-xs font-medium transition-colors disabled:opacity-50"
            style={marked
              ? { color: token.ink, background: token.tint, borderColor: chosen ? token.hue : token.border, borderStyle: chosen ? 'solid' : 'dashed' }
              : { color: 'var(--color-text-secondary)', background: 'transparent', borderColor: 'var(--color-border)' }}
            onClick={() => onChange(chosen ? null : status)}
          >
            {ITEM_STATUS_LABELS[status]}
          </button>
        )
      })}
    </div>
  )
}
