import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'

import {
  decideMcpWriteApproval,
  getMcpWriteApproval,
  type McpWriteApprovalReview,
} from '@/services/mcpWriteApprovalService'
import { extractErrorMessage } from '@/services/apiErrors'

function reviewError(caught: unknown): string {
  return extractErrorMessage(
    (caught as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail,
    'The MCP action review could not be loaded or updated.',
  )
}

export default function McpWriteApprovalPage() {
  const { approvalId = '' } = useParams<{ approvalId: string }>()
  const [review, setReview] = useState<McpWriteApprovalReview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [deciding, setDeciding] = useState(false)
  const [code, setCode] = useState('')

  const load = useCallback(async () => {
    try {
      setError(null)
      setReview(await getMcpWriteApproval(approvalId))
    } catch (caught) {
      setError(reviewError(caught))
    }
  }, [approvalId])

  useEffect(() => { void load() }, [load])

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

  if (error && !review) {
    return <main className="mx-auto max-w-3xl p-6"><h1 className="text-xl font-semibold">MCP action review</h1><p role="alert" className="mt-4 text-red-700">{error}</p></main>
  }
  if (!review) {
    return <main className="mx-auto max-w-3xl p-6" aria-busy="true">Loading MCP action review…</main>
  }

  const pending = review.status === 'pending'
  return (
    <main className="mx-auto max-w-3xl space-y-5 p-6" data-mcp-write-approval="">
      <header>
        <p className="text-sm text-slate-500">Sensitive MCP action</p>
        <h1 className="text-2xl font-semibold">{review.action_title}</h1>
      </header>

      <section className="rounded border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
        Approve only if this exact action and every value below match what you intend. Approval requires MFA and a fresh authenticator code; another signed-in session alone is not sufficient. The MCP caller cannot edit or reuse the decision.
      </section>

      <dl className="grid gap-2 text-sm sm:grid-cols-[10rem_1fr]">
        <dt className="font-medium">Status</dt><dd>{review.status}</dd>
        <dt className="font-medium">Project</dt><dd className="font-mono">{review.project_id}</dd>
        <dt className="font-medium">Action code</dt><dd className="font-mono">{review.action}</dd>
        <dt className="font-medium">Expires</dt><dd>{new Date(review.expires_at).toLocaleString()}</dd>
        <dt className="font-medium">Argument digest</dt><dd className="break-all font-mono">{review.argument_digest}</dd>
      </dl>

      <section>
        <h2 className="mb-2 text-lg font-semibold">Exact action data</h2>
        <pre className="max-h-[28rem] overflow-auto whitespace-pre-wrap rounded bg-slate-950 p-4 text-sm text-slate-50" data-approval-arguments="">
          {JSON.stringify(review.arguments, null, 2)}
        </pre>
      </section>

      {error ? <p role="alert" className="text-red-700">{error}</p> : null}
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
              className="mt-1 block w-full rounded border border-slate-400 px-3 py-2 font-mono"
            />
          </label>
          <div className="flex gap-3">
            <button type="button" disabled={deciding || !code.trim()} onClick={() => void decide('approved')} className="rounded bg-emerald-700 px-4 py-2 font-medium text-white disabled:opacity-50">
              Approve this exact action
            </button>
            <button type="button" disabled={deciding} onClick={() => void decide('rejected')} className="rounded border border-slate-400 px-4 py-2 font-medium disabled:opacity-50">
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
