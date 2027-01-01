/**
 * Issue 986: how a status colour may be USED, read from the sources.
 *
 * `themeLegibility.test.ts` proves the tokens: every `--status-<s>-ink` reads >= 4.5:1 on the four surfaces, and
 * every solid `--status-<s>` is >= 3:1 (a mark). The bright colour as TEXT does not reach 4.5:1 everywhere
 * ("failed" on a Slate card: 3.9:1), and the chip tint (`--status-<s>-bg`, 15 %) is about 1.2:1, so it is no mark.
 * These two rules keep the uses on the tokens that were measured.
 */
import { describe, expect, it } from 'vitest'

const SOURCES = import.meta.glob('/src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const production = Object.entries(SOURCES).filter(([path]) => !/\.test\.tsx?$/.test(path) && !path.startsWith('/src/test/'))

/** A status colour painted as text by a class. Icons take the same class, and the ink suits them too. */
const BRIGHT_TEXT_CLASS = /text-\[var\(--status-(?:passed|failed|broken|skipped|flaky)\)\]/
/** `style={{ color: 'var(--status-x)' }}` written on one line. */
const BRIGHT_TEXT_STYLE = /style=\{\{[^}]*(?<![A-Za-z])color: 'var\(--status-(?:passed|failed|broken|skipped|flaky)\)'/
/** A tint behind a small round element: a dot. */
const TINT = /bg-\[var\(--(?:status|ui)-[a-z]+-bg\)\]/
const SMALL = /(?<![\w-])(?:w|h|size)-(?:1|1\.5|2|2\.5|3)(?![\w.-])/

/** Issue 986, the data-driven maps: the files whose colour maps now name a tone. */
const TONE_MAP_FILES = [
  '/src/components/fixer/FixAttemptsSection.tsx',
  '/src/components/failures/KindEvidence.tsx',
  '/src/components/releases/ReleaseCard.tsx',
  '/src/pages/DefectsPage.tsx',
  '/src/pages/settings/AgentActivityPage.tsx',
] as const
/** A word painted from a token set's mark colour: `color: token.hue`, `color: TONE_PAINT[tone].hue`. */
const HUE_AS_TEXT = /(?<![A-Za-z])color:\s*[\w.[\]'"?! ]*\.hue\b/
/** A bright colour written as a whole value (inside `color-mix(...)` it is a tint or a border, not this). */
const BRIGHT_LITERAL = /['"`]var\(--(?:status-(?:passed|failed|broken|skipped|flaky)|gate-(?:go|no-go|conditional)|ui-(?:danger|warning|success))\)['"`]/g
/** The keys that say the value is a mark. */
const MARK_KEY = /(?<![\w-])(?:fill|hue|iconHue|meter|dot|gate|stroke|background|backgroundColor|borderColor|border\w*|accentColor)\s*:\s*$/

function lucideIcons(text: string): Set<string> {
  const names = new Set<string>()
  for (const m of text.matchAll(/import\s*(?:type\s*)?\{([^}]*)\}\s*from\s*'lucide-react'/g)) {
    for (const part of m[1].split(',')) {
      const name = part.trim().split(/\s+as\s+/).pop()?.replace(/^type\s+/, '').trim()
      if (name) names.add(name)
    }
  }
  return names
}

/** The line draws a lucide icon: an icon is a mark, and it takes its colour from `color`. */
function isIconLine(line: string, fileText: string): boolean {
  const tag = /<([A-Z]\w*)\b/.exec(line)
  return tag !== null && lucideIcons(fileText).has(tag[1])
}

/** Every bright status, gate or UI colour written as a whole value that is not under a mark's key or on an icon. */
function brightOutsideAMark(path: string, text: string): string[] {
  const out: string[] = []
  text.split('\n').forEach((line, i) => {
    if (isIconLine(line, text)) return
    for (const m of line.matchAll(BRIGHT_LITERAL)) {
      if (!MARK_KEY.test(line.slice(0, m.index))) out.push(`${path}:${i + 1}`)
    }
  })
  return out
}

function productionOffending(test: (path: string, line: string, text: string) => boolean): string[] {
  const out: string[] = []
  for (const [path, text] of production) {
    text.split('\n').forEach((line, i) => {
      if (test(path, line, text)) out.push(`${path}:${i + 1}`)
    })
  }
  return out
}

function offending(test: (line: string) => boolean): string[] {
  const out: string[] = []
  for (const [path, text] of production) {
    text.split('\n').forEach((line, i) => {
      if (test(line)) out.push(`${path}:${i + 1}`)
    })
  }
  return out
}

describe('status colours in the sources (issue 986)', () => {
  it('the scan reads the app (positive control)', () => {
    expect(production.length).toBeGreaterThan(400)
    expect(production.some(([, text]) => /text-\[var\(--status-failed-ink\)\]/.test(text))).toBe(true)
  })

  it('status text is the ink token, never the bright status colour', () => {
    expect(offending((line) => BRIGHT_TEXT_CLASS.test(line) || BRIGHT_TEXT_STYLE.test(line))).toEqual([])
  })

  it('a status dot is a solid colour, never the chip tint', () => {
    expect(offending((line) => line.includes('rounded-full') && SMALL.test(line) && TINT.test(line))).toEqual([])
  })

  it('no word is painted from a token set\'s hue (`color: token.hue`); a lucide icon may be', () => {
    expect(productionOffending((path, line, text) => HUE_AS_TEXT.test(line) && !isIconLine(line, text))).toEqual([])
  })

  // The five maps the first pass left (a fix attempt's status, an agent run's status, an evidence verdict, the
  // defect chips, a release card's figures): each reads `tonePaint.ts`, and none names a bright colour for a word.
  it.each(TONE_MAP_FILES)('%s takes its colours from tonePaint.ts', (path) => {
    const text = SOURCES[path]
    expect(text, `${path} exists`).toBeDefined()
    expect(text).toMatch(/from '@\/components\/ui\/tonePaint'/)
    expect(brightOutsideAMark(path, text)).toEqual([])
  })

  it('every file that reads tonePaint.ts keeps the bright colours on marks', () => {
    const readers = production.filter(([, text]) => /from '@\/components\/ui\/tonePaint'/.test(text))
    expect(readers.map(([path]) => path)).toEqual(expect.arrayContaining([...TONE_MAP_FILES]))
    expect(readers.flatMap(([path, text]) => brightOutsideAMark(path, text))).toEqual([])
  })

  it('the map rules match what they forbid (positive control)', () => {
    const lucide = "import { ShieldAlert } from 'lucide-react'\n"
    expect(HUE_AS_TEXT.test('<span style={{ color: token.hue }}>')).toBe(true)
    expect(HUE_AS_TEXT.test('<span style={{ color: TONE_PAINT[tone].hue }}>')).toBe(true)
    expect(HUE_AS_TEXT.test('<span style={{ color: token.ink, borderColor: token.hue }}>')).toBe(false)
    expect(HUE_AS_TEXT.test('<i style={{ background: TONE_PAINT[tone].hue }} />')).toBe(false)
    expect(isIconLine('<ShieldAlert className="h-4 w-4" style={{ color: token.hue }} />', lucide)).toBe(true)
    expect(isIconLine('<span style={{ color: token.hue }}>', lucide)).toBe(false)
    // The shapes the five maps had before.
    const before = [
      "  if (status === 'validated') return { color: 'var(--status-passed)' }",
      "  contradicts: { symbol: '✗', color: 'var(--gate-no-go)', label: 'contradicts' },",
      "    tone === 'good' ? 'var(--status-passed)'",
      "  const statusColor = row.statusKey === 'OPEN' ? 'var(--ui-danger)'",
      "    pillFg: 'var(--status-failed)',",
    ]
    expect(brightOutsideAMark('/src/x.tsx', before.join('\n'))).toHaveLength(before.length)
    const marks = [
      "    meter:  'var(--status-failed)',",
      "    { fill: 'var(--status-passed)', count: 3, label: 'passed' },",
      "  go: { bg: 'color-mix(in srgb, var(--status-passed) 14%, transparent)', iconHue: 'var(--status-passed)', icon: Check },",
      "  good: { hue: 'var(--status-passed)', ink: 'var(--status-passed-ink)' },",
      "    borderLeft: '3px solid var(--status-failed)',",
      `<ShieldAlert style={{ color: 'var(--gate-conditional)' }} />`,
    ]
    expect(brightOutsideAMark('/src/x.tsx', lucide + marks.join('\n'))).toEqual([])
  })

  it('the rules match what they forbid (positive control)', () => {
    expect(BRIGHT_TEXT_CLASS.test('<span className="text-[var(--status-failed)]">')).toBe(true)
    expect(BRIGHT_TEXT_CLASS.test('<span className="text-[var(--status-failed-ink)]">')).toBe(false)
    expect(BRIGHT_TEXT_STYLE.test("<b style={{ color: 'var(--status-passed)' }}>")).toBe(true)
    expect(BRIGHT_TEXT_STYLE.test("<b style={{ borderColor: 'var(--status-passed)' }}>")).toBe(false)
    const dot = '<span className="w-2 h-2 rounded-full bg-[var(--status-passed-bg)]" />'
    expect(dot.includes('rounded-full') && SMALL.test(dot) && TINT.test(dot)).toBe(true)
    const chip = '<span className="px-2 py-0.5 rounded-full bg-[var(--status-passed-bg)]">'
    expect(SMALL.test(chip)).toBe(false)
  })
})
