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

// ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
// Issue 1075 (issue 986's remainder): the rule for EVERY file, and for every bright colour, not only the five maps
// and the status hues. A word is painted with an ink (`--status-<s>-ink`, `--ui-<m>-ink`, `--color-accent-ink`,
// `--color-purple-ink`, `--color-cyan-ink`); the bright colour is a mark: a dot, a bar, a fill, a border, an icon.
// `themeLegibility.test.ts` measures why: as text on a card `--status-failed` reads 3.9-4.4:1 in the five dark
// themes, and `--color-accent` 4.1:1 in Console (4.2-4.4:1 on a hovered row in Signal, Lab and Midnight).
// ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

const BRIGHT = '(?:status-(?:passed|failed|broken|skipped|flaky|unknown)|gate-(?:go|no-go|conditional)|ui-(?:danger|warning|success|info)|color-(?:accent|purple|cyan)|state-quarantined)'
/** A bright colour as a text class, with any variant in front (`hover:`, `group-hover:`) or an opacity behind. */
const BRIGHT_CLASS_ANY = new RegExp(`text-\\[var\\(--${BRIGHT}\\)\\]`, 'g')
/** A bright colour written as a whole quoted value. */
const BRIGHT_VALUE_ANY = new RegExp(`['"]var\\(--${BRIGHT}\\)['"]`, 'g')
/** The names that say "this value is a mark". */
const MARK_NAME = /^(?:fill|hue|iconHue|iconFg|toneFg|ICON_FG|meter|dot|bar|ring|gate|stroke|background|backgroundColor|accentColor|border\w*|\w*(?:Dot|Hue|Fill|Stroke|Bar)|\w*_(?:DOT|HUE|FILL))$/
/** `key: <value>`, `key: cond ? <value>` or `key: cond ? 'a' : <value>`: nothing but the conditions in between. */
const KEY_BEFORE = /(?<![\w-])([A-Za-z_]\w*)\s*:\s*(?:[^,{}]*[?:]\s*)?$/
/** `const name = <value>` or `const name = cond ? <value>`. */
const CONST_BEFORE = /(?:const|let)\s+([A-Za-z_]\w*)\s*(?::[^=]+)?=\s*(?:[^,{}]*[?:]\s*)?$/
/** Inside the template of a border: `border: \`1px solid ${bad ? '<value>' : …}\``. */
const BORDER_TEMPLATE = /border\w*:\s*`[^`]*$/
/** A JSX attribute that paints a mark: `stroke="…"`, `fill={cond ? '…' : '…'}`, `iconFg="…"`. */
const MARK_ATTRIBUTE = /(?<![\w-])(?:stroke|fill|iconFg)=\{?[^{}]*$/
/** Painting a word from a key whose value is a mark: `color: t.meter`. `.hue` has its own test above. */
const MARK_KEY_AS_TEXT = /(?<![A-Za-z])color:\s*[\w.[\]'"?! ]*\.(?:gate|meter|dot|bar|fill|stroke)\b/

/**
 * What is deliberately left bright, and why. Each entry must still match a line (the last test), so the list
 * cannot outlive what it excuses. Keep it short: a new entry needs a reason a reviewer would accept.
 */
const ALLOWED: readonly { file: string; line: RegExp; why: string }[] = [
  { file: '/src/components/ui/AppLogo.tsx', line: /const bracketColor = /, why: 'the brackets of the logo are the brand mark, not a word' },
  { file: '/src/components/ui/EmptyState.tsx', line: /background: 'var\(--ui-warning-bg\)', color: /, why: 'an icon tile: its only child is the icon' },
  { file: '/src/components/releases/RightRail.tsx', line: /^\s*color: (?:pack\.retired \? |'var\(--ui-warning\)')/, why: 'two icon tiles (a pack, a wait): the only child is the icon' },
  { file: '/src/pages/SearchPage.tsx', line: /^\s*\w+:\s+\{ bg: .*, {1,3}fg: /, why: 'ENTITY_PALETTE colours the icon tile of a result row' },
  { file: '/src/pages/RunIntelligencePage.tsx', line: /^\s*(?:dev|qa|rm|sre):\s+\{ bg: /, why: 'the icon tile of a next-action row' },
  { file: '/src/pages/test-management/InsightsPanel.tsx', line: /\? \{ bg: 'color-mix\(.*fg: /, why: 'the icon tile of a recent-activity row' },
  { file: '/src/pages/RunIntelligencePage.tsx', line: /<Legend color="var\(--status-/, why: 'a legend swatch (the prop is the swatch fill)' },
  { file: '/src/pages/CoveragePage.tsx', line: /<(?:Legend|StackSegment)\b.* color="var\(--status-/, why: 'a legend swatch and a stacked-bar segment (the prop is the fill)' },
  { file: '/src/pages/DefectsPage.tsx', line: /fontSize: 'var\(--text-display-lg\)', color: t\.meter/, why: 'the 44 px score figure: large text, which needs 3:1, and every hue is measured >= 3:1' },
  { file: '/src/components/charts/ScoreMeter.tsx', line: /fontSize: 'var\(--text-display-lg\)', color: colours\.meter/, why: 'the 44 px score figure: large text (3:1), as above' },
]

/** The source with its comments blanked (a comment may name a colour), line numbers kept. */
function withoutComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' '))
    .replace(/(^|\s)\/\/.*$/gm, (c) => c.replace(/[^\n]/g, ' '))
}

/** The JSX tag an offset sits in (`<Tag … HERE`), or null when the nearest tag before it is already closed. */
function enclosingTag(text: string, offset: number): string | null {
  const back = text.slice(Math.max(0, offset - 600), offset)
  let tag: RegExpExecArray | null = null
  for (const m of back.matchAll(/<([A-Za-z][\w.]*)/g)) tag = m as RegExpExecArray
  if (!tag) return null
  return /(?<![=-])>/.test(back.slice(tag.index + tag[0].length)) ? null : tag[1]
}

/** The statement a continuation line belongs to: `const dot =` / `background:` above a multi-line `? … : …`. */
function headName(lines: string[], i: number): string | null {
  let j = i
  while (j > 0 && /^\s*[?:]/.test(lines[j])) j--
  const own = /(?:const|let)\s+([A-Za-z_]\w*)\s*(?::[^=]+)?=/.exec(lines[j])
  if (own) return own[1]
  const above = j > 0 ? /(?:(?:const|let)\s+([A-Za-z_]\w*)\s*(?::[^=]+)?=|(?<![\w-])([A-Za-z_]\w*)\s*:)\s*$/.exec(lines[j - 1]) : null
  return above ? (above[1] ?? above[2]) : null
}

/** The `const NAME = {` a plain `key: value` row sits under (`TONE_HUE`, `TONE_DOT`), within a dozen lines. */
function blockName(lines: string[], i: number): string | null {
  for (let j = i - 1; j >= Math.max(0, i - 12); j--) {
    if (/^\s*\}/.test(lines[j])) return null
    const m = /(?:const|let)\s+([A-Za-z_]\w*)\b[^=]*=\s*\{\s*$/.exec(lines[j])
    if (m) return m[1]
  }
  return null
}

function isAllowed(path: string, line: string): boolean {
  return ALLOWED.some((a) => a.file === path && a.line.test(line))
}

/** Every bright colour that paints a word in one file: `path:line`. */
function brightWords(path: string, raw: string): string[] {
  const text = withoutComments(raw)
  const icons = lucideIcons(raw)
  const lines = text.split('\n')
  const out: string[] = []
  let offset = 0
  lines.forEach((line, i) => {
    const at = `${path}:${i + 1}`
    const iconTag = (index: number) => {
      const tag = enclosingTag(text, offset + index)
      return tag !== null && (icons.has(tag) || /Icon$/.test(tag))
    }
    if (!isAllowed(path, line)) {
      for (const m of line.matchAll(BRIGHT_CLASS_ANY)) {
        if (!iconTag(m.index)) out.push(at)
      }
      for (const m of line.matchAll(BRIGHT_VALUE_ANY)) {
        const before = line.slice(0, m.index)
        const key = KEY_BEFORE.exec(before)?.[1] ?? CONST_BEFORE.exec(before)?.[1]
        const mark =
          (key !== undefined && MARK_NAME.test(key)) ||
          BORDER_TEMPLATE.test(before) ||
          MARK_ATTRIBUTE.test(before) ||
          iconTag(m.index) ||
          // A map row that carries its own icon: `{ bg: …, fg: '…', glyph: <Check /> }`.
          (enclosingTag(text, offset + m.index) === null && isIconLine(line, raw)) ||
          (key === undefined && MARK_NAME.test(headName(lines, i) ?? '')) ||
          (key !== undefined && !MARK_NAME.test(key) && /^\s*\w+:\s*['"]/.test(line) && MARK_NAME.test(blockName(lines, i) ?? ''))
        if (!mark) out.push(at)
      }
      if (MARK_KEY_AS_TEXT.test(line) && !isIconLine(line, raw)) out.push(at)
    }
    offset += line.length + 1
  })
  return out
}

describe('no word is painted with a bright colour, in any file (issue 1075)', () => {
  it('every file: text classes, inline colours and colour maps use an ink; the bright colour is a mark', () => {
    expect(production.flatMap(([path, text]) => brightWords(path, text))).toEqual([])
  })

  it('the rule reads the app, and the inks it asks for are in use (positive control)', () => {
    const all = production.map(([, text]) => text).join('\n')
    for (const ink of ['--ui-danger-ink', '--ui-warning-ink', '--ui-success-ink', '--color-accent-ink', '--color-purple-ink', '--color-cyan-ink']) {
      expect(all, ink).toContain(`var(${ink})`)
    }
    // The marks are still bright: the sweep did not repaint dots and fills.
    expect(all).toContain("background: 'var(--status-failed)'")
    expect(all).toMatch(/bg-\[var\(--color-accent\)\]/)
  })

  it('the rule matches what it forbids (positive control): the shapes the sweep found', () => {
    const lucide = "import { Sparkles, Check } from 'lucide-react'\n"
    const words = [
      '<p className="text-xs text-[var(--ui-danger)]">Passwords do not match.</p>',
      '<a className="hover:text-[var(--color-accent)]">Open</a>',
      '<span className="text-xs text-[var(--color-purple)] flex"><Sparkles className="h-3 w-3" /> AI</span>',
      "  if (score >= 80) return 'text-[var(--ui-success)]'",
      "<p style={{ color: 'var(--gate-no-go)' }}>The configuration is not valid.</p>",
      "<Link to=\"/suites\" style={{ color: 'var(--color-accent)' }}>",
      "    pillFg: 'var(--status-failed)',",
      "    pillText: 'var(--color-accent)',",
      "    gateText: 'var(--status-broken)',",
      "  done: { dot: 'var(--status-passed)', textColor: 'var(--status-passed)', bg: 'x' },",
      "  const confFg = confTone === 'good' ? 'var(--status-passed)' : 'var(--color-text-muted)'",
      "  const confFg =\n    confTone === 'good' ? 'var(--status-passed)' :\n    'var(--color-text-muted)'",
      "  style={{ color: tone === 'bad' ? 'var(--status-failed)' : 'var(--color-text)' }}",
      "  color: severity === 'red' ? 'var(--ui-danger)' : 'var(--ui-warning)',",
      "  const STATUS_COLOUR = {\n    failed: 'var(--status-failed)',\n  }",
      '<span style={{ color: t.gate }}>{t.label}</span>',
      '<b style={{ color: t.meter }}>12</b>',
    ]
    for (const word of words) {
      expect(brightWords('/src/x.tsx', lucide + word), word).not.toEqual([])
    }
    // Two on one line are two findings.
    expect(brightWords('/src/x.tsx', "  color: severity === 'red' ? 'var(--ui-danger)' : 'var(--ui-warning)',")).toHaveLength(2)
  })

  it('the rule leaves marks and inks alone (negative control)', () => {
    const lucide = "import { Sparkles, Check, Clock } from 'lucide-react'\n"
    const marks = [
      '<p className="text-xs text-[var(--ui-danger-ink)]">Passwords do not match.</p>',
      '<a className="text-[var(--color-accent-ink)] hover:text-[var(--color-accent-ink)]">Open</a>',
      '<Sparkles className="h-3.5 w-3.5 text-[var(--color-purple)]" />',
      '<Sparkles\n  aria-hidden\n  className="h-3 w-3"\n  style={{ color: \'var(--gate-conditional)\' }}\n/>',
      '<span className="w-2 h-2 rounded-full bg-[var(--status-failed)] border-[var(--color-accent)]" />',
      "    iconFg: 'var(--status-passed)',",
      "    bar:    'var(--gate-no-go)',",
      "  done: { dot: 'var(--status-passed)', textColor: 'var(--status-passed-ink)', bg: 'color-mix(in srgb, var(--status-passed) 10%, transparent)' },",
      "  style={{ width: '40%', background: over ? 'var(--gate-no-go)' : 'var(--color-accent)' }}",
      "  style={{ border: `1px solid ${invalid ? 'var(--gate-no-go)' : 'var(--color-border)'}` }}",
      "  borderColor: selected ? 'var(--color-accent)' : 'var(--color-border)',",
      "  const trackFill = status === 'done' ? 'var(--status-passed)'\n    : status === 'warn' ? 'var(--gate-conditional)'\n    : 'var(--color-border)'",
      "  const dot =\n    decision === 'go' ? 'var(--gate-go)'\n    : decision === 'no_go' ? 'var(--gate-no-go)'\n    : 'var(--color-text-muted)'",
      "  style={{\n    background:\n      status === 'completed' ? 'var(--status-passed)'\n      : 'var(--color-accent)',\n  }}",
      "  const TONE_HUE = {\n    good: 'var(--ui-success)',\n    bad: 'var(--ui-danger)',\n  }",
      "  const TONE_DOT = {\n    worse: 'var(--status-failed)',\n  } as const",
      '<path d="M0 0" stroke="var(--color-accent)" fill="var(--status-passed)" />',
      "<line stroke={loop ? 'var(--status-broken)' : 'var(--color-text-faint)'} />",
      "  if (s === 'done') return { bg: 'x', fg: 'var(--status-passed)', glyph: <Check className=\"h-2 w-2\" /> }",
      "  {/* the bar is `var(--status-failed)`, as 'var(--status-failed)' in the map */}",
      "  // color: 'var(--status-failed)'",
      '<i style={{ background: t.meter }} />',
    ]
    for (const mark of marks) {
      expect(brightWords('/src/x.tsx', lucide + mark), mark).toEqual([])
    }
  })

  it('the allowlist is short, every entry has a reason, and every entry still excuses a line', () => {
    expect(ALLOWED.length).toBeLessThanOrEqual(12)
    for (const entry of ALLOWED) {
      expect(entry.why.length, entry.file).toBeGreaterThan(20)
      const text = SOURCES[entry.file]
      expect(text, `${entry.file} exists`).toBeDefined()
      expect(text.split('\n').some((line) => entry.line.test(line)), `${entry.file} ${entry.line}`).toBe(true)
    }
    // An allowed line is excused only in its own file.
    const line = "    const bracketColor = 'var(--color-accent)'"
    expect(brightWords('/src/components/ui/AppLogo.tsx', line)).toEqual([])
    expect(brightWords('/src/components/ui/Other.tsx', line)).not.toEqual([])
  })
})
