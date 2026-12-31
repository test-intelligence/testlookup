/**
 * Issue 999 — the in-app guide's search: heading matches rank first, each
 * result has the words around its match, and a result's address is a heading
 * the page renders.
 */
import { describe, expect, it } from 'vitest'
import { BookOpen } from 'lucide-react'

import { DOC_PAGES, type DocPage } from '@/content/guide/manifest'
import { DOC_SOURCES } from '@/content/guide/sources'
import { anchorIds } from '@/content/guide/slug'
import { plainLine, searchDocs, sectionsOf, snippetAround } from './docSearch'

const page = (id: string, label: string, summary = `About ${label.toLowerCase()}.`, keywords: string[] = []): DocPage =>
  ({ id, label, group: 'Reference', icon: BookOpen, summary, keywords })

// Reading order: body, summary, heading, name. The search must turn it round.
const PAGES = [
  page('runs', 'Runs'),
  page('policy', 'Policies', 'Rules that put a test in quarantine.'),
  page('flaky', 'Flaky tests'),
  page('quarantine', 'Quarantine'),
  page('inbox', 'Inbox', 'What waits for you.', ['quarantined']),
]
const SOURCES: Record<string, string> = {
  runs: '# Runs\n\nA run is one upload.\n\n## Reading a run\n\nEach row is a test. A test that keeps failing may be put in **quarantine** by a [QA lead](/docs/roles), which the row says.\n',
  policy: '# Policies\n\n## Writing one\n\nA policy has rules.\n',
  flaky: '# Flaky tests\n\nScored, not guessed.\n\n## Scoring\n\nSee below.\n\n### Quarantine a `test`\n\nA QA lead approves it.\n',
  quarantine: '# Quarantine\n\nThe list of isolated tests.\n',
  inbox: '# Inbox\n\n## Proposals\n\nApprove or reject.\n',
}
const find = (q: string) => searchDocs(q, PAGES, SOURCES)

describe('searchDocs — the order', () => {
  it('a topic name, then a heading, then the summary or a keyword, then the text', () => {
    const results = find('quarantine')
    expect(results.map((r) => [r.page.id, r.kind])).toEqual([
      ['quarantine', 'topic'],
      ['flaky', 'heading'],
      ['policy', 'summary'],
      ['inbox', 'summary'],
      ['runs', 'text'],
    ])
  })

  it('keeps the reading order inside a rank, and one result per topic', () => {
    const results = find('a')
    expect(new Set(results.map((r) => r.page.id)).size).toBe(results.length)
    for (const kind of ['topic', 'heading', 'summary', 'text'] as const) {
      const ids = results.filter((r) => r.kind === kind).map((r) => r.page.id)
      expect(ids, kind).toEqual(PAGES.map((p) => p.id).filter((id) => ids.includes(id)))
    }
  })

  it('matches any case, trims the query, and matches nothing for an empty one', () => {
    expect(find('  QUARANTINE ').map((r) => r.page.id)).toEqual(find('quarantine').map((r) => r.page.id))
    expect(find('')).toEqual([])
    expect(find('   ')).toEqual([])
    expect(find('zzqx')).toEqual([])
  })
})

describe('searchDocs — where a result goes and what it says', () => {
  it('a heading match opens that heading and says how its section begins', () => {
    const [, heading] = find('quarantine')
    expect(heading.heading).toEqual({ text: 'Quarantine a test', id: 'quarantine-a-test' })
    expect(heading.href).toBe('/docs/flaky#quarantine-a-test')
    expect(heading.snippet).toEqual({ before: 'A QA lead approves it.', match: '', after: '' })
  })

  it('a text match opens the heading above it, with the words around the match as the guide writes them', () => {
    const results = find('quarantine')
    const text = results[results.length - 1]
    expect(text.href).toBe('/docs/runs#reading-a-run')
    expect(text.heading?.text).toBe('Reading a run')
    // Markdown syntax is not part of what is read: no `**`, no link address.
    expect(text.snippet).toEqual({
      before: '… test that keeps failing may be put in ',
      match: 'quarantine',
      after: ' by a QA lead, which the row says.',
    })
  })

  it('text above the first heading opens the topic itself', () => {
    const [result] = find('one upload')
    expect(result).toMatchObject({ kind: 'text', heading: null, href: '/docs/runs' })
    expect(result.snippet).toEqual({ before: 'A run is ', match: 'one upload', after: '.' })
  })

  it('a name, summary or keyword match opens the topic; the snippet is the summary, marked where it matches', () => {
    const [name, , summary, keyword] = find('quarantine')
    expect(name).toMatchObject({ href: '/docs/quarantine', heading: null })
    // The name matched and the summary does not hold the word: the first line that does.
    expect(name.snippet.before + name.snippet.match + name.snippet.after).toBe('About quarantine.')
    expect(summary).toMatchObject({ href: '/docs/policy', snippet: { before: 'Rules that put a test in ', match: 'quarantine', after: '.' } })
    expect(keyword).toMatchObject({ href: '/docs/inbox', snippet: { before: 'What waits for you.', match: '', after: '' } })
  })

  it('a match only in what is not read (a link\'s address) still finds the topic, described by its summary', () => {
    const [result] = find('/docs/roles')
    expect(result).toMatchObject({ kind: 'text', href: '/docs/runs', heading: null, snippet: { before: 'About runs.', match: '' } })
  })
})

