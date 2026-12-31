/**
 * The in-app guide's search (issue 999): ranked results, each with the words
 * around its match and the address of the heading it sits under.
 *
 * Which topics match is what the filter matched before: the phrase, any case,
 * anywhere in a topic's name, summary, keywords or Markdown. What is new is
 * the order and what a result says:
 *
 *   1. the topic's own name matches             → the topic
 *   2. a heading inside the topic matches       → that heading
 *   3. the topic's summary or a keyword matches → the topic
 *   4. only the text matches                    → the heading above the match
 *
 * Inside a rank the guide's reading order (`DOC_PAGES`) is kept. A topic is
 * one result: its best match.
 *
 * A heading's address is `/docs/<topic>#<id>` with the id `DocArticle` gives
 * that heading (`slugify`, through `headingsOf`'s own rule: `##` and `###`
 * outside code fences), so a result can only point at an element the page
 * renders. `DocsPage.search.test.tsx` checks that for every heading result.
 */
import { DOC_PAGES, type DocPage } from '@/content/guide/manifest'
import { DOC_SOURCES } from '@/content/guide/sources'
import { slugify } from '@/content/guide/slug'

export type DocMatchKind = 'topic' | 'heading' | 'summary' | 'text'

export interface DocSnippet {
  before: string
  /** The matched words as the guide writes them; empty when the snippet only describes the result. */
  match: string
  after: string
}

export interface DocSearchResult {
  page: DocPage
  kind: DocMatchKind
  /** The heading the result opens at; null for the topic's top. */
  heading: { text: string; id: string } | null
  snippet: DocSnippet
  /** `/docs/<topic>` or `/docs/<topic>#<heading id>`. */
  href: string
}

const RANK: Record<DocMatchKind, number> = { topic: 0, heading: 1, summary: 2, text: 3 }
const BEFORE = 40
const AFTER = 90

