import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { clsx } from 'clsx'
import { Check, ClipboardCheck, X } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import EmptyState from '@/components/ui/EmptyState'
import DataUnavailable from '@/components/ui/DataUnavailable'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { usePermissions } from '@/hooks/usePermissions'
import { useProjectReviews } from '@/hooks/useReviews'
import { reviewService } from '@/services/reviewService'
import DecisionChip from '@/components/ui/DecisionChip'
import { formatCompactDateTime, formatNumber, runBuildLabel, shortAgo } from '@/utils/formatters'
import ChipFilter from './inbox/ChipFilter'
import { INVOCATION_ROW_LABEL, invocationHref } from '@/components/agents/tryAgentModel'
import {
  REVIEW_REASON_CODES,
  REVIEW_REASON_LABEL,
  REVIEW_STATE_LABEL,
  type Review,
  type ReviewReasonCode,
  type ReviewStateFilter,
} from '@/types/review'

const PAGE_SIZE = 25

const STATES: { id: ReviewStateFilter; label: string }[] = [
  { id: 'pending_review', label: 'Pending' },
  { id: 'accepted', label: 'Accepted' },
  { id: 'rejected', label: 'Rejected' },
  { id: 'superseded', label: 'Superseded' },
  { id: 'all', label: 'All' },
]

const STATE_TONE: Record<Review['state'], string> = {
  pending_review: 'text-[var(--status-broken-ink)]',
  accepted: 'text-[var(--status-passed-ink)]',
  rejected: 'text-[var(--status-failed-ink)]',
  superseded: 'text-[var(--color-text-muted)]',
}

const formatWhen = (iso: string | null) => formatCompactDateTime(iso)

/**
 * The active project's AI-report review queue (architecture E8.5, section
 * 8.3): a state filter, the queue 25 rows a page, and each pending row's
 * Accept / Reject. Inbox › Approvals renders it as its "AI reports" source
 * (UX redesign P4, D4); the caller guarantees one project is active.
 *
 * Issue 994: a row says what is being approved without opening it — the run's
 * suite, build, verdict and failure count (the list's `run_*` fields), and how
 * long the report has waited.
 *
 * Every AI-generated report is a draft until a person accepts it. QA leads
 * accept (the pipeline run becomes `passed`) or reject with a reason code (it
 * becomes `failed`). Everyone else sees the queue read-only. The server
 * enforces the rest: API keys and synthetic accounts are refused, and nobody
 * settles a review of a run they triggered (separation of duties).
 */
export function ReviewsBody() {
  const { canAccessManagement: canSettle } = usePermissions()
  const [state, setState] = useState<ReviewStateFilter>('pending_review')
  const [page, setPage] = useState(1)
  const { reviews, isLoading, error, isError, refresh } = useProjectReviews(state)

  const pages = Math.max(1, Math.ceil(reviews.length / PAGE_SIZE))
  const currentPage = Math.min(page, pages)
  const rows = useMemo(
    () => reviews.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE),
    [reviews, currentPage],
  )

  return (
    <div className="space-y-3">
      <ChipFilter
        label="State"
        ariaLabel="Review state"
        options={STATES}
        value={state}
        onChange={(next) => {
          setState(next)
          setPage(1)
        }}
      />

      {!canSettle && (
        <p className="text-xs text-[var(--color-text-muted)]" data-testid="review-readonly-note">
          Only QA leads can accept or reject run reports. You can see the queue.
        </p>
      )}

      {isLoading && <LoadingSpinner size="lg" />}
      {isError && <DataUnavailable error={error} onRetry={() => void refresh()} />}
      {!isLoading && !isError && reviews.length === 0 && (
        <EmptyState
          icon={<ClipboardCheck className="h-10 w-10" />}
          title="Nothing here"
          description={
            state === 'pending_review'
              ? 'No run reports are awaiting review. A report joins this queue when its analysis pipeline finishes.'
              : 'No reviews in this state yet.'
          }
        />
      )}
      {!isLoading && !isError && reviews.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-[var(--color-border)]">
          <Table density="dense">
            <thead>
              <tr>
                <Th>Report</Th>
                <Th>Suite</Th>
                <Th>Build</Th>
                <Th>Verdict</Th>
                <Th numeric>Failures</Th>
                <Th>Age</Th>
                <Th>State</Th>
                <Th>Decision</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {rows.map((review) => (
                <ReviewRow key={review.id} review={review} canSettle={canSettle} onSettled={() => refresh()} />
              ))}
            </tbody>
          </Table>
          <Pagination page={currentPage} pages={pages} total={reviews.length} onChange={setPage} />
        </div>
      )}

      {reviews[0]?.ai_disclaimer && (
        <p className="text-xs text-[var(--color-text-muted)]">{reviews[0].ai_disclaimer}</p>
      )}
    </div>
  )
}

