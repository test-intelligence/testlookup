/**
 * The words the release page uses for a gate verdict and an evaluation
 * (REL-01): one definition for the card's Evaluate, the toolbar's Evaluate
 * all, the gate panel and the phase chips. Pure: no fetching.
 */
import { DECISION_LABEL } from '@/components/ui/statusVocabulary'
import { mapVerdict } from './mapping'
import type { ReleaseGateEvaluationResult } from '@/services/releasesService'

/**
 * `GO` -> "Go" (the one decision vocabulary, W29a UIX-03: Go / Conditional /
 * No-Go); an unknown word reads "Not evaluated", never a pass.
 */
export function verdictWord(verdict: string): string {
  switch (mapVerdict(verdict)) {
    case 'go': return DECISION_LABEL.go
    case 'no_go': return DECISION_LABEL.no_go
    case 'conditional': return DECISION_LABEL.conditional
    default: return 'Not evaluated'
  }
}

/** `82.456` -> `"82.5%"`; `null` (not measured) -> `"—"`, never 0. */
export function percent(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(1)}%`
}

/** A signed delta: `+3`, `-2`, `+0`; with `digits`, `+1.5`. */
export function signed(value: number, digits = 0): string {
  return `${value < 0 ? '-' : '+'}${Math.abs(value).toFixed(digits)}`
}

const items = (n: number) => `${n} blocking item${n === 1 ? '' : 's'}`

// Retention can remove a test before its name is resolved. Keep the count
// in that case and leave the audit fingerprint out of the notification.
export function blockerHint(result: { blocking_reasons_display?: string[] }): string {
  const first = result.blocking_reasons_display?.[0]?.trim()
  if (!first || /::[0-9a-f]{16}\b/i.test(first)) return ''
  return ` · ${first.length > 160 ? first.slice(0, 159) + '…' : first}`
}

/** The toast after one release was evaluated, quoting the recorded verdict. */
export function evaluationToast(name: string, result: ReleaseGateEvaluationResult): string {
  const blocking = result.blocking_reasons ?? []
  switch (mapVerdict(result.verdict)) {
    case 'go':
      return `${name}: Go — pass rate ${percent(result.scorecard?.pass_rate)} over ${result.scorecard?.evidence_count ?? 0} tests`
    case 'no_go':
      return `${name}: No-Go — ${items(blocking.length)}${blockerHint(result)}`
    case 'conditional':
      return `${name}: ${DECISION_LABEL.conditional} — ${items(blocking.length)}${blockerHint(result)}`
    default: {
      const reason = result.scorecard?.insufficient_reason || blocking[0] || 'the server gave no reason'
      return `${name}: Not evaluated — ${reason}`
    }
  }
}

/** The toast after "Evaluate all in progress" ran every release. */
export function evaluateAllToast(verdicts: string[]): string {
  const n = verdicts.length
  const go = verdicts.filter(v => mapVerdict(v) === 'go').length
  const noGo = verdicts.filter(v => mapVerdict(v) === 'no_go').length
  // Nothing records CONDITIONAL_GO today; a future writer's verdicts are
  // counted as what they are, not as "not evaluated".
  const conditional = verdicts.filter(v => mapVerdict(v) === 'conditional').length
  const rest = n - go - noGo - conditional
  return `Evaluated ${n} release${n === 1 ? '' : 's'}: ${go} Go, ${noGo} No-Go, `
    + `${conditional ? `${conditional} ${DECISION_LABEL.conditional}, ` : ''}${rest} not evaluated.`
}

/** The toast when some evaluations of "Evaluate all" failed. */
export function evaluateAllPartialToast(succeeded: number, total: number, failed: number, firstDetail: string): string {
  return `Evaluated ${succeeded} of ${total} releases; ${failed} failed — ${firstDetail}`
}
