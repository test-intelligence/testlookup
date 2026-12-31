/**
 * Issue 991: every link to the glossary lands on an entry that exists.
 *
 * The glossary is `content/guide/concepts.md`: one alphabetical list under a heading per letter. A link to it,
 * from a sentence on screen (`GlossaryLink`) or from a guide page (`[verdict](/docs/concepts#v)`), names a term
 * and goes to the term's letter. This test reads the glossary and holds every such link to a term defined
 * under that letter, so a renamed or removed entry fails here instead of opening the wrong part of the page.
 */
import { describe, expect, it, beforeEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import concepts from '@/content/guide/concepts.md?raw'
import { slugify } from '@/content/guide/slug'
import { useHelpStore } from '@/store/helpStore'
import { headingsOf } from './docLinks'
import GlossaryLink from './GlossaryLink'
import { GLOSSARY_TOPIC, glossaryAnchor, glossaryHref } from './glossary'

const CODE = import.meta.glob('/src/**/*.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const GUIDE = import.meta.glob('/src/content/guide/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

interface Entry {
  term: string
  /** The letter heading the entry is filed under. */
  letter: string
  aliases: string[]
}

/** The glossary's entries: `**Term** (also called **x**, **y**): …` under `### L`, inside `## Glossary`. */
function parseGlossary(markdown: string): Entry[] {
  const out: Entry[] = []
  let inGlossary = false
  let letter = ''
  for (const line of markdown.split('\n')) {
    if (/^## /.test(line)) inGlossary = line.trim() === '## Glossary'
    if (!inGlossary) continue
    const heading = /^### (.+)$/.exec(line)
    if (heading) {
      letter = heading[1].trim()
      continue
    }
    const entry = /^\*\*([^*]+)\*\*(?: \(also called ([^)]*)\))?/.exec(line)
    if (entry && letter) {
      const aliases = [...(entry[2] ?? '').matchAll(/\*\*([^*]+)\*\*/g)].map((m) => m[1])
      out.push({ term: entry[1], letter, aliases })
    }
  }
  return out
}

const ENTRIES = parseGlossary(concepts)
const norm = (s: string) => s.trim().toLowerCase().replace(/\s+/g, ' ')
/** "saved views" and "saved view" are one term. */
const singular = (s: string) => norm(s).replace(/s$/, '')

/** Why `words`, linked to the letter `anchor`, is not a link to a glossary entry; `null` when it is one. */
function judgeLink(words: string, anchor: string, entries: readonly Entry[] = ENTRIES): string | null {
  const names = (e: Entry) => [e.term, ...e.aliases]
  const defined = entries.filter((e) => names(e).some((n) => norm(n) === norm(words) || singular(n) === singular(words)))
  if (defined.length === 0) return `"${words}" is not a glossary entry`
  if (!defined.some((e) => slugify(e.letter) === anchor)) return `"${words}" is under ${defined.map((e) => e.letter).join(', ')}, not #${anchor}`
  return null
}

/** `<GlossaryLink term="…">` in the sources. */
function onScreenLinks(sources: Record<string, string>): { path: string; term: string }[] {
  const out: { path: string; term: string }[] = []
  for (const [path, text] of Object.entries(sources)) {
    if (/\.test\.tsx$/.test(path)) continue
    for (const m of text.matchAll(/<GlossaryLink\s+term=(?:"([^"]*)"|\{[^}]*\})/g)) out.push({ path, term: m[1] ?? '(not a literal)' })
  }
  return out
}

/** `[words](/docs/concepts#x)` with a one-letter anchor, in the guide. */
function guideLinks(pages: Record<string, string>): { path: string; words: string; anchor: string }[] {
  const out: { path: string; words: string; anchor: string }[] = []
  for (const [path, text] of Object.entries(pages)) {
    for (const m of text.matchAll(/\[([^\]]+)\]\(\/docs\/concepts#([a-z])\)/g)) out.push({ path, words: m[1], anchor: m[2] })
  }
  return out
}

beforeEach(() => useHelpStore.getState().close())

describe('the glossary (issue 991)', () => {
  it('is one alphabetical list: a heading per letter, in order, each entry under its own letter', () => {
    expect(ENTRIES.length).toBeGreaterThanOrEqual(45)
    const letters = [...new Set(ENTRIES.map((e) => e.letter))]
    expect(letters.every((l) => /^[A-Z]$/.test(l))).toBe(true)
    expect(letters).toEqual([...letters].sort())
    expect(ENTRIES.filter((e) => e.term.charAt(0).toUpperCase() !== e.letter).map((e) => `${e.term} under ${e.letter}`)).toEqual([])
    // Within a letter the entries are in order too.
    for (const letter of letters) {
      const terms = ENTRIES.filter((e) => e.letter === letter).map((e) => e.term)
      expect(terms, letter).toEqual([...terms].sort((a, b) => a.localeCompare(b, 'en', { sensitivity: 'base' })))
    }
    // The headings are real anchors of the page, and the address of a term is its letter's anchor.
    const anchors = new Set(headingsOf(concepts).map((h) => h.id))
    for (const e of ENTRIES) {
      expect(anchors.has(glossaryAnchor(e.term)), e.term).toBe(true)
      expect(glossaryHref(e.term)).toBe(`/docs/concepts#${slugify(e.letter)}`)
    }
  })

  it('defines the fixed words of issue 991', () => {
    const terms = ENTRIES.map((e) => e.term)
    for (const term of ['Legal hold', 'Quarantine', 'Verdict', 'Analysis pipeline', 'Test run']) expect(terms).toContain(term)
    expect(ENTRIES.find((e) => e.term === 'Legal hold')?.aliases).toEqual(['retention hold'])
    expect(concepts).toContain('**End quarantine**')
  })

  it('every term linked from a sentence on screen is an entry under the letter the link opens', () => {
    const links = onScreenLinks(CODE)
    // Positive control: the links exist, in the files that were given one.
    expect(links.length).toBeGreaterThanOrEqual(3)
    expect(links.map((l) => l.path)).toEqual(expect.arrayContaining([
      '/src/components/retention/HoldsCard.tsx',
      '/src/pages/flaky/QuarantinePolicyCard.tsx',
      '/src/components/compliance/CompliancePackPanel.tsx',
    ]))
    expect(links.map((l) => `${l.path}: ${judgeLink(l.term, glossaryAnchor(l.term))}`).filter((line) => !line.endsWith(': null'))).toEqual([])
  })

  it('every guide link to a letter of the glossary names an entry under that letter', () => {
    const links = guideLinks(GUIDE)
    // Positive control: the first-use links are there (about a hundred, on twenty pages).
    expect(links.length).toBeGreaterThan(80)
    expect(new Set(links.map((l) => l.path)).size).toBeGreaterThanOrEqual(18)
    expect(links.map((l) => `${l.path}: ${judgeLink(l.words, l.anchor)}`).filter((line) => !line.endsWith(': null'))).toEqual([])
  })

  it('a term is linked once on a guide page, at most', () => {
    const seen = new Map<string, number>()
    for (const l of guideLinks(GUIDE)) seen.set(`${l.path} ${singular(l.words)}`, (seen.get(`${l.path} ${singular(l.words)}`) ?? 0) + 1)
    expect([...seen].filter(([, n]) => n > 1).map(([key]) => key)).toEqual([])
  })

  it('refuses a term that is not defined, or a link to the wrong letter (positive control)', () => {
    expect(judgeLink('Legal hold', 'l')).toBeNull()
    expect(judgeLink('retention hold', 'l')).toBeNull()
    expect(judgeLink('saved views', 's')).toBeNull()
    expect(judgeLink('Promote out', 'p')).toBe('"Promote out" is not a glossary entry')
    expect(judgeLink('Verdict', 'r')).toBe('"Verdict" is under V, not #r')
    expect(onScreenLinks({ '/src/x.tsx': '<p><GlossaryLink term="Promote out">x</GlossaryLink> <GlossaryLink term={t} /></p>' }))
      .toEqual([{ path: '/src/x.tsx', term: 'Promote out' }, { path: '/src/x.tsx', term: '(not a literal)' }])
    expect(judgeLink('(not a literal)', 'x')).not.toBeNull()
    expect(guideLinks({ '/a.md': 'A [verdict](/docs/concepts#v) and [all terms](/docs/concepts#glossary).' }))
      .toEqual([{ path: '/a.md', words: 'verdict', anchor: 'v' }])
    expect(parseGlossary('## Glossary\n\n### B\n\n**Apple** (also called **pome**): a fruit.\n')).toEqual([{ term: 'Apple', letter: 'B', aliases: ['pome'] }])
  })

  it('the link opens the help drawer on the glossary at the term\'s letter', () => {
    render(<p>While a <GlossaryLink term="Legal hold">legal hold</GlossaryLink> is live</p>)
    const link = screen.getByRole('button', { name: 'legal hold' })
    expect(link).toHaveAttribute('title', 'Glossary: Legal hold')
    expect(useHelpStore.getState().topic).toBeNull()
    fireEvent.click(link)
    expect(useHelpStore.getState()).toMatchObject({ topic: GLOSSARY_TOPIC, anchor: 'l' })
    expect(GLOSSARY_TOPIC).toBe('concepts')
  })
})