function ReviewRow({
  review,
  canSettle,
  onSettled,
}: {
  review: Review
  canSettle: boolean
  onSettled: () => Promise<unknown>
}) {
  const [mode, setMode] = useState<'accept' | 'reject' | null>(null)
  const [notes, setNotes] = useState('')
  const [reason, setReason] = useState<ReviewReasonCode | ''>('')
  const [busy, setBusy] = useState(false)
  const pending = review.state === 'pending_review'
  const invocation = review.subject_type === 'invocation'

  function close() {
    setMode(null)
    setNotes('')
    setReason('')
  }

  async function submit() {
    if (busy || !mode) return
    if (mode === 'reject' && !reason) return
    setBusy(true)
    const trimmed = notes.trim() || undefined
    try {
      if (mode === 'accept') await reviewService.accept(review.id, trimmed)
      else await reviewService.reject(review.id, reason as ReviewReasonCode, trimmed)
      toast.success(mode === 'accept' ? 'Report accepted.' : 'Report rejected.')
      close()
      await onSettled()
    } catch {
      // The shared API interceptor already shows the server's reason (already
      // settled, separation of duties, ...). Refresh in case someone else
      // settled it first.
      void onSettled()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <tr className="border-t border-[var(--color-border)]" data-testid="review-row" data-review-id={review.id}>
        <td className="px-3 py-2">
          {/* W23c AGT-11: an inline-input invocation's draft is reviewed on its own (its output is not the run's report). */}
          {invocation
            ? <div className="text-[var(--color-text)]">{INVOCATION_ROW_LABEL}</div>
            : <div className="text-[var(--color-text)] capitalize" title={`Review of a ${review.subject_type.replace(/_/g, ' ')}`}>{review.workflow_type ?? review.kind} report</div>}
          <div className="text-xs">
            {invocation && review.test_run_id ? (
              // The run's Analysis tab does not show an inline invocation's output: the invocation itself does.
              <Link to={invocationHref(review.test_run_id, review.subject_id)} className="text-[var(--color-accent-ink)] hover:underline">
                Open invocation
              </Link>
            ) : review.test_run_id ? (
              <Link
                // P4: the run's Analysis tab (the old `/runs/:id/intelligence` redirects there).
                to={`/runs/${encodeURIComponent(review.test_run_id)}?tab=analysis`}
                className="text-[var(--color-accent-ink)] hover:underline"
              >
                Open report
              </Link>
            ) : (
              <span className="text-[var(--color-text-muted)]">No run</span>
            )}
          </div>
        </td>
        {/* Issue 994: what is being approved. Each cell is "—" when the server sent nothing for it
            (a review with no run, a run that is gone, an older server). */}
        <td className="px-3 py-2 text-xs" data-review-cell="suite">
          {review.run_suite_name
            ? <span className="inline-block max-w-[200px] truncate align-middle text-[var(--color-text)]" title={review.run_suite_name}>{review.run_suite_name}</span>
            : <span className="text-[var(--color-text-muted)]">—</span>}
        </td>
        <td className="px-3 py-2 text-xs whitespace-nowrap" data-review-cell="build">
          {review.test_run_id ? (
            // The build label the reporter sent; without one, the run's short id (TL-05: two reports must not read alike).
            <span className="font-mono text-[var(--color-text)]" title={review.test_run_id}>
              {runBuildLabel({ id: review.test_run_id, build_number: review.run_build_number })}
            </span>
          ) : (
            <span className="text-[var(--color-text-muted)]">—</span>
          )}
        </td>
        <td className="px-3 py-2 text-xs whitespace-nowrap" data-review-cell="verdict">
          {review.run_verdict
            ? <DecisionChip decision={review.run_verdict} className="!text-2xs" />
            : <span className="text-[var(--color-text-muted)]" title="This run has no verdict yet">—</span>}
        </td>
        <td className="px-3 py-2 text-xs text-right tabular-nums whitespace-nowrap" data-review-cell="failures">
          {review.run_failure_count != null
            ? <span className="text-[var(--color-text)]" title="Failed and broken tests in this run">{formatNumber(review.run_failure_count)}</span>
            : <span className="text-[var(--color-text-muted)]">—</span>}
        </td>
        <td className="px-3 py-2 text-xs text-[var(--color-text-muted)] whitespace-nowrap" data-review-cell="age" title={`Requested ${formatWhen(review.created_at)}`}>
          {shortAgo(review.created_at)}
        </td>
        <td className={clsx('px-3 py-2 text-xs font-medium whitespace-nowrap', STATE_TONE[review.state])}>
          {REVIEW_STATE_LABEL[review.state]}
        </td>
        <td className="px-3 py-2 text-xs text-[var(--color-text-muted)]">
          {review.reviewed_at ? (
            <div className="space-y-0.5">
              <div className="whitespace-nowrap">{formatWhen(review.reviewed_at)}</div>
              {review.reason_code && (
                <div>{REVIEW_REASON_LABEL[review.reason_code as ReviewReasonCode] ?? review.reason_code}</div>
              )}
              {review.notes && <div className="truncate max-w-[260px]" title={review.notes}>{review.notes}</div>}
            </div>
          ) : (
            '—'
          )}
        </td>
        <td className="px-3 py-2 text-right whitespace-nowrap">
          {canSettle && pending && mode === null && (
            <span className="inline-flex gap-1">
              <button
                type="button"
                data-testid="review-accept"
                onClick={() => setMode('accept')}
                className="btn-ghost inline-flex items-center gap-1 text-xs text-[var(--status-passed-ink)]"
              >
                <Check className="h-3.5 w-3.5" /> Accept
              </button>
              <button
                type="button"
                data-testid="review-reject"
                onClick={() => setMode('reject')}
                className="btn-ghost inline-flex items-center gap-1 text-xs text-[var(--status-failed-ink)]"
              >
                <X className="h-3.5 w-3.5" /> Reject
              </button>
            </span>
          )}
        </td>
      </tr>
      {mode !== null && (
        <tr data-testid="review-action-form">
          <td colSpan={9} className="px-3 pb-3">
            <div className="flex flex-wrap items-end gap-2 rounded-md bg-[var(--color-bg-secondary)] p-3">
              {mode === 'reject' && (
                <label className="flex flex-col gap-1 text-xs text-[var(--color-text-muted)]">
                  Reason
                  <select
                    data-testid="review-reason"
                    value={reason}
                    onChange={(e) => setReason(e.target.value as ReviewReasonCode | '')}
                    className="input text-sm"
                  >
                    <option value="">Choose a reason</option>
                    {REVIEW_REASON_CODES.map((code) => (
                      <option key={code} value={code}>
                        {REVIEW_REASON_LABEL[code]}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <label className="flex min-w-[220px] flex-1 flex-col gap-1 text-xs text-[var(--color-text-muted)]">
                Notes (optional)
                <input
                  data-testid="review-notes"
                  value={notes}
                  maxLength={4000}
                  onChange={(e) => setNotes(e.target.value)}
                  className="input text-sm"
                />
              </label>
              <button
                type="button"
                data-testid="review-confirm"
                disabled={busy || (mode === 'reject' && !reason)}
                onClick={() => void submit()}
                className="btn-primary text-xs disabled:opacity-40"
              >
                {mode === 'accept' ? 'Confirm accept' : 'Confirm reject'}
              </button>
              <button type="button" onClick={close} className="btn-ghost text-xs">
                Cancel
              </button>
            </div>
          </td>
        </tr>
      )}
    </>
  )
}
