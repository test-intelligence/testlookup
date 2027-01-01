import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { clsx } from 'clsx'
import { DECISION_LABEL } from './statusVocabulary'

export type BannerState = 'go' | 'conditional' | 'no_go' | 'pending' | 'ok' | 'warn' | 'fail'

export interface BannerFact {
  label: string
  value: ReactNode
}

/**
 * The pill's words and hue per state: the word carries the meaning, the hue
 * repeats it. Sentence case (W29a UIX-03); the three decisions read the one
 * vocabulary (Go / Conditional / No-Go).
 */
export const BANNER_STATES: Record<BannerState, { word: string; hue: string }> = {
  go: { word: DECISION_LABEL.go, hue: 'var(--status-passed)' },
  ok: { word: 'OK', hue: 'var(--status-passed)' },
  conditional: { word: DECISION_LABEL.conditional, hue: 'var(--status-broken)' },
  warn: { word: 'Warning', hue: 'var(--status-broken)' },
  no_go: { word: DECISION_LABEL.no_go, hue: 'var(--status-failed)' },
  fail: { word: 'Failing', hue: 'var(--status-failed)' },
  pending: { word: 'Pending', hue: 'var(--color-text-muted)' },
}

/** The pill's text: the state's hue mixed toward the body text (the -ink rule), legible on its tint. */
const bannerInk = (hue: string): string => `color-mix(in srgb, ${hue} 75%, var(--color-text))`

const MAX_FACTS = 4

/**
 * A one-line verdict (UX redesign P0): a state pill, two to four facts, and one
 * link. About 44 px tall; it replaces the page-local verdict cards above a
 * page's primary content. A page has a StatusBanner OR a KpiStrip there, not
 * both.
 */
export default function StatusBanner({
  state,
  pillLabel,
  title,
  facts,
  action,
  className,
}: {
  state: BannerState
  /**
   * The pill's words when the state's own word would misname the verdict: a
   * library health "At risk" is not a FAILING build. The hue stays the state's.
   */
  pillLabel?: string
  /** Optional words after the pill, e.g. the release name. */
  title?: ReactNode
  facts: readonly BannerFact[]
  action?: { label: string; href?: string; onClick?: () => void }
  className?: string
}) {
  const { word: stateWord, hue } = BANNER_STATES[state]
  const word = pillLabel ?? stateWord
  if (import.meta.env.DEV && facts.length > MAX_FACTS) {
    console.warn(`StatusBanner: ${facts.length} facts given; it shows at most ${MAX_FACTS}.`)
  }
  return (
    <div
      data-status-banner={state}
      className={clsx(
        'flex min-h-11 flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border px-4 py-2 text-sm',
        className,
      )}
      style={{ borderColor: `color-mix(in srgb, ${hue} 40%, var(--color-border))`, background: `color-mix(in srgb, ${hue} 8%, var(--color-bg-card))` }}
    >
      <span
        data-banner-pill=""
        className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-semibold tracking-wide"
        style={{ color: bannerInk(hue), background: `color-mix(in srgb, ${hue} 14%, transparent)` }}
      >
        <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full" style={{ background: hue }} />
        {word}
      </span>
      {/* A string title gives way before the link wraps: its flex basis is 17em, so the row breaks as if the title
          were at most that wide, and the title then grows back to its own width where the line has room. On
          /releases at 1280 px "2026.11 is blocked — was due Wednesday" left the banner ~2 px on CI's fonts; the
          W29b 12 px pill took them and "Open 2026.11 →" wrapped to a second line (+15 px). Now the title loses
          its last letters (the whole of it is the hover text) and the banner keeps one line. A title of 17em or
          less never truncates, so the banners whose link already wraps (Overview, Failures, Runs) keep their
          lines; a node title is the page's own layout and is drawn as before. */}
      {title &&
        (typeof title === 'string' ? (
          <span
            data-banner-title=""
            title={title}
            className="min-w-0 max-w-max flex-[1_1_17em] truncate font-medium text-[var(--color-text)]"
          >
            {title}
          </span>
        ) : (
          <span className="font-medium text-[var(--color-text)]">{title}</span>
        ))}
      {facts.slice(0, MAX_FACTS).map((fact) => (
        <span key={fact.label} data-banner-fact="" className="text-[var(--color-text-secondary)]">
          {fact.label} <span className="font-semibold tabular-nums text-[var(--color-text)]">{fact.value}</span>
        </span>
      ))}
      {action && (
        <span className="ml-auto">
          {action.href ? (
            <Link to={action.href} className="font-medium text-[var(--color-accent-ink)] hover:underline">
              {action.label} →
            </Link>
          ) : (
            <button type="button" onClick={action.onClick} className="font-medium text-[var(--color-accent-ink)] hover:underline">
              {action.label} →
            </button>
          )}
        </span>
      )}
    </div>
  )
}
