/** TM-7 — what the Requirements screens share: a state's chip, a requirement's outside link, and one labelled fact. */
import type { ReactNode } from 'react'
import { ExternalLink } from 'lucide-react'
import type { StatusToken } from '@/components/ui/statusVocabulary'
import type { RequirementCoverage, RequirementResult } from '@/types/requirements'
import { COVERAGE_LABELS, COVERAGE_TEXT, RESULT_LABELS, RESULT_TEXT, coverageToken, resultToken, webAddress } from './requirementMatrixModel'

function StateChip({ label, title, token, name }: { label: string; title: string; token: StatusToken; name: string }) {
  return (
    <span
      className="inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium" title={title} data-requirement-state={name}
      style={{ color: token.ink, background: token.tint, border: `1px solid ${token.border}` }}
    >
      {label}
    </span>
  )
}

export function ResultChip({ state }: { state: RequirementResult }) {
  return <StateChip label={RESULT_LABELS[state] ?? state} title={RESULT_TEXT[state] ?? ''} token={resultToken(state)} name={state} />
}

export function CoverageChip({ state }: { state: RequirementCoverage }) {
  return <StateChip label={COVERAGE_LABELS[state] ?? state} title={COVERAGE_TEXT[state] ?? ''} token={coverageToken(state)} name={state} />
}

/** A new tab for the requirement's own page; nothing when the address is not a web address. */
export function OutsideLink({ href, children, title }: { href: string | null | undefined; children?: ReactNode; title?: string }) {
  const address = webAddress(href)
  if (!address) return null
  return (
    <a
      href={address} target="_blank" rel="noopener noreferrer" title={title ?? address}
      aria-label={children ? undefined : title ?? 'Open the link'}
      className="inline-flex items-center gap-1 text-[var(--color-accent-ink)] hover:underline [overflow-wrap:anywhere]"
      onClick={(event) => event.stopPropagation()}
    >
      {children}
      <ExternalLink aria-hidden="true" className="h-3.5 w-3.5 flex-none" />
    </a>
  )
}

export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-[var(--color-text-muted)]">{label}</dt>
      <dd className="m-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">{children}</dd>
    </div>
  )
}
