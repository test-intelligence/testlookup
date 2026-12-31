/**
 * W12 SRCH-04 — the filter chips on /search (contract §2.3, test 7).
 *
 * After a search answers, the applied filters (`parsed.filters`) are chips in
 * the command bar, as React text; each × removes that token from the query and
 * re-runs it. Every `parsed.notes` line is shown verbatim. The Syntax help is a
 * closed Disclosure in the page that lists the eight keys. A plain query has no
 * chips row at all.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SearchPage from './SearchPage'
import type { GlobalSearchResponse, SearchParsed } from '@/types/search'

const mockGlobalSearch = vi.fn()

vi.mock('@/services/searchService', () => ({
  searchService: {
    search: vi.fn(),
    globalSearch: (...args: unknown[]) => mockGlobalSearch(...args),
    getIndexStatus: vi.fn().mockResolvedValue({ status: 'healthy', document_count: 10, last_indexed_at: null }),
    getEntityCounts: vi.fn().mockResolvedValue({ test_case: 3, test_run: 1, suite: 1, defect: 0, flaky_test: 0, release: 0 }),
    triggerReindex: vi.fn(),
    findSimilar: vi.fn(),
    recent: vi.fn().mockResolvedValue({ items: [], max: 20, retention_days: 30 }),
    clearRecent: vi.fn(),
    suggested: vi.fn().mockResolvedValue({ project_id: 'proj-1', window_days: 7, failing_tests: [], open_defects: [], active_release: null }),
    usage: vi.fn(),
  },
}))
vi.mock('@/services/savedViewsService', () => ({ listSavedViews: vi.fn().mockResolvedValue([]) }))
vi.mock('@/services/http', () => ({ getData: vi.fn(), postData: vi.fn(), putData: vi.fn(), patchData: vi.fn(), deleteData: vi.fn() }))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: vi.fn((selector: (state: unknown) => unknown) => selector({
    activeProjectId: 'proj-1',
    activeProject: { id: 'proj-1', name: 'One' },
    projects: [{ id: 'proj-1', name: 'One' }],
    setActiveProject: vi.fn(),
  })),
}))
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }))

const Q = 'status:failed suite:"API Regression" checkout since:7d foo:bar'

const PARSED: SearchParsed = {
  text: 'checkout foo:bar',
  filters: [
    { key: 'status', value: 'failed', raw: 'status:failed', start: 0, end: 13 },
    { key: 'suite', value: 'API Regression', raw: 'suite:"API Regression"', start: 14, end: 36 },
    { key: 'since', value: '7d', raw: 'since:7d', start: 46, end: 54 },
  ],
  ignored_tokens: [
    { token: 'foo:bar', key: 'foo', reason: 'unknown_key', message: 'unknown filter foo: searched as text', start: 55, end: 62 },
  ],
  unsupported_by: { defect: ['suite'] },
  searched_entity_types: ['test_case', 'test_run', 'suite', 'flaky_test', 'release'],
  release_unresolved: null,
  notes: [
    'unknown filter foo: searched as text',
    'suite: is not supported for Defects, so no defects were searched.',
  ],
}

function answer(parsed?: SearchParsed): GlobalSearchResponse {
  return {
    items: [{
      entity_type: 'test_case', entity_id: 'tc-1', title: 'checkout total', subtitle: 'API Regression · FAILED',
      project_id: 'proj-1', project_name: 'One', navigation_url: '/runs/r/tests/tc-1', relevance_score: 0.9,
      match_reasons: [], metadata: {},
    }],
    total: 1, query: 'q', search_type: 'keyword', entity_counts: { test_case: 1 }, page: 1, size: 25, pages: 1,
    ...(parsed ? { parsed } : {}),
  }
}

function renderAt(url: string) {
  return render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/search" element={<SearchPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}

const chipsRow = () => document.querySelector('[data-search-chips]') as HTMLElement | null
const keysRow = () => document.querySelector('[data-search-keys]') as HTMLElement
const box = () => screen.getByRole<HTMLInputElement>('textbox', { name: 'Search across the workspace' })
const suggestions = () => Array.from(document.querySelectorAll('[data-search-key-suggestion]')).map((row) => row.getAttribute('data-search-key-suggestion'))
/** The searches that carried words (the page's own first read browses with an empty query). */
const typedSearches = () => mockGlobalSearch.mock.calls.map(([params]) => (params as { q: string }).q).filter((q) => q !== '')
/** Types into the box as a person does: the caret ends behind the text. */
function typeInto(text: string) {
  box().focus()
  fireEvent.change(box(), { target: { value: text } })
}

beforeEach(() => {
  localStorage.clear()
  mockGlobalSearch.mockReset()
  mockGlobalSearch.mockResolvedValue(answer(PARSED))
})

