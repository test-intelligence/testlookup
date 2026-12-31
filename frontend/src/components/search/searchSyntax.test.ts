import { describe, expect, it } from 'vitest'
import { readSourceFile } from '@/test/readSourceFile'
import { SEARCH_EXAMPLE, SEARCH_PLACEHOLDER, SEARCH_SYNTAX, SYNTAX_ENTITY_LABELS, appliesToLabel, insertKey, suggestKeys } from './searchSyntax'

// W12 SRCH-04: the Syntax help's table. The server's FILTER_KEYS order and
// FILTER_SUPPORT sets are pinned against this file by
// backend/tests/test_search_syntax_frontend_parity.py; this pins the shape the
// page renders.
describe('searchSyntax', () => {
  it('lists the eight keys in the server\'s order, each with an example that uses it', () => {
    expect(SEARCH_SYNTAX.map((row) => row.key)).toEqual(['status', 'suite', 'branch', 'env', 'type', 'since', 'release', 'owner'])
    for (const row of SEARCH_SYNTAX) expect(row.example.startsWith(`${row.key}:`), row.key).toBe(true)
  })

  it('names only the six entity types', () => {
    const known = new Set(Object.keys(SYNTAX_ENTITY_LABELS))
    for (const row of SEARCH_SYNTAX) for (const entity of row.appliesTo) expect(known.has(entity), `${row.key}:${entity}`).toBe(true)
  })

  it('says which kinds apply a key', () => {
    const by = Object.fromEntries(SEARCH_SYNTAX.map((row) => [row.key, appliesToLabel(row)]))
    expect(by.status).toBe('Tests, Runs')
    expect(by.owner).toBe('Tests, Defects')
    expect(by.since).toBe('Every kind')
    expect(by.release).toBe('Tests, Runs, Suites, Flaky, Releases')
  })

  it('keeps one entry per line, the shape the parity test reads', async () => {
    const source = await readSourceFile('src/components/search/searchSyntax.ts')
    const lines = source.split('\n').filter((line) => /^\s*\{ key: '/.test(line))
    expect(lines).toHaveLength(8)
    for (const line of lines) expect(line).toMatch(/^\s*\{ key: '[a-z]+', example: '[^']+', appliesTo: \[('[a-z_]+'(, )?)+\] \},$/)
  })
})

// Issue 999: the box suggests a key while it is typed, and only a key the server applies.
describe('suggestKeys', () => {
  const keys = (value: string, caret?: number) => suggestKeys(value, caret)?.keys.map((row) => row.key) ?? null

  it('offers the keys the word under the caret begins, in the table\'s order', () => {
    expect(keys('s')).toEqual(['status', 'suite', 'since'])
    expect(keys('checkout st')).toEqual(['status'])
    expect(keys('STA')).toEqual(['status'])
    expect(keys('owner')).toEqual(['owner'])
    expect(suggestKeys('checkout st')).toMatchObject({ start: 9, end: 11 })
  })

  it('offers nothing for an empty word, a word no key begins, a word with its colon, or a quoted value', () => {
    for (const value of ['', 'checkout ', 'checkout', 'status:', 'status:fa', 'suite:"API re', '"st']) expect(keys(value), value).toBeNull()
    // A closed quote ends the value: the next word is a word again.
    expect(keys('suite:"API Regression" br')).toEqual(['branch'])
  })

  it('reads the word at the caret, not the last one, and not the middle of a word', () => {
    expect(keys('en checkout', 2)).toEqual(['env'])
    expect(keys('env checkout', 1)).toBeNull()
  })
})

describe('insertKey', () => {
  it('completes the word that begins the key, where it is', () => {
    expect(insertKey('checkout st', 11, 'status')).toEqual({ value: 'checkout status:', caret: 16 })
    expect(insertKey('en checkout', 2, 'env')).toEqual({ value: 'env: checkout', caret: 4 })
  })

  it('otherwise adds the key at the end, after one space', () => {
    expect(insertKey('', 0, 'since')).toEqual({ value: 'since:', caret: 6 })
    expect(insertKey('checkout  ', 10, 'status')).toEqual({ value: 'checkout status:', caret: 16 })
    // `st` begins status, not branch: branch is added, the word stays.
    expect(insertKey('checkout st', 11, 'branch')).toEqual({ value: 'checkout st branch:', caret: 19 })
  })
})

describe('the placeholder\'s example', () => {
  it('is one word and one filter whose key is in the table', () => {
    const [word, filter] = SEARCH_EXAMPLE.split(' ')
    expect(word).toMatch(/^[a-z]+$/)
    expect(SEARCH_SYNTAX.some((row) => row.example === filter)).toBe(true)
    expect(SEARCH_PLACEHOLDER.endsWith(`Example: ${SEARCH_EXAMPLE}`)).toBe(true)
  })
})
