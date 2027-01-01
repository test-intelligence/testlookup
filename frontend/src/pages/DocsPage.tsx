/**
 * In-app user documentation.
 *
 * Content lives in `src/content/guide/*.md`, registered in `manifest.ts`. This
 * component is the shell: navigation, filtering, deep links and Markdown
 * rendering. It deliberately holds no prose.
 *
 * Why the split — the previous version carried five sections of hand-written
 * JSX. Prose inside a component is invisible to every tool that reads Markdown,
 * including this repository's Mermaid validator (which walks git-tracked
 * `*.md`), and adding a section meant editing React. Diagrams written in the
 * content files are now checked by CI for free.
 *
 * The documentation's stated values carry over unchanged: every number is read
 * out of the implementation, each claim names the module it came from, and the
 * pages say plainly what the product does NOT do. Documentation that overstates
 * the product is the same defect class as a field reporting a value nothing
 * produces.
 *
 * Search (issue 999): typing in the sidebar's box replaces the topic list with
 * ranked results (`components/help/docSearch.ts`): a topic or heading whose
 * name matches first, each result with the words around its match and a link
 * to the heading it sits under.
 *
 * Routing: `/docs` shows the default page, `/docs/:docId` deep-links one. Both
 * are served by the SPA — the ingress sends the API reference to `/api-docs`.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { ChevronLeft, ChevronRight, Search as SearchIcon } from 'lucide-react'

import PageHeader from '@/components/ui/PageHeader'
import {
  DOC_GROUPS,
  DOC_PAGES,
  DEFAULT_DOC_ID,
  adjacentDocPages,
  findDocPage,
  type DocPage,
} from '@/content/guide/manifest'
import { DOC_SOURCES } from '@/content/guide/sources'
import { DocMarkdown } from '@/components/help/DocArticle'
import { headingsOf } from '@/components/help/docLinks'
import { searchDocs, type DocSearchResult } from '@/components/help/docSearch'

const MARK = 'bg-transparent font-semibold text-[var(--color-text)] underline underline-offset-2'

/** `text` with the searched words marked where they are (any case). */
function Marked({ text, q }: { text: string; q: string }) {
  const at = q ? text.toLowerCase().indexOf(q) : -1
  if (at < 0) return <>{text}</>
  return (
    <>
      {text.slice(0, at)}
      <mark className={MARK}>{text.slice(at, at + q.length)}</mark>
      {text.slice(at + q.length)}
    </>
  )
}

/**
 * One search result (issue 999): the topic, the heading it opens at, and the
 * words around the match. A real link to `/docs/<topic>#<heading>`; the page's
 * own effect on the fragment scrolls the heading into view.
 */
function DocResult({ result, q }: { result: DocSearchResult; q: string }) {
  const { page, heading, snippet } = result
  return (
    <li>
      <Link
        to={result.href}
        data-doc-result={page.id}
        data-doc-result-kind={result.kind}
        className="block rounded-lg px-3 py-2 hover:bg-[var(--color-bg-hover)]"
      >
        <span data-doc-result-title="" className="block text-sm font-medium text-[var(--color-text)]">
          <Marked text={page.label} q={q} />
          {heading && (
            <>
              <span aria-hidden="true" className="text-[var(--color-text-faint)]"> › </span>
              <span className="sr-only">, </span>
              <Marked text={heading.text} q={q} />
            </>
          )}
        </span>
        <span data-doc-result-snippet="" className="mt-0.5 block text-xs text-[var(--color-text-muted)]">
          {snippet.before}
          {snippet.match && <mark className={MARK}>{snippet.match}</mark>}
          {snippet.after}
        </span>
      </Link>
    </li>
  )
}

