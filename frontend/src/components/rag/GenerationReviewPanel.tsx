import { usePermissions } from '@/hooks/usePermissions'
import { Fragment, useState } from 'react'
import { Check, FileText, Loader2, X } from 'lucide-react'
import { clsx } from 'clsx'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import type { RagGenerateResponse } from '@/types/rag-generation'
import CitationDrawer from './CitationDrawer'
import { ragService } from '@/services/ragGenerationService'

interface Props {
  result: RagGenerateResponse
  onCaseAccepted?: () => void
}

/**
 * The generated cases to accept or reject. A case's Citations open IN THE
 * PAGE (W27b PAN-05), right after that case's card (another case's Citations
 * moves them there); they come with the generate answer, so nothing is read.
 */
export default function GenerationReviewPanel({ result, onCaseAccepted }: Props) {
  const [citationDrawerIdx, setCitationDrawerIdx] = useState<number | null>(null)
  const { isQaEngineer } = usePermissions()
  const [acceptedIndices, setAcceptedIndices] = useState<Set<number>>(new Set())
  const [rejectedIndices, setRejectedIndices] = useState<Set<number>>(new Set())
  const [processing, setProcessing] = useState<number | null>(null)

  const handleAccept = async (idx: number) => {
    if (!result.created_ids[idx]) return
    setProcessing(idx)
    try {
      await ragService.acceptCase(result.batch_id, result.created_ids[idx])
      setAcceptedIndices(prev => new Set(prev).add(idx))
      toast.success('Generation accepted. The case is still a draft.')
      onCaseAccepted?.()
    } catch {
      toast.error('Failed to accept case')
    } finally {
      setProcessing(null)
    }
  }

  const handleReject = async (idx: number) => {
    if (!result.created_ids[idx]) return
    setProcessing(idx)
    try {
      await ragService.rejectCase(result.batch_id, result.created_ids[idx])
      setRejectedIndices(prev => new Set(prev).add(idx))
      toast.success('Case rejected')
    } catch {
      toast.error('Failed to reject case')
    } finally {
      setProcessing(null)
    }
  }

  return (
    <div className="space-y-4">
      {/* Batch header */}
      <div className="flex items-center gap-3 text-sm">
        <span className={clsx(
          'px-2 py-0.5 rounded text-xs font-medium',
          result.generation_mode === 'grounded'
            ? 'bg-[var(--status-passed-bg)]/20 text-[var(--status-passed)]'
            : 'bg-[var(--status-broken-bg)]/20 text-[var(--status-broken)]',
        )}>
          {result.generation_mode === 'raw' ? 'From a description' : 'From documents'}
        </span>
        <span className="text-[var(--color-text-muted)]">
          {result.test_cases.length} {result.test_cases.length === 1 ? 'case' : 'cases'} generated
        </span>
        {result.coverage_summary && (
          <span className="text-[var(--color-text-muted)]">
            Coverage: {result.coverage_summary}
          </span>
        )}
      </div>

      <p className="text-xs text-[var(--color-text-muted)]">
        {isQaEngineer ? 'Accept or reject the generation result. Accepted cases stay in Draft and use the case lifecycle for review and activation.'
          : 'These cases are saved as drafts. A QA engineer can review them.'}
      </p>

      {result.confirmed && <section aria-label="Drafts by requirement" className="space-y-3 text-sm [overflow-wrap:anywhere]">
        <h3 className="font-semibold">Drafts by requirement</h3>
        {result.confirmed.continue_unanswered && <p>Continued without answering all required questions.</p>}
        {result.confirmed.items.map(r => {
          const linked = result.test_cases.filter(tc => tc.requirement_refs?.includes(r.id))
          return <div key={r.id} className="border-l-2 border-[var(--color-border)] pl-3">
            <p><strong>{r.id}</strong> · {r.ears}</p>
            {r.blocking_ambiguity && <p>{r.blocking_ambiguity}</p>}
            {r.ambiguity && <p>{r.ambiguity}</p>}
            {r.answer && <p>Answer · {r.answer}</p>}
            {!linked.length ? <p>No draft case</p> : <ul>{linked.map(tc => {
              const idx = result.test_cases.indexOf(tc)
              return <li key={idx}><a className="underline" href={`#draft-${result.created_ids[idx]}`}>{tc.title}</a></li>
            })}</ul>}
          </div>
        })}
        {result.confirmed.questions.map((q, i) => <p key={i}>{q.question} · {q.answer || 'Unanswered'}</p>)}
      </section>}

      {/* Gaps */}
      {result.gaps_noted.length > 0 && (
        <div className="rounded-lg border border-[var(--status-broken-bd)]/30 bg-[var(--status-broken-bg)]/10 px-4 py-2">
          <p className="text-xs font-medium text-[var(--status-broken)] mb-1">Uncovered Requirements</p>
          <ul className="text-xs text-[var(--status-broken)]/80 space-y-0.5">
            {result.gaps_noted.map((gap, i) => (
              <li key={i}>- {gap}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Generated cases */}
      <div className="space-y-3">
        {result.test_cases.map((tc, idx) => {
          const isAccepted = acceptedIndices.has(idx)
          const isRejected = rejectedIndices.has(idx)
          const isProcessing = processing === idx
          const caseId = result.created_ids[idx]
          const hasCitations = result.citations.some(c => c.case_index === idx)

          return (
            <Fragment key={idx}>
            <div id={caseId ? `draft-${caseId}` : undefined}
              className={clsx(
                'rounded-lg border p-4 space-y-2',
                isAccepted && 'border-[var(--status-passed-bd)]/30 bg-[var(--status-passed-bg)]/5',
                isRejected && 'border-[var(--status-failed-bd)]/30 bg-[var(--status-failed-bg)]/5 opacity-60',
                !isAccepted && !isRejected && 'border-[var(--color-border)]',
              )}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex-1 min-w-0">
                  <h4 className="text-sm font-medium text-[var(--color-text)]">{tc.title}</h4>
                  {tc.description && (
                    <p className="text-xs text-[var(--color-text-muted)] mt-1 line-clamp-2">{tc.description}</p>
                  )}
                </div>
                <div className="flex items-center gap-1.5 flex-shrink-0">
                  <span className="text-xs px-1.5 py-0.5 rounded bg-[var(--color-bg-secondary)] text-[var(--color-text-muted)]">
                    {tc.priority}
                  </span>
                  <span className="text-xs px-1.5 py-0.5 rounded bg-[var(--color-bg-secondary)] text-[var(--color-text-muted)]">
                    {tc.test_type}
                  </span>
                </div>
              </div>

              {result.confirmed && <p className="text-xs">{tc.requirement_refs?.join(', ') || 'Not linked to a requirement'}</p>}
              {tc.expected_result && <p className="whitespace-pre-wrap text-sm [overflow-wrap:anywhere]">{tc.expected_result}</p>}
              {tc.steps?.length > 0 && (
                <details className="text-xs text-[var(--color-text-secondary)]">
                  <summary className="cursor-pointer">Steps and expected results</summary>
                  <ol className="mt-2 list-decimal space-y-2 pl-5">
                    {tc.steps.map((step, stepIndex) => (
                      <li key={stepIndex} className="break-words">
                        <p>{step.action}</p>
                        <p><span className="font-medium">Expected:</span> {step.expected_result || 'Review and add an expected result.'}</p>
                      </li>
                    ))}
                  </ol>
                </details>
              )}

              {/* Actions */}
              <div className="flex items-center gap-2 pt-1">
                {caseId && !isQaEngineer && <Link className="underline" to={`/test-management?tab=cases&case=${encodeURIComponent(caseId)}`}>Open draft</Link>}
                {caseId && isQaEngineer && !isAccepted && !isRejected && (
                  <>
                    <button
                      className="flex items-center gap-1 text-xs px-2.5 py-1 rounded bg-[var(--status-passed-bg)]/20 text-[var(--status-passed)] hover:bg-[var(--status-passed-bg)]/30 transition-colors"
                      onClick={() => handleAccept(idx)}
                      disabled={processing !== null}
                    >
                      {isProcessing ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}
                      Accept draft
                    </button>
                    <button
                      className="flex items-center gap-1 text-xs px-2.5 py-1 rounded bg-[var(--status-failed-bg)]/20 text-[var(--status-failed)] hover:bg-[var(--status-failed-bg)]/30 transition-colors"
                      onClick={() => handleReject(idx)}
                      disabled={processing !== null}
                    >
                      <X className="h-3 w-3" />
                      Reject draft
                    </button>
                  </>
                )}
                {!caseId && <span className="text-xs text-[var(--color-text-muted)]">Preview only</span>}
                {isAccepted && caseId && (
                  <>
                    <span className="text-xs text-[var(--status-passed)]">Accepted as draft</span>
                    <Link
                      to={`/test-management?tab=cases&case=${encodeURIComponent(caseId)}`}
                      className="text-xs text-[var(--color-accent-ink)] hover:underline"
                      aria-label={`Open draft: ${tc.title}`}
                    >
                      Open draft
                    </Link>
                  </>
                )}
                {isRejected && <span className="text-xs text-[var(--status-failed)]">Rejected</span>}

                {hasCitations && (
                  <button
                    className="flex items-center gap-1 text-xs px-2.5 py-1 rounded text-[var(--color-text-muted)] hover:bg-[var(--color-bg-secondary)] transition-colors ml-auto"
                    onClick={() => setCitationDrawerIdx(idx)}
                  >
                    <FileText className="h-3 w-3" />
                    Citations
                  </button>
                )}
                {!hasCitations && result.generation_mode === 'grounded' && (
                  <span className="text-xs text-[var(--status-broken)] ml-auto">
                    No verified citations
                  </span>
                )}
              </div>
              {!hasCitations && result.generation_mode === 'grounded' && (
                <p className="text-xs text-[var(--color-text-muted)]">
                  Check the requirement and add supporting evidence before requesting review.
                </p>
              )}
            </div>
            {/* This case's citations, right after its card. */}
            {citationDrawerIdx === idx && (
              <CitationDrawer
                citations={result.citations}
                caseIndex={idx}
                onClose={() => setCitationDrawerIdx(null)}
              />
            )}
            </Fragment>
          )
        })}
      </div>
    </div>
  )
}
