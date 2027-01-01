/**
 * Issue 986: the two colours a data-driven map may paint with.
 *
 * A map from a data key (a fix attempt's status, an agent run's status, an evidence verdict, a defect's state)
 * names a TONE; the tone carries a `hue` and an `ink`:
 *
 * - `hue` is a MARK: a dot, a fill, an icon, a border, the base of a tint. It reaches 3:1 on the card and the page.
 * - `ink` is TEXT: the word beside the dot, a figure. It reaches 4.5:1 on the card, the page and its own chip tint.
 *
 * `themeLegibility.test.ts` measures every tone in all seven themes, and `statusColourUse.test.ts` keeps the maps
 * that read this file from painting a word with a hue. Not in the first-load bundle: only route pages import it.
 */
import { RESULT_STATUS_TOKEN } from '@/components/ui/statusVocabulary'

export type Tone = 'good' | 'warn' | 'bad' | 'info' | 'neutral' | 'quiet' | 'plain'

export interface TonePaint {
  /** A mark: dot, fill, icon, border. Never text. */
  hue: string
  /** Text. */
  ink: string
}

export const TONE_PAINT: Readonly<Record<Tone, TonePaint>> = {
  // The three judgements are the result colours, read from the one status vocabulary (never spelled here).
  good: { hue: RESULT_STATUS_TOKEN.passed.hue, ink: RESULT_STATUS_TOKEN.passed.ink },
  warn: { hue: RESULT_STATUS_TOKEN.broken.hue, ink: RESULT_STATUS_TOKEN.broken.ink },
  bad: { hue: RESULT_STATUS_TOKEN.failed.hue, ink: RESULT_STATUS_TOKEN.failed.ink },
  /** In flight, or a neutral fact that is still worth a colour. */
  info: { hue: 'var(--color-accent)', ink: 'var(--ui-info-ink)' },
  /** Nothing to say either way. Its chip is a grey tint, so the word is the secondary text colour (muted read 4.3:1 there). */
  neutral: { hue: 'var(--color-text-muted)', ink: 'var(--color-text-secondary)' },
  /** Ended without a result (cancelled, unavailable). The faint colour is a mark only: as a word in a hovered table row it read 4.1:1. */
  quiet: { hue: 'var(--color-text-faint)', ink: 'var(--color-text-muted)' },
  /** A figure with no judgement on it. */
  plain: { hue: 'var(--color-text-muted)', ink: 'var(--color-text)' },
}

/** The tones that may be drawn as a chip (a word on a tint of the hue). `quiet` and `plain` are words on a surface only. */
export const CHIP_TONES = ['good', 'warn', 'bad', 'info', 'neutral'] as const
export type ChipTone = (typeof CHIP_TONES)[number]

/** The chip a tone draws: ink text on a tint of the hue, inside a border of the hue. */
export function toneChipStyle(tone: ChipTone, tintPct = 12, borderPct = 32): { color: string; background: string; border: string } {
  const { hue, ink } = TONE_PAINT[tone]
  return {
    color: ink,
    background: `color-mix(in srgb, ${hue} ${tintPct}%, transparent)`,
    border: `1px solid color-mix(in srgb, ${hue} ${borderPct}%, transparent)`,
  }
}

/** The darkest tint a chip in this file's users is drawn on (percent of the hue over the card). */
export const TONE_TINT_MAX_PCT = 16
