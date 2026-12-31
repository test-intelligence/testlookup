/**
 * The ONE scale for every 0 to 100 score in the product (issue 992).
 *
 * Before this module each page kept its own edges, and they disagreed:
 *   - the headline meters of Runs, Failures, Coverage and Trends banded at 33 / 66;
 *   - Defects ("Queue health") banded at 33 / 70, for its meter AND its verdict;
 *   - the dimension tiles under those meters banded at 33 / 70 on four pages and 40 / 70 on Coverage;
 *   - the risk score drew 0 / 30 / 70 on Run analysis and 20 / 55 on the gate page.
 * A 68 was "Stable" on one page and "At risk" on the next.
 *
 * TWO KINDS, AND ONLY TWO
 *   health: higher is better. Edges 33 and 66, the set printed under four of the five headline meters.
 *   risk:   lower is better. Edges 20 and 55, the gate's own lines (`criticality_service._GO_THRESHOLD` /
 *           `_NO_GO_THRESHOLD`): under 20 is Go, 55 and up is No-Go. A policy can move those two lines for a
 *           project; the page that knows the policy's numbers passes them (`riskBands(go, noGo)`).
 * A lower-is-better score is named "Risk …" and prints "lower is better" beside its number, so a reader
 * never has to guess which end is good. Nothing here changes how a score is computed.
 */
import type { GaugeBands, GaugeDirection, GaugeTick } from './gaugeBar.model'
import { toneForValue } from './gaugeBar.model'

export type ScoreKind = 'health' | 'risk'

/** Every health score: 0 to 32 is the bad band, 33 to 65 the middle, 66 to 100 the good one. */
export const HEALTH_SCORE_BANDS: GaugeBands = { direction: 'higher-is-better', thresholds: [33, 66] }

/** The risk score: under 20 is the good band (Go), 20 to 54 the middle (Conditional), 55 and up the bad one (No-Go). */
export const RISK_SCORE_BANDS: GaugeBands = { direction: 'lower-is-better', thresholds: [20, 55] }

export const SCORE_BANDS: Readonly<Record<ScoreKind, GaugeBands>> = {
  health: HEALTH_SCORE_BANDS,
  risk: RISK_SCORE_BANDS,
}

/** The words printed beside a score's number. */
export const SCORE_DIRECTION_TEXT: Readonly<Record<GaugeDirection, string>> = {
  'higher-is-better': 'higher is better',
  'lower-is-better': 'lower is better',
}

export function scoreDirectionText(kind: ScoreKind): string {
  return SCORE_DIRECTION_TEXT[SCORE_BANDS[kind].direction]
}

/** The band a score is in, as a tone. The same answer on every page. */
export type ScoreBand = 'good' | 'warn' | 'bad'

export function scoreBand(score: number, kind: ScoreKind = 'health'): ScoreBand {
  const tone = toneForValue(score, SCORE_BANDS[kind])
  return tone === 'good' || tone === 'warn' ? tone : 'bad'
}

/** A health score's band: `good` from 66, `warn` from 33, else `bad`. */
export function healthBand(score: number): ScoreBand {
  return scoreBand(score, 'health')
}

/** A risk score's band: `bad` from 55, `warn` from 20, else `good`. */
export function riskBand(score: number): ScoreBand {
  return scoreBand(score, 'risk')
}

/**
 * The three band names of a score, in the order of the scale (left to right, 0 first). A page may keep its own
 * words for the bands ("Stable", "Healthy"); the edges are never the page's.
 */
export type BandNames = readonly [low: string, middle: string, high: string]

/** Health, left to right: the bad band first. */
export const HEALTH_BAND_NAMES: BandNames = ['Blocked', 'At risk', 'Healthy']
/** Risk, left to right: the good band first. The words are the gate's verdicts. */
export const RISK_BAND_NAMES: BandNames = ['Go', 'Conditional', 'No-Go']

/** The name of the band a score is in. */
export function scoreBandName(score: number, kind: ScoreKind = 'health', names?: BandNames): string {
  const [low, middle, high] = names ?? (kind === 'risk' ? RISK_BAND_NAMES : HEALTH_BAND_NAMES)
  const [lo, hi] = SCORE_BANDS[kind].thresholds
  return score >= hi ? high : score >= lo ? middle : low
}

/** The scale under a meter: each band's name at the edge where it starts, then the end of the scale. */
export function scoreTicks(kind: ScoreKind = 'health', names?: BandNames): readonly GaugeTick[] {
  const [low, middle, high] = names ?? (kind === 'risk' ? RISK_BAND_NAMES : HEALTH_BAND_NAMES)
  const [lo, hi] = SCORE_BANDS[kind].thresholds
  return [{ value: 0, label: low }, { value: lo, label: middle }, { value: hi, label: high }, { value: 100 }]
}

/**
 * The risk bands of a policy whose two lines differ from the defaults. Either line missing or out of order:
 * the default bands (a scale is never drawn from half a policy).
 */
export function riskBands(goBelow: number | null | undefined, noGoFrom: number | null | undefined): GaugeBands {
  if (typeof goBelow !== 'number' || typeof noGoFrom !== 'number') return RISK_SCORE_BANDS
  if (!Number.isFinite(goBelow) || !Number.isFinite(noGoFrom) || goBelow >= noGoFrom) return RISK_SCORE_BANDS
  return { direction: 'lower-is-better', thresholds: [goBelow, noGoFrom] }
}

// ── Confidence ──────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Confidence is a PERCENTAGE everywhere. The API sends it three ways (0.71, 71, "71%"); a value of 1 or under
 * is a fraction. `null` when there is none.
 */
export function confidencePercent(value: number | string | null | undefined): number | null {
  const n = typeof value === 'string' ? Number(value.replace('%', '')) : value
  if (typeof n !== 'number' || !Number.isFinite(n)) return null
  const pct = n <= 1 ? n * 100 : n
  return Math.round(Math.max(0, Math.min(100, pct)))
}

export type ConfidenceLevel = 'high' | 'medium' | 'low'

/** High from 80%, medium from 60%: the edges `AIAnalysisPanel` already used for its chip. */
export const CONFIDENCE_LEVEL_EDGES = { high: 80, medium: 60 } as const

export function confidenceLevel(percent: number): ConfidenceLevel {
  return percent >= CONFIDENCE_LEVEL_EDGES.high ? 'high' : percent >= CONFIDENCE_LEVEL_EDGES.medium ? 'medium' : 'low'
}

/** "Confidence: high" or, with room, "Confidence: high (82%)". Never a bare "high". */
export function confidenceText(level: string | null | undefined, percent?: number | null): string {
  const word = String(level ?? '').trim().toLowerCase()
  const known = word === 'high' || word === 'medium' || word === 'low' ? word : percent != null ? confidenceLevel(percent) : ''
  if (!known) return percent != null ? `Confidence: ${percent}%` : 'Confidence: not measured'
  return percent != null ? `Confidence: ${known} (${percent}%)` : `Confidence: ${known}`
}