export default function DocsPage() {
  const { docId } = useParams<{ docId?: string }>()
  const navigate = useNavigate()
  const { hash } = useLocation()
  const [filter, setFilter] = useState('')
  const articleRef = useRef<HTMLElement>(null)

  const requested = findDocPage(docId)
  const active: DocPage = requested ?? findDocPage(DEFAULT_DOC_ID) ?? DOC_PAGES[0]
  const source = DOC_SOURCES[active.id] ?? ''
  const toc = useMemo(() => headingsOf(source), [source])
  // `/docs` intentionally uses the default topic's neighbours. An invalid
  // deep link still renders that topic as a safe fallback, but has no pager:
  // advancing from a URL that does not identify a real page would disguise the
  // broken link instead of preserving the manifest helper's `{}` contract.
  const { prev, next } = adjacentDocPages(docId === undefined || requested ? active.id : undefined)

  // Scroll a `#fragment` deep link onto its heading once the Markdown is in the
  // DOM. This is what makes a cross-page anchor (e.g. a link to
  // `/docs/ingestion#suite-name-resolution` from another topic) land on the
  // section rather than the top of the page: the heading only gains its id
  // after React renders the content, which is too late for the browser's own
  // load-time scroll. Re-runs when the topic or the fragment changes, and stays
  // a no-op in environments without `scrollIntoView` (jsdom). A normal topic
  // change has no fragment, so move focus and the app's scrolling `<main>` back
  // to the article start; otherwise clicking Next at the footer would leave the
  // reader at the bottom of the newly rendered topic.
  useEffect(() => {
    const id = decodeURIComponent(hash.replace(/^#/, ''))
    if (id) {
      const el = document.getElementById(id)
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }
      return
    }

    const article = articleRef.current
    if (article) {
      article.focus({ preventScroll: true })
      if (typeof article.scrollIntoView === 'function') {
        article.scrollIntoView({ behavior: 'auto', block: 'start' })
      }
    }
  }, [hash, active.id, source])

  // Issue 999: while something is typed the sidebar is the search's results (best match first, each with the
  // words around its match and a link to its heading); with the box empty it is the guide's topics, by group.
  const q = filter.trim().toLowerCase()
  const results = useMemo(() => searchDocs(filter), [filter])

  return (
    <>
      <PageHeader
        title="Documentation"
        subtitle="How TestLookup works — the actual rules behind the numbers on every page."
      />

      <div className="grid gap-4" style={{ gridTemplateColumns: 'minmax(0, 250px) minmax(0, 1fr)' }}>
        <nav className="flex flex-col gap-2 min-w-0" aria-label="Documentation sections">
          <label className="relative block">
            <span className="sr-only">Filter documentation</span>
            <SearchIcon
              className="h-3.5 w-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--color-text-muted)]"
              aria-hidden="true"
            />
            <input
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter topics…"
              className="w-full rounded-lg border pl-8 pr-2 py-1.5 text-sm bg-transparent"
              style={{ borderColor: 'var(--color-border)', color: 'var(--color-text)' }}
            />
          </label>

          {q && results.length === 0 && (
            <p className="px-2 py-3 text-sm text-[var(--color-text-muted)]">
              No topic matches “{filter}”. Try a feature name such as “flaky”, “ingest” or
              “release gate”.
            </p>
          )}

          {q && results.length > 0 && (
            <>
              <p data-doc-result-count="" role="status" className="px-3 pt-2 eyebrow uppercase text-[var(--color-text-muted)]">
                {results.length === 1 ? '1 topic' : `${results.length} topics`}
              </p>
              <ol data-doc-results="" className="m-0 flex list-none flex-col gap-0.5 p-0">
                {results.map((result) => <DocResult key={result.page.id} result={result} q={q} />)}
              </ol>
            </>
          )}

          {!q && DOC_GROUPS.map((group) => {
            const pages = DOC_PAGES.filter((p) => p.group === group)
            if (pages.length === 0) return null
            return (
              <div key={group}>
                <div className="px-3 pt-2 pb-1 eyebrow uppercase text-[var(--color-text-muted)]">
                  {group}
                </div>
                {pages.map((p) => {
                  const Icon = p.icon
                  const on = p.id === active.id
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => navigate(`/docs/${p.id}`)}
                      aria-current={on ? 'page' : undefined}
                      className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-left transition-colors"
                      style={{
                        background: on
                          ? 'color-mix(in srgb, var(--color-accent) 12%, transparent)'
                          : 'transparent',
                        color: on ? 'var(--color-accent-ink)' : 'var(--color-text-muted)',
                      }}
                    >
                      <Icon className="h-4 w-4 flex-none" aria-hidden="true" />
                      <span className="min-w-0">{p.label}</span>
                      {on && <ChevronRight className="h-3.5 w-3.5 ml-auto flex-none" aria-hidden="true" />}
                    </button>
                  )
                })}
              </div>
            )
          })}
        </nav>

        <div className="min-w-0">
          <div className="card p-5 min-w-0">
            <p className="text-xs text-[var(--color-text-muted)] mb-1">
              {active.group} · {active.summary}
            </p>

            {toc.length > 2 && (
              <details className="mb-4 rounded-lg border p-3" style={{ borderColor: 'var(--color-border)' }}>
                <summary className="text-sm font-medium text-[var(--color-text)] cursor-pointer">
                  On this page
                </summary>
                <ul className="mt-2 space-y-1">
                  {toc.map((h) => (
                    <li key={h.id} style={{ paddingLeft: h.depth === 3 ? 12 : 0 }}>
                      <a
                        href={`#${h.id}`}
                        className="text-sm underline underline-offset-2"
                        style={{ color: 'var(--color-accent-ink)' }}
                      >
                        {h.text}
                      </a>
                    </li>
                  ))}
                </ul>
              </details>
            )}

            <article ref={articleRef} tabIndex={-1} aria-label={active.label}>
              {source ? (
                <DocMarkdown source={source} />
              ) : (
                <p className="text-base text-[var(--color-text-muted)]">
                  This topic has no content yet.
                </p>
              )}
            </article>

            {/*
              Sequential pager. The sidebar groups topics by area, which never
              tells a reader what comes NEXT; this lets someone read the guide
              straight through — the common self-host first-read — without
              returning to the sidebar to find the following topic. Ordering is
              DOC_PAGES' reading order (see adjacentDocPages). A missing prev/next
              (first/last topic) simply leaves that side empty, keeping the
              present link on its usual edge via the spacer.
            */}
            {(prev || next) && (
              <nav
                aria-label="Documentation pages"
                className="mt-6 pt-4 border-t border-[var(--color-border)] flex items-stretch justify-between gap-3"
              >
                {prev ? (
                  <button
                    type="button"
                    onClick={() => navigate(`/docs/${prev.id}`)}
                    rel="prev"
                    className="group flex-1 min-w-0 flex items-center gap-2 rounded-lg border border-[var(--color-border)] px-3 py-2.5 text-left transition-colors hover:border-[var(--color-accent)] hover:bg-[var(--color-bg-secondary)]"
                  >
                    <ChevronLeft className="h-4 w-4 flex-none text-[var(--color-text-muted)] group-hover:text-[var(--color-accent)]" aria-hidden="true" />
                    <span className="min-w-0">
                      <span className="block eyebrow uppercase text-[var(--color-text-muted)]">Previous</span>
                      <span className="block truncate text-sm font-medium text-[var(--color-text)]">{prev.label}</span>
                    </span>
                  </button>
                ) : (
                  <span className="flex-1" aria-hidden="true" />
                )}
                {next ? (
                  <button
                    type="button"
                    onClick={() => navigate(`/docs/${next.id}`)}
                    rel="next"
                    className="group flex-1 min-w-0 flex items-center justify-end gap-2 rounded-lg border border-[var(--color-border)] px-3 py-2.5 text-right transition-colors hover:border-[var(--color-accent)] hover:bg-[var(--color-bg-secondary)]"
                  >
                    <span className="min-w-0">
                      <span className="block eyebrow uppercase text-[var(--color-text-muted)]">Next</span>
                      <span className="block truncate text-sm font-medium text-[var(--color-text)]">{next.label}</span>
                    </span>
                    <ChevronRight className="h-4 w-4 flex-none text-[var(--color-text-muted)] group-hover:text-[var(--color-accent)]" aria-hidden="true" />
                  </button>
                ) : (
                  <span className="flex-1" aria-hidden="true" />
                )}
              </nav>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
