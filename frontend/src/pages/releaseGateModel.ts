/**
 * The release gate card's plain lines, read from the decision's own payload (batch 8).
 *
 * D-104: the card states the numbers the verdict used. A stored decision keeps them in
 * `input_snapshot.policy_snapshot.document.thresholds` (the policy the evaluator applied, frozen with the
 * decision); the quick look publishes `go_threshold`, `no_go_threshold`, `threshold` and `no_go_floor_pct` at
 * the top of its snapshot. A number the snapshot lacks is left out, never filled in from today's defaults.
 *
 * D-142: a quick look names the policy rules it could not check (`input_snapshot.rules_not_checked`).
 */
import { DECISION_LABEL, decisionKey, decisionLabel } from '@/components/ui/statusVocabulary'
import { policyWordsIn, ruleTypeLabel } from '@/content/labels'
import { describeDowngrade } from '@/utils/passRateBands'

type Snapshot = Record<string, unknown> | null | undefined

export interface VerdictThresholds {
  go?: number
  noGo?: number
  passMin?: number
  floorPct?: number
}

function num(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : undefined
}

/** The thresholds the verdict was decided with: the frozen policy document first, else the quick look's own. */
export function verdictThresholds(snapshot: Snapshot): VerdictThresholds {
  const snap = record(snapshot)
  if (!snap) return {}
  const doc = record(record(record(snap.policy_snapshot)?.document)?.thresholds)
  if (doc) {
    const passMin = num(doc.pass_rate_minimum)
    const factor = num(doc.pass_rate_hard_floor_factor)
    return {
      go: num(doc.go_threshold),
      noGo: num(doc.no_go_threshold),
      passMin,
      floorPct: passMin != null && factor != null ? passMin * factor : undefined,
    }
  }
  return {
    go: num(snap.go_threshold),
    noGo: num(snap.no_go_threshold),
    passMin: num(snap.threshold),
    floorPct: num(snap.no_go_floor_pct),
  }
}

/** 20 → "20", 62.99999 → "63", 66.5 → "66.5". */
function fmt(n: number): string {
  return String(Number(n.toFixed(1)))
}

/** The pass-rate band edges the gate applied at read time (`pass_rate_bands` on the response; review F1). */
export interface PassRateBands {
  orange_min?: number | null
  yellow_min?: number | null
  green_min?: number | null
}

/** "Pass-rate bands: No-Go under 90%, Conditional under 95%": under orange is red (No-Go), orange is Conditional. */
export function describePassRateBands(bands: PassRateBands | null | undefined): string | null {
  const red = num(bands?.orange_min)
  const orange = num(bands?.yellow_min)
  const parts = [
    red != null ? `${DECISION_LABEL.no_go} under ${fmt(red)}%` : null,
    orange != null ? `${DECISION_LABEL.conditional} under ${fmt(orange)}%` : null,
  ].filter(Boolean)
  return parts.length ? `Pass-rate bands: ${parts.join(', ')}` : null
}

/**
 * Review F1: the sentence for a verdict the pass-rate band itself made stricter, e.g. "Held back by the
 * pass-rate band: 92.0% is under 95% (Conditional)." `null` when the band, the edge or the pass rate is unknown.
 */
export function describeBandHold(
  passRate: number | null | undefined,
  band: string | null | undefined,
  bands: PassRateBands | null | undefined,
): string | null {
  const rate = num(passRate)
  if (rate == null) return null
  const edge = band === 'red' ? num(bands?.orange_min) : band === 'orange' ? num(bands?.yellow_min) : undefined
  if (edge == null) return null
  const label = band === 'red' ? DECISION_LABEL.no_go : DECISION_LABEL.conditional
  return `Held back by the pass-rate band: ${rate.toFixed(1)}% is under ${fmt(edge)}% (${label}).`
}

/**
 * "Go under risk 20 and at 90% or more · No-Go at risk 55 or under 63%", with each missing part left out, then
 * the pass-rate bands when a policy applied them (they can floor the verdict too, review F1).
 * `null` when there is nothing to say.
 */
export function describeVerdictThresholds(snapshot: Snapshot, bands?: PassRateBands | null): string | null {
  const { go, noGo, passMin, floorPct } = verdictThresholds(snapshot)
  const goParts = [
    go != null ? `under risk ${fmt(go)}` : null,
    passMin != null ? `at ${fmt(passMin)}% or more` : null,
  ].filter(Boolean)
  const noGoParts = [
    noGo != null ? `at risk ${fmt(noGo)}` : null,
    floorPct != null ? `under ${fmt(floorPct)}%` : null,
  ].filter(Boolean)
  const segments = [
    goParts.length ? `${DECISION_LABEL.go} ${goParts.join(' and ')}` : null,
    noGoParts.length ? `${DECISION_LABEL.no_go} ${noGoParts.join(' or ')}` : null,
    describePassRateBands(bands),
  ].filter(Boolean)
  return segments.length ? segments.join(' · ') : null
}

/** The names of the policy rules a quick look could not check, in the policy's order. */
export function rulesNotChecked(snapshot: Snapshot): string[] {
  const list = record(snapshot)?.rules_not_checked
  if (!Array.isArray(list)) return []
  return list
    .map((rule) => {
      const r = record(rule)
      // A rule with no name is named by its type IN WORDS (issue 998), never by the stored `perf_regression`.
      if (typeof r?.name === 'string' && r.name.trim()) return r.name.trim()
      return typeof r?.type === 'string' && r.type.trim() ? ruleTypeLabel(r.type.trim()) : null
    })
    .filter((name): name is string => name !== null)
}

