import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'

import DataUnavailable from '@/components/ui/DataUnavailable'
import PageHeader from '@/components/ui/PageHeader'
import {
  decideMcpWriteApproval,
  getMcpWriteApproval,
  type McpWriteApprovalReview,
} from '@/services/mcpWriteApprovalService'
import { extractErrorMessage } from '@/services/apiErrors'
import { formatCompactDateTime } from '@/utils/formatters'

const VALUES_CLASS =
  'max-h-[28rem] overflow-auto whitespace-pre-wrap rounded border border-[var(--color-border)] bg-[var(--color-bg)] p-4 text-sm text-[var(--color-text)]'

type ReviewRequestError = { response?: { status?: number; data?: { detail?: unknown } } }

function reviewError(caught: unknown): string {
  return extractErrorMessage(
    (caught as ReviewRequestError | null)?.response?.data?.detail,
    'The MCP action review could not be loaded or updated.',
  )
}

function reviewLoadFailure(caught: unknown): unknown {
  const response = (caught as ReviewRequestError | null)?.response
  if (!response) return caught
  // The approval API returns structured details, including instructions for using a separate session.
  return { response: { status: response.status, data: { detail: extractErrorMessage(response.data?.detail, '') } } }
}

export default function McpWriteApprovalPage() {
  const { approvalId = '' } = useParams<{ approvalId: string }>()
  return <ApprovalReview key={approvalId} approvalId={approvalId} />
}

function ApprovalReview({ approvalId }: { approvalId: string }) {
  const [review, setReview] = useState<McpWriteApprovalReview | null>(null)
  const [loadError, setLoadError] = useState<{ cause: unknown } | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [deciding, setDeciding] = useState(false)
  const [code, setCode] = useState('')

  useEffect(() => {
    let active = true
    void getMcpWriteApproval(approvalId).then(
      (result) => { if (active) setReview(result) },
      (caught: unknown) => { if (active) setLoadError({ cause: caught }) },
    )
    return () => { active = false }
  }, [approvalId, loadAttempt])

  const decide = async (decision: 'approved' | 'rejected') => {
    setDeciding(true)
    try {
      setError(null)
      const answer = await decideMcpWriteApproval(
        approvalId,
        decision,
        decision === 'approved' ? code.trim() : undefined,
      )
      setReview((current) => current ? { ...current, ...answer } : answer)
    } catch (caught) {
      setError(reviewError(caught))
    } finally {
      setDeciding(false)
    }
  }

  if (loadError) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <PageHeader compact title="MCP action review" />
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
    return <main className="mx-auto max-w-3xl p-6" aria-busy="true">Loading MCP action review…</main>
  }

  const pending = review.status === 'pending'
  return (
    <main className="mx-auto max-w-3xl space-y-5 p-6" data-mcp-write-approval="">
      <PageHeader compact title={review.action_title} subtitle="Sensitive MCP action" />

      <section className="rounded border border-[var(--ui-warning-bd)] bg-[var(--ui-warning-bg)] p-4 text-sm text-[var(--ui-warning-ink)]">
        Approve only if this exact action and every value below match what you intend. Approval requires MFA and a fresh authenticator code; another signed-in session alone is not sufficient. The MCP caller cannot edit or reuse the decision.
      </section>

      <dl className="grid gap-2 text-sm sm:grid-cols-[10rem_1fr]">
        {review.target ? <><dt className="font-medium">Target</dt><dd className="break-words font-medium" data-approval-target="">{review.target}</dd></> : null}
        <dt className="font-medium">Status</dt><dd>{review.status}</dd>
        <dt className="font-medium">Project</dt><dd className="font-mono">{review.project_id}</dd>
        <dt className="font-medium">Action code</dt><dd className="font-mono">{review.action}</dd>
        <dt className="font-medium">Expires</dt><dd>{formatCompactDateTime(review.expires_at)}</dd>
        <dt className="font-medium">Argument digest</dt><dd className="break-all font-mono">{review.argument_digest}</dd>
      </dl>

      {pending && review.current ? (
        <section>
          <h2 className="mb-2 text-lg font-semibold">Current values</h2>
          <pre className={VALUES_CLASS} data-approval-current="">{JSON.stringify(review.current, null, 2)}</pre>
        </section>
      ) : null}

      <section>
        <h2 className="mb-2 text-lg font-semibold">Exact action data</h2>
        <pre className={VALUES_CLASS} data-approval-arguments="">
          {JSON.stringify(review.arguments, null, 2)}
        </pre>
      </section>

      {error ? <p role="alert" className="text-[var(--ui-danger-ink)]">{error}</p> : null}
      {pending ? (
        <div className="space-y-3">
          <label className="block max-w-xs text-sm font-medium">
            Authenticator code
            <input
              value={code}
              onChange={(event) => setCode(event.target.value)}
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={12}
              className="mt-1 block w-full rounded border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 font-mono text-[var(--color-text)]"
            />
          </label>
          <div className="flex gap-3">
            <button type="button" disabled={deciding || !code.trim()} onClick={() => void decide('approved')} className="btn-primary">
              Approve this exact action
            </button>
            <button type="button" disabled={deciding} onClick={() => void decide('rejected')} className="btn-secondary">
              Reject
            </button>
          </div>
        </div>
      ) : (
        <p className="font-medium">This proposal is {review.status} and cannot be decided again.</p>
      )}
    </main>
  )
}