describe('the Markdown as it is read', () => {
  it('plainLine drops heading, list, emphasis, code, link and table syntax', () => {
    expect(plainLine('### Quarantine a `test`')).toBe('Quarantine a test')
    expect(plainLine('- **Bold** and *soft* [link](/docs/x) ![shot](a.png)')).toBe('Bold and soft link shot')
    expect(plainLine('| `status:` | Tests, Runs |')).toBe('status: · Tests, Runs')
    expect(plainLine('|---|:--|')).toBe('')
    expect(plainLine('> A note')).toBe('A note')
    expect(plainLine('2. A step')).toBe('A step')
  })

  it('sectionsOf splits at ## and ###, reads code samples, and leaves diagram source and the title out', () => {
    const sections = sectionsOf('# Title\n\nLead.\n\n```mermaid\ngraph TD; hidden-->node\n```\n\n## One\n\n```bash\n## not a heading\ncurl example\n```\n\n### Two\n\nBody.\n')
    expect(sections).toEqual([
      { heading: null, lines: ['Lead.'] },
      { heading: { text: 'One', id: 'one' }, lines: ['## not a heading', 'curl example'] },
      { heading: { text: 'Two', id: 'two' }, lines: ['Body.'] },
    ])
  })

  it('snippetAround cuts at word ends and marks both cuts', () => {
    const words = Array.from({ length: 60 }, (_, i) => `word${i}`).join(' ')
    const snippet = snippetAround(words, 'word30') ?? { before: '', match: '', after: '' }
    expect(snippet.match).toBe('word30')
    expect(snippet.before.startsWith('… word')).toBe(true)
    expect(snippet.after.endsWith(' …')).toBe(true)
    expect(`${snippet.before}${snippet.match}${snippet.after}`.length).toBeLessThan(150)
    expect(snippetAround('short text', 'text')).toEqual({ before: 'short ', match: 'text', after: '' })
    expect(snippetAround('short text', 'absent')).toBeNull()
  })
})

// The guide itself: a result can only point at a heading the page renders.
describe('searchDocs over the real guide', () => {
  const QUERIES = ['quarantine', 'flaky', 'api key', 'webhook', 'release gate', 'ten minutes', 'warranty', 'the']

  it('every result\'s anchor is a heading id of its topic', () => {
    let anchored = 0
    for (const q of QUERIES) {
      for (const result of searchDocs(q)) {
        const [path, anchor] = result.href.split('#')
        expect(path).toBe(`/docs/${result.page.id}`)
        if (anchor === undefined) continue
        anchored += 1
        expect(anchorIds(DOC_SOURCES[result.page.id]), `${q} → ${result.href}`).toContain(anchor)
        expect(result.heading?.id).toBe(anchor)
      }
    }
    expect(anchored, 'the queries reach headings').toBeGreaterThan(40)
  })

  it('finds the topics the filter found before: the phrase anywhere in a name, summary, keyword or source', () => {
    for (const q of QUERIES) {
      const before = DOC_PAGES.filter((p) => [p.label, p.summary, ...p.keywords, DOC_SOURCES[p.id] ?? ''].some((text) => text.toLowerCase().includes(q)))
      expect(searchDocs(q).map((r) => r.page.id).sort(), q).toEqual(before.map((p) => p.id).sort())
    }
  })

  it('"quarantine": the headings that say it come first, the flaky topic\'s among them; no text match is above a heading match', () => {
    const results = searchDocs('quarantine')
    const kinds = results.map((r) => r.kind)
    expect(kinds[0]).toBe('heading')
    expect(kinds.lastIndexOf('heading')).toBeLessThan(kinds.indexOf('text'))
    expect(results.find((r) => r.page.id === 'flaky')).toMatchObject({ kind: 'heading', href: '/docs/flaky#quarantine-on-the-flaky-tests-page' })
    for (const result of results.filter((r) => r.kind === 'text' && r.heading)) expect(result.snippet.match.toLowerCase()).toBe('quarantine')
    for (const result of results) expect(`${result.snippet.before}${result.snippet.match}${result.snippet.after}`.trim()).not.toBe('')
  })

  it('"flaky": the topic named so is first', () => {
    expect(searchDocs('flaky')[0]).toMatchObject({ kind: 'topic', href: '/docs/flaky' })
  })
})