/** A Markdown line as a reader sees it: no heading, list, emphasis, code, link or table syntax. */
export function plainLine(line: string): string {
  const trimmed = line.trim()
  // A table's rule line (`|---|:--|`) says nothing.
  if (/^\|?[\s:|-]+\|[\s:|-]*$/.test(trimmed)) return ''
  return trimmed
    .replace(/^#{1,6}\s+/, '')
    .replace(/^>\s?/, '')
    .replace(/^(?:[-*+]|\d+\.)\s+/, '')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/\*\*|__|`/g, '')
    .replace(/\*([^*\s][^*]*)\*/g, '$1')
    .replace(/^\|\s*|\s*\|$/g, '')
    .replace(/\s*\|\s*/g, ' · ')
    .replace(/\s+/g, ' ')
    .trim()
}

interface Section {
  /** The `##` / `###` heading that opens the section; null for the lines above the first one. */
  heading: { text: string; id: string } | null
  /** The section's lines as read (no diagram source, no empty line). */
  lines: string[]
}

/** A topic's Markdown as sections, split where `headingsOf` finds a heading. */
export function sectionsOf(markdown: string): Section[] {
  const sections: Section[] = [{ heading: null, lines: [] }]
  let fence: string | null = null
  for (const line of markdown.split('\n')) {
    const trimmed = line.trimStart()
    if (trimmed.startsWith('```')) {
      fence = fence === null ? trimmed.slice(3).trim().toLowerCase() || 'code' : null
      continue
    }
    if (fence !== null) {
      // A code sample is read; a diagram's source is not what the reader sees.
      if (fence !== 'mermaid' && line.trim()) sections[sections.length - 1].lines.push(line.trim())
      continue
    }
    const m = /^(#{2,3})\s+(.*)$/.exec(line)
    if (m) {
      const raw = m[2].trim()
      sections.push({ heading: { text: plainLine(raw), id: slugify(raw) }, lines: [] })
      continue
    }
    // The topic's own title (`# …`) is its name: it is matched as the name, not as text.
    if (/^#\s+/.test(line)) continue
    const text = plainLine(line)
    if (text) sections[sections.length - 1].lines.push(text)
  }
  return sections
}

/** The words around `q` (lower case) in `text`, cut at word ends; null when `text` does not hold it. */
export function snippetAround(text: string, q: string): DocSnippet | null {
  const at = text.toLowerCase().indexOf(q)
  if (at < 0) return null
  const end = at + q.length
  let from = Math.max(0, at - BEFORE)
  if (from > 0) {
    const space = text.indexOf(' ', from)
    from = space >= 0 && space < at ? space + 1 : at
  }
  let to = Math.min(text.length, end + AFTER)
  if (to < text.length) {
    const space = text.lastIndexOf(' ', to)
    to = space > end ? space : to
  }
  return {
    before: `${from > 0 ? '… ' : ''}${text.slice(from, at)}`,
    match: text.slice(at, end),
    after: `${text.slice(end, to)}${to < text.length ? ' …' : ''}`,
  }
}

/** Text that describes a result where nothing can be put around a match. */
function describe(text: string): DocSnippet {
  const cut = text.length > BEFORE + AFTER ? `${text.slice(0, text.lastIndexOf(' ', BEFORE + AFTER))} …` : text
  return { before: cut, match: '', after: '' }
}

function hrefOf(page: DocPage, heading: Section['heading']): string {
  return heading ? `/docs/${page.id}#${heading.id}` : `/docs/${page.id}`
}

function resultFor(page: DocPage, source: string, q: string): DocSearchResult | null {
  const inName = page.label.toLowerCase().includes(q)
  const inSummary = page.summary.toLowerCase().includes(q) || page.keywords.some((k) => k.toLowerCase().includes(q))
  if (!inName && !inSummary && !source.toLowerCase().includes(q)) return null

  const sections = sectionsOf(source)
  const firstText = (): { section: Section; snippet: DocSnippet } | null => {
    for (const section of sections) {
      for (const line of section.lines) {
        const snippet = snippetAround(line, q)
        if (snippet) return { section, snippet }
      }
    }
    return null
  }
  const summary = () => snippetAround(page.summary, q) ?? describe(page.summary)

  if (inName) {
    return { page, kind: 'topic', heading: null, snippet: snippetAround(page.summary, q) ?? firstText()?.snippet ?? describe(page.summary), href: hrefOf(page, null) }
  }
  const index = sections.findIndex((section) => section.heading?.text.toLowerCase().includes(q))
  if (index >= 0) {
    const { heading } = sections[index]
    // The match is the heading itself (shown as the result's name): the snippet is how its section begins.
    const opening = sections.slice(index).find((section) => section.lines.length > 0)?.lines[0]
    return { page, kind: 'heading', heading, snippet: describe(opening ?? page.summary), href: hrefOf(page, heading) }
  }
  if (inSummary) return { page, kind: 'summary', heading: null, snippet: summary(), href: hrefOf(page, null) }
  const hit = firstText()
  // No readable line holds it (a link's address, a diagram's source): the topic still matches, as it always did.
  if (!hit) return { page, kind: 'text', heading: null, snippet: summary(), href: hrefOf(page, null) }
  return { page, kind: 'text', heading: hit.section.heading, snippet: hit.snippet, href: hrefOf(page, hit.section.heading) }
}

/** The guide's topics that hold `query`, best match first. An empty query matches nothing. */
export function searchDocs(
  query: string,
  pages: readonly DocPage[] = DOC_PAGES,
  sources: Readonly<Record<string, string>> = DOC_SOURCES,
): DocSearchResult[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  const results: DocSearchResult[] = []
  for (const page of pages) {
    const result = resultFor(page, sources[page.id] ?? '', q)
    if (result) results.push(result)
  }
  // `sort` is stable: inside a rank the reading order stays.
  return results.sort((a, b) => RANK[a.kind] - RANK[b.kind])
}
