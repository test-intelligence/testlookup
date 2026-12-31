/**
 * `/mcp-approvals/:id`: a person approves or rejects one change an assistant asked for (issue 984).
 *
 * The page leads with the request as one sentence, with names in place of ids. The server writes that sentence,
 * the target's name and the before and after table (`mcp_write_approval_review.py`); nothing here is built from a
 * name the assistant sent. Every value is printed as text, never as markup.
 *
 * The time limit comes from the server: `seconds_left` starts the countdown (so a wrong browser clock does not
 * matter) and `approve_window_seconds` / `carry_out_window_seconds` say how long each step lasts. At zero the page
 * says the request expired and the buttons are gone.
 */
import { useEffect, useId, useState, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'

import DataUnavailable from '@/components/ui/DataUnavailable'
import PageHeader from '@/components/ui/PageHeader'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import {
  decideMcpWriteApproval,
  getMcpWriteApproval,
  type McpWriteApprovalReview,
} from '@/services/mcpWriteApprovalService'
import { extractErrorMessage } from '@/services/apiErrors'
import { formatCompactDateTime } from '@/utils/formatters'

const PAGE_TITLE = 'Approve a request from your assistant'
const APPROVED_TEXT = 'Approved. Return to your assistant and ask it to continue.'
const REJECTED_TEXT = 'Rejected. Nothing was changed.'
const EXPIRED_TEXT = 'This request expired. Ask your assistant to send it again.'

const VALUES_CLASS =
  'max-h-[28rem] overflow-auto whitespace-pre-wrap rounded border border-[var(--color-border)] bg-[var(--color-bg)] p-4 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]'
/** A table cell that holds whatever was stored or sent: it wraps anywhere and scrolls when it is long. */
const CELL_CLASS = 'max-h-40 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere]'

type ReviewRequestError = { response?: { status?: number; data?: { detail?: unknown } } }
type Loaded = { review: McpWriteApprovalReview; deadline: number }

function reviewError(caught: unknown): string {
  return extractErrorMessage(
    (caught as ReviewRequestError | null)?.response?.data?.detail,
    'The request could not be loaded or updated.',
  )
}

function reviewLoadFailure(caught: unknown): unknown {
  const response = (caught as ReviewRequestError | null)?.response
  if (!response) return caught
  // The approval API returns structured details, including instructions for using a separate session.
  return { response: { status: response.status, data: { detail: extractErrorMessage(response.data?.detail, '') } } }
}

/** When the current step ends, on this browser's clock: the server's remaining seconds, counted from `at`. */
function deadlineOf(review: McpWriteApprovalReview, at: number): number {
  if (typeof review.seconds_left === 'number') return at + review.seconds_left * 1000
  const stated = Date.parse(review.expires_at)
  return Number.isNaN(stated) ? at : stated
}

/** `4:05` */
function countdownText(seconds: number): string {
  const left = Math.max(0, Math.floor(seconds))
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`
}

/** `5 minutes`, `1 minute`, `90 seconds` */
function windowText(seconds: number): string {
  if (seconds % 60 !== 0) return `${seconds} seconds`
  const minutes = seconds / 60
  return `${minutes} ${minutes === 1 ? 'minute' : 'minutes'}`
}

export default function McpWriteApprovalPage() {
  const { approvalId = '' } = useParams<{ approvalId: string }>()
  return <ApprovalReview key={approvalId} approvalId={approvalId} />
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="font-medium text-[var(--color-text-secondary)]">{label}</dt>
      <dd className="min-w-0 text-[var(--color-text)] [overflow-wrap:anywhere]">{children}</dd>
    </>
  )
}

function Value({ value }: { value: string | null }) {
  if (value === null || value === '') return <span className="text-[var(--color-text-faint)]">Not set</span>
  return <div className={CELL_CLASS}>{value}</div>
}

function RawData({ review }: { review: McpWriteApprovalReview }) {
  const [open, setOpen] = useState(false)
  const contentId = useId()
  return (
    <section>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={() => setOpen((was) => !was)}
        className="text-sm text-[var(--color-accent-ink)] hover:underline"
      >
        {open ? 'Hide raw data' : 'Show raw data'}
      </button>
      {open ? (
        <div id={contentId} data-technical-details="" className="mt-3 space-y-4">
          <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[10rem_1fr]">
            <Fact label="Approval id"><span className="font-mono">{review.approval_id}</span></Fact>
            <Fact label="Project id"><span className="font-mono">{review.project_id}</span></Fact>
            <Fact label="Action code"><span className="font-mono">{review.action}</span></Fact>
            <Fact label="Status"><span className="font-mono">{review.status}</span></Fact>
            <Fact label="Expires">{formatCompactDateTime(review.expires_at)}</Fact>
            <Fact label="Argument digest"><span className="font-mono">{review.argument_digest}</span></Fact>
          </dl>
          {review.current ? (
            <div>
              <h2 className="mb-2 text-sm font-semibold text-[var(--color-text)]">Stored values now</h2>
              <pre className={VALUES_CLASS} data-approval-current="">{JSON.stringify(review.current, null, 2)}</pre>
            </div>
          ) : null}
          <div>
            <h2 className="mb-2 text-sm font-semibold text-[var(--color-text)]">Values the assistant sent</h2>
            <pre className={VALUES_CLASS} data-approval-arguments="">{JSON.stringify(review.arguments ?? {}, null, 2)}</pre>
          </div>
        </div>
      ) : null}
    </section>
  )
}

function Outcome({ review, expired }: { review: McpWriteApprovalReview; expired: boolean }) {
  const carryOut = review.carry_out_window_seconds
  let lead: string
  let more: string
  if (expired) {
    lead = EXPIRED_TEXT
    more = 'Nothing was changed.'
  } else if (review.status === 'approved') {
    lead = APPROVED_TEXT
    more =
      'Nothing has changed yet: the assistant makes the change when it continues. ' +
      `It has until ${formatCompactDateTime(review.expires_at)}` +
      (typeof carryOut === 'number' ? ` (${windowText(carryOut)} from your approval).` : '.') +
      ' After that it has to ask again.'
  } else if (review.status === 'rejected') {
    lead = REJECTED_TEXT
    more = 'Your assistant is told that the request was rejected when it asks.'
  } else if (review.status === 'executed') {
    lead = 'This change was made.'
    more = 'It was approved here and your assistant carried it out. It cannot be used again.'
  } else if (review.status === 'consumed') {
    lead = 'Your assistant is making this change now.'
    more = 'It was approved here. Open the target to see the result.'
  } else {
    lead = 'Your assistant tried to make this change and it did not go through.'
    more = 'Ask your assistant what happened. If you still want the change, it has to send the request again.'
  }
  return (
    <section
      role="status"
      data-approval-outcome={expired ? 'expired' : review.status}
      className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-4"
    >
      <p className="font-semibold text-[var(--color-text)]">{lead}</p>
      <p className="mt-1 text-sm text-[var(--color-text-secondary)]">{more}</p>
    </section>
  )
}

function ApprovalReview({ approvalId }: { approvalId: string }) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [loadError, setLoadError] = useState<{ cause: unknown } | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [deciding, setDeciding] = useState(false)
  const [code, setCode] = useState('')
  const [now, setNow] = useState(() => Date.now())
  const codeField = useId()

  useEffect(() => {
    let active = true
    void getMcpWriteApproval(approvalId).then(
      (result) => {
        if (!active) return
        const at = Date.now()
        setNow(at)
        setLoaded({ review: result, deadline: deadlineOf(result, at) })
      },
      (caught: unknown) => { if (active) setLoadError({ cause: caught }) },
    )
    return () => { active = false }
  }, [approvalId, loadAttempt])

  const review = loaded?.review ?? null
  const secondsLeft = loaded ? Math.max(0, Math.ceil((loaded.deadline - now) / 1000)) : 0
  const ranOut = review?.status === 'pending' && secondsLeft <= 0
  const pending = review?.status === 'pending' && !ranOut

  useEffect(() => {
    if (!pending) return undefined
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [pending])

  const decide = async (decision: 'approved' | 'rejected') => {
    setDeciding(true)
    try {
      setError(null)
      const answer = await decideMcpWriteApproval(
        approvalId,
        decision,
        decision === 'approved' ? code.trim() : undefined,
      )
      const at = Date.now()
      setNow(at)
      setLoaded((current) => {
        // The answer holds the new state and deadline; the words that were reviewed stay on the page.
        const merged = current ? { ...current.review, ...answer } : answer
        return { review: merged, deadline: deadlineOf(merged, at) }
      })
    } catch (caught) {
      if ((caught as ReviewRequestError | null)?.response?.status === 410) {
        // The server's clock decided: the request expired while this page was open.
        setLoaded((current) => current && { ...current, review: { ...current.review, status: 'expired' } })
      } else {
        setError(reviewError(caught))
      }
    } finally {
      setDeciding(false)
    }
  }

  if (loadError) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <PageHeader compact title={PAGE_TITLE} />
        <DataUnavailable
          error={reviewLoadFailure(loadError.cause)}
          onRetry={() => {
            setLoadError(null)
            setLoadAttempt((attempt) => attempt + 1)
          }}
        />
      </main>
    )
  }
  if (!review) {
    return <main className="mx-auto max-w-3xl p-6" aria-busy="true">Loading the request…</main>
  }

  const expired = review.status === 'expired' || ranOut
  const summary = review.summary || review.action_title
  const asker = review.requested_by
  const changes = review.changes ?? []
  const approveWindow = review.approve_window_seconds
  return (
    <main className="mx-auto max-w-3xl space-y-5 p-6" data-mcp-write-approval="">
      <div>
        <p className="mb-1 text-sm text-[var(--color-text-muted)]">Your assistant asks you to approve this change</p>
        <PageHeader compact title={summary} className="[overflow-wrap:anywhere]" />
      </div>

      {pending ? (
        <p
          role="timer"
          data-approval-countdown=""
          className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-4 py-3 text-sm text-[var(--color-text)]"
        >
          Time left to approve:{' '}
          <span className="font-mono text-base font-semibold tabular-nums">{countdownText(secondsLeft)}</span>
          {typeof approveWindow === 'number' ? (
            <span className="text-[var(--color-text-muted)]">
              {' '}A request can be approved for {windowText(approveWindow)} after the assistant sends it.
            </span>
          ) : null}
        </p>
      ) : (
        <Outcome review={review} expired={expired} />
      )}

      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[10rem_1fr]">
        <Fact label="Project">
          <span data-approval-project="">{review.project_name || 'A project whose name could not be read'}</span>
        </Fact>
        {review.target ? (
          <Fact label={review.target_kind || 'Target'}><span data-approval-target="">{review.target}</span></Fact>
        ) : null}
        {asker ? (
          <Fact label="Asked by">
            <span data-approval-asker="">
              {asker.name}
              {asker.username && asker.username !== asker.name ? ` (${asker.username})` : ''}
              {asker.via ? `, through ${asker.via}` : ''}
            </span>
          </Fact>
        ) : null}
        {review.requested_at ? <Fact label="Asked">{formatCompactDateTime(review.requested_at)}</Fact> : null}
      </dl>

      {changes.length > 0 ? (
        <section>
          <h2 className="mb-2 text-base font-semibold text-[var(--color-text)]">What changes</h2>
          <div className="overflow-hidden rounded border border-[var(--color-border)]">
            <Table density="dense" className="table-fixed" data-approval-changes="">
              <colgroup>
                <col className="w-[26%]" />
                <col className="w-[37%]" />
                <col className="w-[37%]" />
              </colgroup>
              <thead>
                <tr>
                  <Th>Field</Th>
                  <Th>Now</Th>
                  <Th>After approval</Th>
                </tr>
              </thead>
              <tbody>
                {changes.map((change, index) => (
                  <Tr key={`${index}-${change.field}`} interactive={false} className="align-top">
                    <Td className="font-medium [overflow-wrap:anywhere]">{change.field}</Td>
                    <Td><Value value={change.before} /></Td>
                    <Td><Value value={change.after} /></Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </div>
        </section>
      ) : null}

      {error ? <p role="alert" className="text-[var(--ui-danger-ink)]">{error}</p> : null}
      {pending ? (
        <div className="space-y-3">
          <p className="rounded border border-[var(--ui-warning-bd)] bg-[var(--ui-warning-bg)] p-3 text-sm text-[var(--ui-warning-ink)]">
            Approve only if this is what you asked your assistant to do. Nothing changes until you approve, and the
            assistant cannot alter the request after you have seen it. Approving needs a new code from your
            authenticator app.
          </p>
          <div className="max-w-xs">
            <label htmlFor={codeField} className="text-sm font-medium text-[var(--color-text)]">Authenticator code</label>
            <input
              id={codeField}
              value={code}
              onChange={(event) => setCode(event.target.value)}
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={12}
              className="mt-1 block w-full rounded border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 font-mono text-[var(--color-text)]"
            />
          </div>
          <div className="flex gap-3">
            <button type="button" disabled={deciding || !code.trim()} onClick={() => void decide('approved')} className="btn-primary">
              Approve
            </button>
            <button type="button" disabled={deciding} onClick={() => void decide('rejected')} className="btn-secondary">
              Reject
            </button>
          </div>
        </div>
      ) : null}

      <RawData review={review} />
    </main>
  )
}
