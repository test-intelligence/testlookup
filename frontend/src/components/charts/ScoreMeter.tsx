/**
 * The one score component (issue 992): a 0 to 100 score with its name, its number, WHICH END IS GOOD in words,
 * the band it is in, and the scale with the shared band edges under the bar.
 *
 * Six pages each drew this block by hand (Runs, Failures, Coverage, Trends, Defects, Run analysis) and their
 * edges and directions disagreed; `scoreScale.ts` says how. A page now passes the score and its own words;
 * the edges, the direction text and the scale are this component's and cannot differ between pages.
 *
 *   <ScoreMeter kind="health" label="Pipeline health" score={72} bandNames={['Blocked', 'At risk', 'Stable']} />
 *   <ScoreMeter kind="risk" label="Risk score" score={35} />      prints "lower is better"
 *
 * `score={null}` is "not measured": a dash and an empty track, never a 0.
 */
import type { ReactNode } from 'react'

import GaugeBar from './GaugeBar'
import type { GaugeBarVariant, GaugeTone } from './gaugeBar.model'
import {
  SCORE_BANDS, scoreBand, scoreBandName, scoreDirectionText, scoreTicks, type BandNames, type ScoreBand, type ScoreKind,
} from './scoreScale'

/** The colours a page's verdict theme gives the number and the pill (CSS values: tokens, never hex). */
export interface ScoreMeterTheme {
  meter: string
  pillBg: string
  pillBd: string
  pillFg: string
}

const BAND_THEME: Readonly<Record<ScoreBand | 'none', ScoreMeterTheme>> = {
  good: { meter: 'var(--status-passed-ink)', pillBg: 'var(--status-passed-bg)', pillBd: 'var(--status-passed-bd)', pillFg: 'var(--status-passed-ink)' },
  warn: { meter: 'var(--status-broken-ink)', pillBg: 'var(--status-broken-bg)', pillBd: 'var(--status-broken-bd)', pillFg: 'var(--status-broken-ink)' },
  bad: { meter: 'var(--status-failed-ink)', pillBg: 'var(--status-failed-bg)', pillBd: 'var(--status-failed-bd)', pillFg: 'var(--status-failed-ink)' },
  none: { meter: 'var(--color-text-muted)', pillBg: 'var(--color-bg-secondary)', pillBd: 'var(--color-border)', pillFg: 'var(--color-text-muted)' },
}

const BAND_TONE: Readonly<Record<ScoreBand, GaugeTone>> = { good: 'good', warn: 'warn', bad: 'bad' }

export interface ScoreMeterProps {
  /** `health`: higher is better. `risk`: lower is better, and the label must say "Risk". */
  kind: ScoreKind
  /** The score's name, above the number and as the bar's accessible name. */
  label: string
  /** 0 to 100, or `null` when it was not measured. */
  score: number | null
  /** The page's words for the three bands, left to right on the scale. Default: the kind's own. */
  bandNames?: BandNames
  /**
   * What the pill says. Default: the name of the band the score is in. A page whose verdict is more than the
   * score's band (a release blocked by a P0 at a healthy score) passes its verdict word or its own chip.
   */
  pill?: ReactNode
  /** The pill's words for the bar's accessible value when `pill` is not text. */
  pillText?: string
  /** The page's verdict colours. Default: the colours of the band the score is in. */
  theme?: ScoreMeterTheme
  /** The bar's tone when the page's verdict, not the band, colours it. */
  tone?: GaugeTone
  /** `marker`: the whole track is the scale and a ring marks the score. `fill` (default): the bar fills to it. */
  variant?: GaugeBarVariant
  className?: string
}

export default function ScoreMeter({
  kind, label, score, bandNames, pill, pillText, theme, tone, variant = 'fill', className,
}: ScoreMeterProps) {
  const measured = score !== null && Number.isFinite(score)
  const shown = measured ? Math.max(0, Math.min(100, Math.round(score))) : null
  const band = shown === null ? null : scoreBand(shown, kind)
  const bandName = shown === null ? 'Not measured' : scoreBandName(shown, kind, bandNames)
  const colours = theme ?? BAND_THEME[band ?? 'none']
  const pillWords = typeof pill === 'string' ? pill : pillText ?? bandName
  const direction = scoreDirectionText(kind)
  return (
    <div
      className={className}
      data-score-meter={kind}
      data-score-band={band ?? 'none'}
      data-score-edges={SCORE_BANDS[kind].thresholds.join(',')}
    >
      <div className="eyebrow uppercase text-[var(--color-text-muted)] mb-1.5">{label}</div>
      <div className="flex items-end justify-between gap-2">
        <div>
          <span
            data-score-value=""
            className="font-bold tabular-nums leading-none"
            style={{ fontSize: 'var(--text-display-lg)', color: colours.meter, letterSpacing: '-0.02em' }}
          >
            {shown ?? '—'}
          </span>
          <span className="text-sm text-[var(--color-text-muted)] ml-1">/ 100</span>
          <span data-score-direction={SCORE_BANDS[kind].direction} className="ml-2 text-xs text-[var(--color-text-muted)]">
            {direction}
          </span>
        </div>
        {pill !== undefined && typeof pill !== 'string' ? pill : (
          <span
            data-score-pill=""
            className="inline-flex items-center px-2.5 py-1 rounded-full text-2xs font-semibold"
            style={{ background: colours.pillBg, border: `1px solid ${colours.pillBd}`, color: colours.pillFg }}
          >
            {pillWords}
          </span>
        )}
      </div>
      <GaugeBar
        className="mt-3"
        variant={variant}
        gradient={kind}
        tone={variant === 'marker' ? tone ?? (band ? BAND_TONE[band] : 'neutral') : tone}
        value={shown}
        label={label}
        valueText={shown === null ? undefined : `${shown} of 100, ${pillWords}`}
        ticks={scoreTicks(kind, bandNames)}
      />
    </div>
  )
}
