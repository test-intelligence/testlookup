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