describe('SearchPage — filter chips', () => {
  it('renders one chip per applied filter, as text, inside the command bar, and the notes verbatim', async () => {
    renderAt(`/search?q=${encodeURIComponent(Q)}&scope=all`)
    await screen.findByText('checkout total')

    const row = chipsRow() as HTMLElement
    expect(row).not.toBeNull()
    expect(screen.getByRole('region', { name: 'Search' }).contains(row)).toBe(true)
    expect(within(row).getByText('Filters')).toBeInTheDocument()
    const chips = Array.from(row.querySelectorAll('[data-search-chip]')).map((chip) => chip.textContent)
    expect(chips).toEqual(['status: failed', 'suite: API Regression', 'since: 7d'])
    expect(row.querySelector('[data-search-chip="suite"]')).toHaveAttribute('title', 'suite:"API Regression"')

    const notes = Array.from(row.querySelectorAll('[data-search-notes] li'))
    expect(notes.map((li) => li.textContent)).toEqual(PARSED.notes)
    // An ignored token reads muted; an unsupported filter reads in warning ink.
    expect(notes[0].className).toContain('--color-text-muted')
    expect(notes[1].className).toContain('--ui-warning-ink')
  })

  it('× removes that filter from the query and re-runs it', async () => {
    renderAt(`/search?q=${encodeURIComponent(Q)}&scope=all`)
    await screen.findByText('checkout total')
    expect(mockGlobalSearch).toHaveBeenLastCalledWith(expect.objectContaining({ q: Q, record: true }))

    fireEvent.click(screen.getByRole('button', { name: 'Remove since: 7d' }))
    const rewritten = 'status:failed suite:"API Regression" checkout foo:bar'
    expect(screen.getByRole('textbox', { name: 'Search across the workspace' })).toHaveValue(rewritten)
    await waitFor(() => expect(mockGlobalSearch).toHaveBeenLastCalledWith(expect.objectContaining({ q: rewritten, record: true })))

    fireEvent.click(screen.getByRole('button', { name: 'Remove suite: API Regression' }))
    await waitFor(() => expect(mockGlobalSearch).toHaveBeenLastCalledWith(
      expect.objectContaining({ q: 'status:failed checkout foo:bar' }),
    ))
  })

  it('the Syntax help is closed by default and lists the eight keys when opened', async () => {
    renderAt(`/search?q=${encodeURIComponent(Q)}&scope=all`)
    await screen.findByText('checkout total')

    // Issue 999: Syntax is in the command bar's always-shown keys row, not in the chips row.
    expect(within(chipsRow() as HTMLElement).queryByRole('button', { name: /Syntax/ })).toBeNull()
    const toggle = within(keysRow()).getByRole('button', { name: /Syntax/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(document.querySelector('[data-search-syntax]')).toBeNull()
    expect(document.querySelector('[role="dialog"]')).toBeNull()

    fireEvent.click(toggle)
    const keys = Array.from(document.querySelectorAll('[data-syntax-key]')).map((row) => row.getAttribute('data-syntax-key'))
    expect(keys).toEqual(['status', 'suite', 'branch', 'env', 'type', 'since', 'release', 'owner'])
    const table = screen.getByRole('table')
    expect(within(table).getByRole('columnheader', { name: 'Key' })).toBeInTheDocument()
    expect(within(table).getByRole('columnheader', { name: 'Applies to' })).toBeInTheDocument()
  })

  it('a hostile filter value is text, never markup', async () => {
    mockGlobalSearch.mockResolvedValue(answer({
      ...PARSED,
      filters: [{ key: 'owner', value: '<img src=x onerror=alert(1)>', raw: 'owner:<img src=x onerror=alert(1)>', start: 0, end: 34 }],
      ignored_tokens: [],
      notes: ['No release named "<b>9.9</b>" in your projects.'],
    }))
    renderAt('/search?q=owner%3A%3Cimg&scope=all')
    await screen.findByText('checkout total')
    const row = chipsRow() as HTMLElement
    expect(row.querySelector('img')).toBeNull()
    expect(row.querySelector('b')).toBeNull()
    expect(within(row).getByText('owner: <img src=x onerror=alert(1)>')).toBeInTheDocument()
    expect(within(row).getByText('No release named "<b>9.9</b>" in your projects.')).toBeInTheDocument()
  })

  it('a plain query (no filter, no note) has no chips row', async () => {
    mockGlobalSearch.mockResolvedValue(answer({
      text: 'checkout', filters: [], ignored_tokens: [], unsupported_by: {}, searched_entity_types: ['test_case'], notes: [],
    }))
    renderAt('/search?q=checkout&scope=all')
    await screen.findByText('checkout total')
    expect(chipsRow()).toBeNull()
  })

  it('an answer without `parsed` (an older server) renders no chips', async () => {
    mockGlobalSearch.mockResolvedValue(answer())
    renderAt('/search?q=checkout&scope=all')
    await screen.findByText('checkout total')
    expect(chipsRow()).toBeNull()
  })
})

// Issue 999: "The search box lists its filter keys before any search."
describe('SearchPage — the filter keys, before any search (issue 999)', () => {
  const KEYS = ['status', 'suite', 'branch', 'env', 'type', 'since', 'release', 'owner']

  it('lists the eight keys and Syntax inside the command bar with the box empty and nothing searched', async () => {
    // The page's own first read (an empty query) answers with no `parsed` block.
    mockGlobalSearch.mockResolvedValue(answer())
    renderAt('/search')
    await screen.findByRole('textbox', { name: 'Search across the workspace' })
    expect(typedSearches()).toEqual([])
    const row = keysRow()
    expect(screen.getByRole('region', { name: 'Search' }).contains(row)).toBe(true)
    expect(within(row).getByText('Filter keys')).toHaveClass('eyebrow')
    expect(Array.from(row.querySelectorAll('[data-search-key]')).map((key) => key.textContent)).toEqual(KEYS.map((key) => `${key}:`))
    // Each key says what it looks like and where it applies.
    expect(row.querySelector('[data-search-key="status"]')).toHaveAttribute('title', 'status:failed (Tests, Runs)')
    const toggle = within(row).getByRole('button', { name: /Syntax/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(Array.from(document.querySelectorAll('[data-syntax-key]')).map((tr) => tr.getAttribute('data-syntax-key'))).toEqual(KEYS)
    expect(chipsRow()).toBeNull()
  })

  it('the placeholder has one example, and it uses a key the box accepts', async () => {
    renderAt('/search')
    const placeholder = (await screen.findByRole('textbox', { name: 'Search across the workspace' })).getAttribute('placeholder') ?? ''
    expect(placeholder).toBe('Search test names, errors, builds, branches… Example: checkout status:failed')
    expect(placeholder.match(/[a-z]+:[a-z]+/g)).toEqual(['status:failed'])
  })

  it('suggests the keys a word begins while it is typed, and a pick completes the word', async () => {
    renderAt('/search')
    await screen.findByRole('textbox', { name: 'Search across the workspace' })
    expect(suggestions()).toEqual([])

    typeInto('checkout s')
    expect(suggestions()).toEqual(['status', 'suite', 'since'])
    typeInto('checkout st')
    expect(suggestions()).toEqual(['status'])
    const list = document.querySelector('[data-search-key-suggestions]') as HTMLElement
    expect(list).toHaveTextContent('status:failed')
    expect(list).toHaveTextContent('Tests, Runs')
    expect(list.closest('[role="dialog"]')).toBeNull()

    fireEvent.click(document.querySelector('[data-search-key-suggestion="status"]') as HTMLElement)
    expect(box()).toHaveValue('checkout status:')
    await waitFor(() => expect(box().selectionStart).toBe('checkout status:'.length))
    expect(box()).toHaveFocus()
    // The key is complete: nothing more to suggest, and nothing was searched by picking.
    expect(suggestions()).toEqual([])
    expect(typedSearches()).toEqual([])
  })

  it('suggests nothing for a word no key begins, for a value, or inside quotes; a search puts the list away', async () => {
    renderAt('/search')
    await screen.findByRole('textbox', { name: 'Search across the workspace' })
    for (const text of ['checkout', 'status:fa', 'suite:"API re', 'checkout ']) {
      typeInto(text)
      expect(suggestions(), text).toEqual([])
    }
    typeInto('rel')
    expect(suggestions()).toEqual(['release'])
    fireEvent.submit(box().closest('form') as HTMLFormElement)
    expect(suggestions()).toEqual([])
    await waitFor(() => expect(mockGlobalSearch).toHaveBeenCalledWith(expect.objectContaining({ q: 'rel' })))
  })

  it('a key in the row goes at the end of what is typed, or completes the word that begins it', async () => {
    renderAt('/search')
    await screen.findByRole('textbox', { name: 'Search across the workspace' })
    const key = (name: string) => keysRow().querySelector(`[data-search-key="${name}"]`) as HTMLElement

    fireEvent.click(key('since'))
    expect(box()).toHaveValue('since:')
    typeInto('since:7d checkout')
    fireEvent.click(key('status'))
    expect(box()).toHaveValue('since:7d checkout status:')
    typeInto('since:7d checkout bra')
    fireEvent.click(key('branch'))
    expect(box()).toHaveValue('since:7d checkout branch:')
    await waitFor(() => expect(box()).toHaveFocus())
  })
})

