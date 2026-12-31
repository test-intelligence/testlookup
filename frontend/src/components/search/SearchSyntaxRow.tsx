/**
 * Issue 999 — the search box says what it accepts, before any search.
 *
 * `SearchSyntaxRow` sits inside the command bar, right under the input, always: the eight filter keys the server
 * applies (`searchSyntax.ts`, pinned against the server's list) as small buttons, then **Syntax** (the closed
 * `Disclosure` with each key's example and the kinds it applies to). A key's button puts `key:` in the box: in
 * place of the word being typed when that word begins the key, else at the end.
 *
 * `SearchKeySuggestions` is the list under the input while a word that begins a key is being typed (`sta` →
 * `status:`): in the page, anchored to the input's own `relative` wrapper (no dialog, no portal). Its rows keep
 * the input's focus (`mousedown` is cancelled), so a pick goes on as typing.
 */
import { SyntaxHelp } from './SearchChipsRow'
import { SEARCH_SYNTAX, appliesToLabel, type SyntaxKey } from './searchSyntax'

const KEY_BUTTON =
  'rounded-full border border-[var(--color-border)] px-2 py-0.5 font-mono text-xs text-[var(--color-text-secondary)] hover:border-[var(--color-border-light)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)]'

export default function SearchSyntaxRow({ onPick }: { onPick: (key: string) => void }) {
  return (
    <div data-search-keys="" className="mt-3 flex flex-wrap items-center gap-1.5">
      <span className="eyebrow mr-1">Filter keys</span>
      {SEARCH_SYNTAX.map((row) => (
        <button
          key={row.key}
          type="button"
          data-search-key={row.key}
          title={`${row.example} (${appliesToLabel(row)})`}
          onClick={() => onPick(row.key)}
          className={KEY_BUTTON}
        >
          {row.key}:
        </button>
      ))}
      <SyntaxHelp />
    </div>
  )
}

export function SearchKeySuggestions({ keys, onPick }: { keys: readonly SyntaxKey[]; onPick: (key: string) => void }) {
  if (keys.length === 0) return null
  return (
    <ul
      data-search-key-suggestions=""
      aria-label="Filter keys that match"
      className="card !p-1 absolute left-0 top-full z-50 m-0 mt-2 w-[30rem] max-w-full list-none shadow-lg"
    >
      {keys.map((row) => (
        <li key={row.key}>
          <button
            type="button"
            data-search-key-suggestion={row.key}
            // The input keeps its focus: the pick goes on as typing.
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => onPick(row.key)}
            className="flex w-full items-center gap-3 rounded px-2.5 py-1.5 text-left hover:bg-[var(--color-bg-hover)]"
          >
            <span className="w-16 flex-none font-mono text-xs font-medium text-[var(--color-text)]">{row.key}:</span>
            <span className="min-w-0 flex-1 truncate font-mono text-xs text-[var(--color-text-muted)]">{row.example}</span>
            <span className="flex-none text-xs text-[var(--color-text-muted)]">{appliesToLabel(row)}</span>
          </button>
        </li>
      ))}
    </ul>
  )
}
