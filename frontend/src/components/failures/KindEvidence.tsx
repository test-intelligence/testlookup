/**
 * Failure-kind badge + evidence popover (AI-4).
 *
 * The kind triad (US-9.1/9.2) comes from the failure analysis, which is often
 * the rules engine, so no surface calls it "AI-classified" (D-47); the basis
 * chip in the panel says how the kind was set. AI-4 upgrades the
 * badge with an on-demand evidence popover: the deterministic checklist
 * (memory recall, infra shape, history pattern, status signal, classifier)
 * that backs the kind, with per-check verdicts and the confidence basis
 * ('human-corrected' when pinned by a correction, 'estimated' otherwise —
 * mirrors backend/app/services/kind_evidence.py).
 *
 * Evidence is fetched lazily — only when the popover opens — via
 * useKindEvidence (SWR), keyed by test_case_id (run-detail rows) or
 * project + fingerprint (/failures aggregates).
 */
import { useEffect, useRef, useState } from 'react'
import AISuggestion from '@/components/ai/AISuggestion'
import { kindDef } from '@/utils/failureKind'
import { TONE_PAINT, type Tone } from '@/components/ui/tonePaint'
import { useKindEvidence } from '@/hooks/useMetrics'
import type { KindEvidence, KindEvidenceCheck } from '@/types/analytics'

/** Compact pill for a failure kind. Its colour is the one taxonomy map's
 *  (`failureKindColor`, via `kindDef`), drawn as a MARK — the dot, the tint
 *  and the border — beside NEUTRAL words (W29a UIX-02: a series colour is a
 *  >= 3:1 mark, not 4.5:1 text). */
export function FailureKindBadge({ kind, compact }: { kind: string | null | undefined; compact?: boolean }) {
  const d = kindDef(kind)
  return (
    <span
      // The label style (W29b UIX-04b: .eyebrow, 11 px / 600 / uppercase; the badge was 9.5 / 10 px).
      className="eyebrow inline-flex items-center gap-1 rounded-full uppercase whitespace-nowrap"
      style={{
        padding: compact ? '1px 6px' : '2px 8px',
        background: `color-mix(in srgb, ${d.color} 14%, transparent)`,
        border: `1px solid color-mix(in srgb, ${d.color} 35%, transparent)`,
        color: 'var(--color-text-secondary)',
      }}
      title={`Failure kind: ${d.label} — ${d.desc}`}
    >
      <span aria-hidden className="inline-block w-1.5 h-1.5 rounded-full" style={{ background: d.color }} />
      {d.label}
    </span>
  )
}

/** Fixed display labels for the checklist checks (backend vocabulary). */
export const KIND_CHECK_LABELS: Record<string, string> = {
  memory_recall: 'Memory recall',
  infra_shape: 'Infra shape',
  history_pattern: 'History pattern',
  status_signal: 'Status signal',
  classifier: 'Classifier',
}

// Issue 986: the sign and the word are text, so both take the tone's ink (the bright hue missed 4.5:1).
const VERDICT_STYLES: Record<string, { symbol: string; tone: Tone; label: string }> = {
  supports: { symbol: '✓', tone: 'good', label: 'supports' },
  contradicts: { symbol: '✗', tone: 'bad', label: 'contradicts' },
  neutral: { symbol: '·', tone: 'neutral', label: 'neutral' },
  unavailable: { symbol: '—', tone: 'quiet', label: 'unavailable' },
}

function EvidenceCheckRow({ row }: { row: KindEvidenceCheck }) {
  const style = VERDICT_STYLES[row.verdict] ?? VERDICT_STYLES.neutral
  const ink = TONE_PAINT[style.tone].ink
  return (
    <li className="flex items-start gap-2 py-1" data-testid={`kind-check-${row.check}`}>
      <span
        aria-label={style.label}
        className="w-4 text-center text-2xs font-bold shrink-0"
        style={{ color: ink }}
      >
        {style.symbol}
      </span>
      <span className="min-w-0">
        <span className="text-2xs font-semibold text-[var(--color-text)]">
          {KIND_CHECK_LABELS[row.check] ?? row.check}
        </span>
        <span data-check-verdict={row.verdict} className="text-2xs" style={{ color: ink, marginLeft: 6 }}>
          {style.label}
        </span>
        <p className="text-2xs text-[var(--color-text-muted)] m-0 mt-0.5">{row.detail}</p>
      </span>
    </li>
  )
}

export function KindEvidencePanel({ evidence }: { evidence: KindEvidence }) {
  return (
    <div data-testid="kind-evidence-panel">
      {/* US-15.1: the header row this panel pioneered now lives in the
          shared AISuggestion chrome — same badge / basis chip / confidence
          contract as every other AI surface. */}
      <AISuggestion
        bare
        badgeText="Classified"
        badgeTitle="Kinds are derived by the failure analyzer from its category verdict and the failure shape — corrections feed the training loop."
        label={<FailureKindBadge kind={evidence.kind} compact />}
        confidence={evidence.confidence}
        confidenceBasis={evidence.confidence_basis}
      >
        <ul className="list-none m-0 p-0">
          {evidence.checks.map(row => (
            <EvidenceCheckRow key={row.check} row={row} />
          ))}
        </ul>
      </AISuggestion>
    </div>
  )
}

/**
 * Kind badge that opens the evidence checklist on click. Falls back to the
 * plain badge when no lookup key is available or no evidence exists.
 */
export function KindBadgeWithEvidence({
  kind,
  testFingerprint,
  testCaseId,
  compact,
}: {
  kind: string | null | undefined
  testFingerprint?: string | null
  testCaseId?: string | null
  compact?: boolean
}) {
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLSpanElement>(null)
  const { data, isLoading } = useKindEvidence({ testFingerprint, testCaseId }, open)

  useEffect(() => {
    if (!open) return
    const onDocClick = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [open])

  const hasLookup = Boolean(testCaseId || testFingerprint)
  if (!hasLookup) return <FailureKindBadge kind={kind} compact={compact} />

  return (
    <span ref={containerRef} className="relative inline-flex">
      <button
        type="button"
        aria-expanded={open}
        aria-label="Show failure-kind evidence"
        className="bg-transparent border-0 p-0 m-0 cursor-pointer inline-flex"
        onClick={e => {
          // Rows hosting the badge often navigate on click — the popover
          // toggle must not bubble into that.
          e.stopPropagation()
          setOpen(o => !o)
        }}
      >
        <FailureKindBadge kind={kind} compact={compact} />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Failure-kind evidence checklist"
          className="absolute z-50 rounded-xl shadow-lg"
          onClick={e => e.stopPropagation()}
          style={{
            top: 'calc(100% + 6px)',
            right: 0,
            width: 320,
            maxWidth: '80vw',
            background: 'var(--color-bg-card)',
            border: '1px solid var(--color-border)',
            padding: '10px 12px',
            textAlign: 'left',
          }}
        >
          {isLoading && (
            <p className="text-2xs text-[var(--color-text-muted)] m-0">Loading evidence…</p>
          )}
          {!isLoading && data?.kind_evidence && <KindEvidencePanel evidence={data.kind_evidence} />}
          {!isLoading && data && !data.kind_evidence && (
            <p className="text-2xs text-[var(--color-text-muted)] m-0">
              No analysis evidence recorded for this failure yet — the kind shown is derived
              from the stored category only.
            </p>
          )}
        </div>
      )}
    </span>
  )
}