/** D-97: the read-time note a stored decision carries when a category was corrected after it. */
export interface AnalysisChanged {
  analysis_changed_since?: boolean | null
  analysis_changed_at?: string | null
}

/** Review F1: the read-time band edges and whether the band itself made the verdict stricter. */
export interface BandFloor {
  release_readiness_band?: string | null
  pass_rate_bands?: PassRateBands | null
  band_held_back?: boolean | null
}

// ── The ONE rule that decided (issue 992) ───────────────────────────────────────────────────────────────────

/** What `describeDecidingRule` reads: fields the gate response already carries. */
export interface DecidingInput extends BandFloor {
  recommendation: string
  risk_score: number
  pass_rate: number | null
  input_snapshot: Snapshot
  rule_evaluations?: ReadonlyArray<{ rule_name: string; passed: boolean; action: string; message: string }> | null
  blocking_issues?: readonly string[] | null
  human_override?: string | null
  original_recommendation?: string | null
  band_downgrades?: readonly string[] | null
}

/** `Open defects: 7 (limit: 5).` → `Open defects: 7 (limit: 5)`, stored words made readable. */
function ruleMessage(message: string): string {
  return policyWordsIn(message).trim().replace(/[.\s]+$/, '')
}

/**
 * The one rule that decided the verdict, as a sentence: "No-Go because the pass rate 61.0% is under the 63%
 * floor." The page used to print the thresholds ("Go under risk 20 … · No-Go at risk 55 or under 63%") beside
 * "Original recommendation: NO_GO (score: 35)" and leave the reader to work out which line applied.
 *
 * The order is the gate's own, newest decision first: a person's override, the pass-rate band or hard cap the
 * gate applies when it is read, then the stored evaluation (the pass-rate floor, the risk score against the
 * two lines, and last the policy rules, which only ever make a verdict stricter:
 * `policy_evaluator_service.escalate_recommendation`). `null` when the response does not say enough to name
 * one rule; the sentence is never guessed.
 */
export function describeDecidingRule(decision: DecidingInput): string | null {
  const key = decisionKey(decision.recommendation)
  if (key !== 'go' && key !== 'conditional' && key !== 'no_go') return null
  const label = DECISION_LABEL[key]
  const rate = num(decision.pass_rate)
  const risk = num(decision.risk_score)
  const snap = record(decision.input_snapshot)
  const driver = typeof snap?.verdict_driver === 'string' ? snap.verdict_driver : null
  const { go, noGo, passMin, floorPct } = verdictThresholds(decision.input_snapshot)
  const failed = (action: string) => (decision.rule_evaluations ?? []).find((rule) => !rule.passed && rule.action === action)

  // 1. A person changed it.
  const original = decision.original_recommendation
  if (decision.human_override && original && decisionKey(original) !== key) {
    return `${label} because a QA lead overrode the gate's ${decisionLabel(original)}.`
  }

  // 2. The pass-rate band or a hard cap, applied when the gate is read.
  if (decision.band_held_back) {
    const band = decision.release_readiness_band
    const edge = band === 'red' ? num(decision.pass_rate_bands?.orange_min) : band === 'orange' ? num(decision.pass_rate_bands?.yellow_min) : undefined
    if (rate != null && edge != null && rate < edge) {
      return `${label} because the pass rate ${rate.toFixed(1)}% is under the ${fmt(edge)}% pass-rate band.`
    }
    const cap = (decision.band_downgrades ?? [])[0]
    if (cap) return `${label} because a hard cap was passed (${describeDowngrade(cap)}).`
  }

  if (driver === 'scorer_failed') return `${label} because the risk model failed: this is its stand-in verdict, not a measured one.`

  if (key === 'no_go') {
    if (driver === 'pass_rate_floor' && rate != null) {
      return `${label} because the pass rate ${rate.toFixed(1)}% is under the ${floorPct != null ? `${fmt(floorPct)}% ` : ''}floor.`
    }
    if (risk != null && noGo != null && risk >= noGo) {
      return `${label} because the risk score ${fmt(risk)} is at or above ${fmt(noGo)} (lower is better).`
    }
    const block = failed('BLOCK')
    if (block) return `${label} because the rule "${block.rule_name}" failed: ${ruleMessage(block.message)}.`
    const issue = (decision.blocking_issues ?? [])[0]
    return issue ? `${label} because of a blocking issue: ${issue.trim().replace(/[.\s]+$/, '')}.` : null
  }

  if (key === 'conditional') {
    if (risk != null && go != null && risk >= go) {
      return `${label} because the risk score ${fmt(risk)} is ${fmt(go)} or more: ${DECISION_LABEL.go} is under ${fmt(go)} (lower is better).`
    }
    if (rate != null && passMin != null && (driver === 'pass_rate_below_threshold' || rate < passMin)) {
      return `${label} because the pass rate ${rate.toFixed(1)}% is under the ${fmt(passMin)}% needed for ${DECISION_LABEL.go}.`
    }
    const warn = failed('WARN')
    return warn ? `${label} because the rule "${warn.rule_name}" warned: ${ruleMessage(warn.message)}.` : null
  }

  // Go: every line was cleared; say the two the gate reads first.
  const cleared = [
    risk != null && go != null && risk < go ? `the risk score ${fmt(risk)} is under ${fmt(go)}` : null,
    rate != null && passMin != null && rate >= passMin ? `the pass rate ${rate.toFixed(1)}% is at ${fmt(passMin)}% or more` : null,
  ].filter(Boolean)
  return cleared.length ? `${label} because ${cleared.join(' and ')}.` : null
}
