/**
 * W12 SRCH-04 — the search box's filter keys, for the page's Syntax help. Pure.
 *
 * Mirrors the server's `FILTER_KEYS` (order) and `FILTER_SUPPORT` (which kinds
 * apply each key) in `backend/app/core/search_vocab.py`;
 * `backend/tests/test_search_syntax_frontend_parity.py` reads THIS file as text
 * and compares. Keep one entry per line, in the shape
 * `{ key: '<key>', example: '<example>', appliesTo: ['<entity_type>', …] },`.
 * An entity type that cannot apply a key is NOT searched when the key is used
 * (the page says so under the chips).
 *
 * Issue 999: the same list is what the search box shows before any search (`SearchSyntaxRow`) and what it
 * suggests while a key is being typed (`suggestKeys`), so the box can only offer a key the server applies.
 */

export interface SyntaxKey {
  key: string
  example: string
  appliesTo: readonly string[]
}

export const SEARCH_SYNTAX: readonly SyntaxKey[] = [
  { key: 'status', example: 'status:failed', appliesTo: ['test_case', 'test_run'] },
  { key: 'suite', example: 'suite:"API Regression"', appliesTo: ['test_case', 'test_run', 'suite', 'flaky_test'] },
  { key: 'branch', example: 'branch:main', appliesTo: ['test_case', 'test_run', 'suite', 'flaky_test'] },
  { key: 'env', example: 'env:staging', appliesTo: ['test_case', 'test_run', 'suite', 'flaky_test'] },
  { key: 'type', example: 'type:flaky', appliesTo: ['test_case', 'test_run', 'suite', 'defect', 'flaky_test', 'release'] },
  { key: 'since', example: 'since:7d', appliesTo: ['test_case', 'test_run', 'suite', 'defect', 'flaky_test', 'release'] },
  { key: 'release', example: 'release:"2026.11"', appliesTo: ['test_case', 'test_run', 'suite', 'flaky_test', 'release'] },
  { key: 'owner', example: 'owner:payments', appliesTo: ['test_case', 'defect'] },
]

/** The server's `ENTITY_LABELS`. */
export const SYNTAX_ENTITY_LABELS: Record<string, string> = {
  test_case: 'Tests',
  test_run: 'Runs',
  suite: 'Suites',
  defect: 'Defects',
  flaky_test: 'Flaky',
  release: 'Releases',
}

/** One sentence per key's values, under the table. */
export const SYNTAX_NOTES: readonly string[] = [
  'status: takes passed, failed, error or skipped (runs: passed or failed).',
  'since: takes 7d, 24h or a date (YYYY-MM-DD) within the last 365 days.',
  'type: takes test, run, suite, defect, flaky or release.',
  'Quote a value with spaces: suite:"API Regression". A key the list does not name is searched as text.',
]

/** "Tests, Runs" — or "Every kind" when a key applies to all six. */
export function appliesToLabel(row: Pick<SyntaxKey, 'appliesTo'>): string {
  const all = Object.keys(SYNTAX_ENTITY_LABELS)
  if (all.every((entity) => row.appliesTo.includes(entity))) return 'Every kind'
  return row.appliesTo.map((entity) => SYNTAX_ENTITY_LABELS[entity] ?? entity).join(', ')
}

/** The box's one example (issue 999): a word and a filter, as the server parses them. */
export const SEARCH_EXAMPLE = 'checkout status:failed'
export const SEARCH_PLACEHOLDER = `Search test names, errors, builds, branches… Example: ${SEARCH_EXAMPLE}`

export interface KeySuggestion {
  /** Where the word being typed starts and ends (the caret) in the box's text. */
  start: number
  end: number
  /** The keys that word begins, in the table's order. */
  keys: readonly SyntaxKey[]
}

/**
 * The filter keys the word under the caret could become (issue 999): `sta` → `status:`.
 *
 * Words are split as the server splits them (whitespace outside double quotes). Nothing is suggested inside a
 * quoted value, once the word has its colon, in the middle of a word, or for a word no key begins with. Keys are
 * not case-sensitive on the server, so `STA` suggests `status:` too.
 */
export function suggestKeys(value: string, caret: number = value.length): KeySuggestion | null {
  const end = Math.max(0, Math.min(caret, value.length))
  let start = 0
  let inQuote = false
  for (let i = 0; i < end; i += 1) {
    const ch = value[i]
    if (ch === '"') inQuote = !inQuote
    else if (/\s/.test(ch) && !inQuote) start = i + 1
  }
  if (inQuote) return null
  if (end < value.length && !/\s/.test(value[end])) return null
  const word = value.slice(start, end)
  if (!word || /[:"]/.test(word)) return null
  const lowered = word.toLowerCase()
  const keys = SEARCH_SYNTAX.filter((row) => row.key.startsWith(lowered))
  return keys.length > 0 ? { start, end, keys } : null
}

/**
 * The box's text with `key:` put in: in place of the word being typed when that word begins the key (`sta` →
 * `status:`), else at the end. `caret` is where the reader goes on typing the value.
 */
export function insertKey(value: string, caret: number, key: string): { value: string; caret: number } {
  const typed = suggestKeys(value, caret)
  if (typed && typed.keys.some((row) => row.key === key)) {
    const next = `${value.slice(0, typed.start)}${key}:${value.slice(typed.end)}`
    return { value: next, caret: typed.start + key.length + 1 }
  }
  const kept = value.replace(/\s+$/, '')
  const next = `${kept}${kept ? ' ' : ''}${key}:`
  return { value: next, caret: next.length }
}
