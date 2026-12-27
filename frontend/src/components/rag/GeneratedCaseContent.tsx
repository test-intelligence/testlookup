import type { GeneratedCase } from '@/types/rag-generation'
import type { ReviewedDraft } from '@/services/pullRequests'

/** Plain-text case details shared by the generation panel and saved PR review. */
export default function GeneratedCaseContent({ tc, confirmed }: {
  tc: GeneratedCase | ReviewedDraft
  confirmed?: boolean
}) {
  const saved = 'disposition' in tc
  return <>
    <div className={saved ? 'flex flex-wrap items-start justify-between gap-3' : 'flex items-start justify-between gap-3'}>
      <div className="flex-1 min-w-0">
        <h4 className="text-sm font-medium text-[var(--color-text)]">{tc.title}</h4>
        {tc.description && (
          <p className={saved ? 'mt-1 text-sm whitespace-pre-wrap' : 'text-xs text-[var(--color-text-muted)] mt-1 line-clamp-2'}>{tc.description}</p>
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

    {saved && <dl className="space-y-2 text-sm">
      {[
        ['Objective', tc.objective], ['Preconditions', tc.preconditions], ['Test data', tc.test_data],
      ].map(([name, value]) => value && <div key={name}>
        <dt className="text-xs font-medium text-[var(--color-text-muted)]">{name}</dt>
        <dd className="whitespace-pre-wrap">{value}</dd>
      </div>)}
    </dl>}
    {confirmed && !saved && <p className="text-xs">{tc.requirement_refs?.join(', ') || 'Not linked to a requirement'}</p>}
    {tc.expected_result && <p className="whitespace-pre-wrap text-sm [overflow-wrap:anywhere]">{saved && <span className="block text-xs font-medium text-[var(--color-text-muted)]">Expected result</span>}{tc.expected_result}</p>}
    {tc.steps && tc.steps.length > 0 && (
      <details open={saved || undefined} className="text-xs text-[var(--color-text-secondary)]">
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
  </>
}
