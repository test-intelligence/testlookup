/**
 * W29a UIX-01 / UIX-03 / UIX-07: TEXT legibility of the new token families, in
 * every theme of the registry, computed from `index.css` itself.
 *
 * Resolved the way a browser resolves them on <html>: every rule whose
 * selector is `:root` or exactly `[data-theme="<id>"]` applies, in source
 * order (equal specificity: the later rule wins — so the derived `:root` beats
 * the theme block and the light-theme rule placed after it beats the `:root`);
 * `var(--x)` follows the same map; `color-mix(in srgb, A p%, B)` interpolates
 * channel by channel; `transparent` is the card the colour is painted over.
 * WCAG 2.2 contrast; 4.5:1 is the body-text floor.
 */
import { beforeAll, describe, expect, it } from 'vitest'
import { LIGHT_THEMES, THEME_IDS, type ThemeId } from '@/store/themeStore'
import { readSourceFile } from './readSourceFile'
import { CHIP_TONES, TONE_PAINT, TONE_TINT_MAX_PCT, type Tone, type TonePaint } from '@/components/ui/tonePaint'

type Rgb = [number, number, number]

let css = ''
beforeAll(async () => {
  css = (await readSourceFile('src/index.css')).replace(/\/\*[\s\S]*?\*\//g, '')
})

/** The custom properties a theme resolves on <html>, in cascade order. */
function declarationsOf(theme: ThemeId): Map<string, string> {
  const out = new Map<string, string>()
  for (const rule of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selectors = rule[1].split(',').map((s) => s.trim())
    if (!selectors.some((s) => s === ':root' || s === `[data-theme="${theme}"]`)) continue
    for (const decl of rule[2].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out.set(decl[1], decl[2].trim())
  }
  return out
}

/** The top-level comma split of a function's arguments. */
function args(inner: string): string[] {
  const out: string[] = []
  let depth = 0
  let from = 0
  for (let i = 0; i < inner.length; i++) {
    if (inner[i] === '(') depth++
    else if (inner[i] === ')') depth--
    else if (inner[i] === ',' && depth === 0) {
      out.push(inner.slice(from, i).trim())
      from = i + 1
    }
  }
  out.push(inner.slice(from).trim())
  return out
}

const rgbOfHex = (hex: string): Rgb => {
  const h = hex.length === 4 ? `#${hex[1]}${hex[1]}${hex[2]}${hex[2]}${hex[3]}${hex[3]}` : hex
  return [1, 3, 5].map((i) => Number.parseInt(h.slice(i, i + 2), 16)) as Rgb
}

function resolver(theme: ThemeId) {
  const tokens = declarationsOf(theme)
  const resolve = (expr: string, seen: string[] = []): Rgb => {
    const e = expr.trim()
    if (e === 'transparent') return resolve('var(--color-bg-card)', seen)
    if (e === 'white') return [255, 255, 255]
    if (e === 'black') return [0, 0, 0]
    if (/^#[0-9a-fA-F]{3}$|^#[0-9a-fA-F]{6}$/.test(e)) return rgbOfHex(e)
    const v = /^var\((--[\w-]+)\)$/.exec(e)
    if (v) {
      expect(seen, `a var() cycle through ${v[1]} in ${theme}`).not.toContain(v[1])
      const value = tokens.get(v[1])
      expect(value, `${v[1]} in the ${theme} theme`).toBeDefined()
      return resolve(value ?? '', [...seen, v[1]])
    }
    const m = /^color-mix\(in srgb,(.*)\)$/.exec(e)
    expect(m, `a colour expression the resolver reads: ${e}`).not.toBeNull()
    const [a, b] = args(m?.[1] ?? '')
    const pa = /^(.*)\s(\d+(?:\.\d+)?)%$/.exec(a)
    expect(pa, `a percentage on the first colour of ${e}`).not.toBeNull()
    const share = Number(pa?.[2]) / 100
    const ca = resolve(pa?.[1] ?? '', seen)
    const cb = resolve(b, seen)
    return ca.map((c, i) => c * share + cb[i] * (1 - share)) as Rgb
  }
  return resolve
}

function luminance([r, g, b]: Rgb): number {
  const lin = (c: number) => {
    const s = c / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
}

function contrast(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

const STATUSES = ['passed', 'failed', 'broken', 'skipped', 'flaky'] as const
const SURFACES = ['--color-bg-card', '--color-bg', '--color-bg-secondary', '--color-bg-hover'] as const
const TEXT_FLOOR = 4.5

describe('the registry the suite walks', () => {
  it('is seven themes, two of them light', () => {
    expect(THEME_IDS).toHaveLength(7)
    expect([...LIGHT_THEMES].sort()).toEqual(['lab', 'paper'])
  })
})

describe.each(THEME_IDS)('%s', (theme) => {
  it('every --status-<s>-ink reads >= 4.5:1 on its own tint over the card, and on the four surfaces', () => {
    const resolve = resolver(theme)
    for (const s of STATUSES) {
      const ink = resolve(`var(--status-${s}-ink)`)
      expect(contrast(ink, resolve(`var(--status-${s}-bg)`)), `${s} ink on its tint`).toBeGreaterThanOrEqual(TEXT_FLOOR)
      for (const surface of SURFACES) {
        expect(contrast(ink, resolve(`var(${surface})`)), `${s} ink on ${surface}`).toBeGreaterThanOrEqual(TEXT_FLOOR)
      }
    }
  })

  it('--ui-info-ink reads >= 4.5:1 on --ui-info-bg', () => {
    const resolve = resolver(theme)
    expect(contrast(resolve('var(--ui-info-ink)'), resolve('var(--ui-info-bg)'))).toBeGreaterThanOrEqual(TEXT_FLOOR)
  })

  it('the destructive button text reads >= 4.5:1 on its fill', () => {
    const resolve = resolver(theme)
    expect(contrast(resolve('var(--color-btn-danger-text)'), resolve('var(--color-btn-danger-bg)'))).toBeGreaterThanOrEqual(TEXT_FLOOR)
  })

  // W29b UIX-05: the one-measure colour. A label sits ON the tint (the uncategorised cluster bubbles, no halo);
  // the measure itself is a mark (a bar, an edge), so 3:1 on the card.
  it('--color-text reads >= 4.5:1 on --chart-measure-tint, and --chart-measure is >= 3:1 on the card', () => {
    const resolve = resolver(theme)
    expect(contrast(resolve('var(--color-text)'), resolve('var(--chart-measure-tint)')), 'text on the measure tint').toBeGreaterThanOrEqual(TEXT_FLOOR)
    expect(contrast(resolve('var(--chart-measure)'), resolve('var(--color-bg-card)')), 'the measure on the card').toBeGreaterThanOrEqual(3)
    expect(resolve('var(--chart-measure)')).toEqual(resolve('var(--chart-series-2)'))
  })

  it('a solid status fill carries --color-text-on-status (count bubbles, stacked-bar segments)', () => {
    const resolve = resolver(theme)
    expect(resolve('var(--color-text-on-status)')).toEqual(resolve('var(--color-bg-card)'))
  })

  if (LIGHT_THEMES.has(theme)) {
    it('(light) white reads >= 4.5:1 on the primary button, and the danger button is SOLID failed', () => {
      const resolve = resolver(theme)
      expect(contrast([255, 255, 255], resolve('var(--color-btn-primary-bg)'))).toBeGreaterThanOrEqual(TEXT_FLOOR)
      expect(resolve('var(--color-btn-danger-bg)')).toEqual(resolve('var(--status-failed)'))
    })
  } else {
    it('(dark) the danger button keeps the failed tint', () => {
      const resolve = resolver(theme)
      expect(resolve('var(--color-btn-danger-bg)')).toEqual(resolve('var(--status-failed-bg)'))
    })
  }
})

// W29a OR-06 (Paper) and W29c UIX-12 (Lab, the audit's Story 12): muted text is body text in every light theme.
describe.each(THEME_IDS.filter((id) => LIGHT_THEMES.has(id)))('%s (light): muted text', (theme) => {
  it('reads >= 4.5:1 on the card, the page, the secondary well, the input and the hover surface', () => {
    const resolve = resolver(theme)
    for (const surface of [...SURFACES, '--color-bg-input'] as const) {
      expect(contrast(resolve('var(--color-text-muted)'), resolve(`var(${surface})`)), surface).toBeGreaterThanOrEqual(TEXT_FLOOR)
    }
  })
})

describe('the measure is real (positive control)', () => {
  it("white on Lab's 15 % failed tint is the bug this wave fixes: under 1.5:1", () => {
    const resolve = resolver('lab')
    expect(contrast([255, 255, 255], resolve('var(--status-failed-bg)'))).toBeLessThan(1.5)
  })

  it('the bare failed hue on its tint misses 4.5:1 in Slate (why the ink exists)', () => {
    const resolve = resolver('slate')
    expect(contrast(resolve('var(--status-failed)'), resolve('var(--status-failed-bg)'))).toBeLessThan(TEXT_FLOOR)
  })

  it("Lab's pre-W29c muted on its hover surface was under 4.5:1 (what the light-theme muted case guards)", () => {
    expect(contrast(rgbOfHex('#767d89'), rgbOfHex('#e6e9ee'))).toBeLessThan(TEXT_FLOOR)
  })
})

// Issue 986: faint text (placeholders, form help, timestamps: 322 uses) read 2.4-3.6:1, and some status dots were
// painted with the chip tint (the status colour at 15 %, about 1.2:1 on a card).
const TEXT_SURFACES = ['--color-bg-card', '--color-bg', '--color-bg-secondary', '--color-bg-input'] as const
const MARK_FLOOR = 3

describe.each(THEME_IDS)('%s: faint text, the text ladder and status marks (issue 986)', (theme) => {
  it('--color-text-faint reads >= 4.5:1 on the card, the page, the secondary well and the input', () => {
    const resolve = resolver(theme)
    for (const surface of TEXT_SURFACES) {
      expect(contrast(resolve('var(--color-text-faint)'), resolve(`var(${surface})`)), surface).toBeGreaterThanOrEqual(TEXT_FLOOR)
    }
  })

  it('--color-text-muted reads >= 4.5:1 on those surfaces and on the hover surface', () => {
    const resolve = resolver(theme)
    for (const surface of [...TEXT_SURFACES, '--color-bg-hover'] as const) {
      expect(contrast(resolve('var(--color-text-muted)'), resolve(`var(${surface})`)), surface).toBeGreaterThanOrEqual(TEXT_FLOOR)
    }
  })

  it('the ladder keeps its order on the card: text > secondary > muted > faint', () => {
    const resolve = resolver(theme)
    const card = resolve('var(--color-bg-card)')
    const steps = ['--color-text', '--color-text-secondary', '--color-text-muted', '--color-text-faint'].map((token) =>
      contrast(resolve(`var(${token})`), card),
    )
    for (let i = 1; i < steps.length; i++) expect(steps[i], `step ${i} is fainter than step ${i - 1}`).toBeLessThan(steps[i - 1])
  })

  it('a SOLID status colour, the fill of a status dot, is >= 3:1 on the four surfaces; the tint is not a mark', () => {
    const resolve = resolver(theme)
    for (const s of STATUSES) {
      for (const surface of SURFACES) {
        expect(contrast(resolve(`var(--status-${s})`), resolve(`var(${surface})`)), `${s} on ${surface}`).toBeGreaterThanOrEqual(MARK_FLOOR)
      }
      // The positive control: the tint a dot used to be painted with.
      expect(contrast(resolve(`var(--status-${s}-bg)`), resolve('var(--color-bg-card)')), `${s} tint`).toBeLessThan(1.5)
    }
  })
})

// Issue 986, the data-driven maps: a fix attempt's status, an agent run's status, an evidence verdict, a defect's
// state, its age and the Jira bridge badge, a release card's pass rate. Each names a TONE (`tonePaint.ts`); the
// tone's ink is the word and its hue the dot, so measuring the tones measures every one of those maps.
const TONES = Object.entries(TONE_PAINT) as [Tone, TonePaint][]
const BRIGHT_STATUS = /^var\(--(?:status-(?:passed|failed|broken|skipped|flaky)|gate-(?:go|no-go|conditional)|ui-(?:danger|warning|success))\)$/

describe.each(THEME_IDS)('%s: the tones a data-driven map paints with (issue 986)', (theme) => {
  it('every ink reads >= 4.5:1 on the card, the page, the secondary well and the hover surface', () => {
    const resolve = resolver(theme)
    for (const [tone, paint] of TONES) {
      for (const surface of SURFACES) {
        expect(contrast(resolve(paint.ink), resolve(`var(${surface})`)), `${tone} ink on ${surface}`).toBeGreaterThanOrEqual(TEXT_FLOOR)
      }
    }
  })

  it('every tone drawn as a chip reads >= 4.5:1 on the darkest tint of its own hue', () => {
    const resolve = resolver(theme)
    for (const tone of CHIP_TONES) {
      const paint = TONE_PAINT[tone]
      const tint = resolve(`color-mix(in srgb, ${paint.hue} ${TONE_TINT_MAX_PCT}%, transparent)`)
      expect(contrast(resolve(paint.ink), tint), `${tone} ink on its ${TONE_TINT_MAX_PCT} % tint`).toBeGreaterThanOrEqual(TEXT_FLOOR)
    }
  })

  it('every hue is a mark: >= 3:1 on the card and the page', () => {
    const resolve = resolver(theme)
    for (const [tone, paint] of TONES) {
      for (const surface of ['--color-bg-card', '--color-bg'] as const) {
        expect(contrast(resolve(paint.hue), resolve(`var(${surface})`)), `${tone} hue on ${surface}`).toBeGreaterThanOrEqual(MARK_FLOOR)
      }
    }
  })
})

describe('the tones: no ink is a bright status colour (issue 986)', () => {
  it('good, warn and bad have an ink of their own, and no ink names a bright status, gate or UI colour', () => {
    for (const [tone, paint] of TONES) {
      expect(BRIGHT_STATUS.test(paint.ink), `${tone} ink ${paint.ink}`).toBe(false)
    }
    for (const tone of ['good', 'warn', 'bad', 'info'] as const) {
      expect(TONE_PAINT[tone].ink, `${tone} ink is not its hue`).not.toBe(TONE_PAINT[tone].hue)
    }
    // The marks stay the bright colours: a dot painted with an ink would be a darker, different colour per theme.
    expect([TONE_PAINT.good.hue, TONE_PAINT.warn.hue, TONE_PAINT.bad.hue]).toEqual([
      'var(--status-passed)', 'var(--status-broken)', 'var(--status-failed)',
    ])
  })

  it('the measure refuses the bright colour as an ink (positive control: failed on a Slate card)', () => {
    const resolve = resolver('slate')
    expect(BRIGHT_STATUS.test('var(--status-failed)')).toBe(true)
    expect(BRIGHT_STATUS.test('var(--gate-no-go)')).toBe(true)
    expect(BRIGHT_STATUS.test('var(--status-failed-ink)')).toBe(false)
    expect(contrast(resolve('var(--status-failed)'), resolve('var(--color-bg-card)'))).toBeLessThan(TEXT_FLOOR)
  })
})

// Issue 1075 (issue 986's remainder): the inks the all-files rule (`statusColourUse.test.ts`) sends words to.
// `--color-accent-ink` is each theme's own value; `--color-purple-ink` and `--color-cyan-ink` are derived like the
// status inks; the `--ui-*-ink` aliases are measured by name because that is how a page reads them.
const WORD_INKS: readonly { ink: string; hue: string }[] = [
  { ink: '--color-accent-ink', hue: '--color-accent' },
  { ink: '--color-purple-ink', hue: '--color-purple' },
  { ink: '--color-cyan-ink', hue: '--color-cyan' },
  { ink: '--ui-danger-ink', hue: '--ui-danger' },
  { ink: '--ui-warning-ink', hue: '--ui-warning' },
  { ink: '--ui-success-ink', hue: '--ui-success' },
  { ink: '--ui-info-ink', hue: '--ui-info' },
]

describe.each(THEME_IDS)('%s: the inks a word is painted with (issue 1075)', (theme) => {
  it('every ink reads >= 4.5:1 on the card, the page, the secondary well and the hover surface', () => {
    const resolve = resolver(theme)
    for (const { ink } of WORD_INKS) {
      for (const surface of SURFACES) {
        expect(contrast(resolve(`var(${ink})`), resolve(`var(${surface})`)), `${ink} on ${surface}`).toBeGreaterThanOrEqual(TEXT_FLOOR)
      }
    }
  })

  it('every ink reads >= 4.5:1 on the darkest chip tint of its own hue, and the hue stays a mark (>= 3:1)', () => {
    const resolve = resolver(theme)
    for (const { ink, hue } of WORD_INKS) {
      const tint = resolve(`color-mix(in srgb, var(${hue}) ${TONE_TINT_MAX_PCT}%, transparent)`)
      expect(contrast(resolve(`var(${ink})`), tint), `${ink} on its ${TONE_TINT_MAX_PCT} % tint`).toBeGreaterThanOrEqual(TEXT_FLOOR)
      for (const surface of ['--color-bg-card', '--color-bg'] as const) {
        expect(contrast(resolve(`var(${hue})`), resolve(`var(${surface})`)), `${hue} on ${surface}`).toBeGreaterThanOrEqual(MARK_FLOOR)
      }
    }
  })
})

describe('why a word is not painted with the accent (positive control, issue 1075)', () => {
  it('the accent as text misses 4.5:1 on a Console card and on a hovered row in Signal, Lab and Midnight', () => {
    expect(contrast(resolver('console')('var(--color-accent)'), resolver('console')('var(--color-bg-card)'))).toBeLessThan(TEXT_FLOOR)
    for (const theme of ['signal', 'lab', 'midnight'] as const) {
      const resolve = resolver(theme)
      expect(contrast(resolve('var(--color-accent)'), resolve('var(--color-bg-hover)')), theme).toBeLessThan(TEXT_FLOOR)
    }
  })

  it("Lab's accent ink was the accent itself: 4.25:1 on a hovered row, 4.1:1 on a 16 % accent chip", () => {
    const lab = resolver('lab')
    expect(contrast(rgbOfHex('#2563eb'), lab('var(--color-bg-hover)'))).toBeLessThan(TEXT_FLOOR)
    expect(contrast(rgbOfHex('#2563eb'), lab('color-mix(in srgb, var(--color-accent) 16%, transparent)'))).toBeLessThan(TEXT_FLOOR)
    expect(lab('var(--color-accent-ink)')).not.toEqual(lab('var(--color-accent)'))
  })
})
