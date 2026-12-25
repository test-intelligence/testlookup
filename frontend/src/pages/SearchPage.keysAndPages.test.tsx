/**
 * Search from the keyboard, page by page, and when an answer is late or
 * missing. The page runs with its real hooks and services; only the HTTP
 * client is a stand-in, so each test sees the request that would be sent.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/services/api'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import SearchPage from './SearchPage'

vi.mock('@/services/api', async (original) => ({ ...(await original<object>()), api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const get = vi.mocked(api.get)
const initial = { project: useProjectStore.getState(), auth: useAuthStore.getState() }
const scrollTo = window.scrollTo

/** How many tests match, whatever the word; a search with no word browses them. */
let matches = 60
const answer = (params: { q: string; page: number; size: number }) => ({
  items: Array.from({ length: Math.min(params.size, matches - (params.page - 1) * params.size) }, (_unused, i) => {
    const n = (params.page - 1) * params.size + i + 1
    return { entity_type: 'test_case', entity_id: `t${n}`, title: `${params.q || 'test'} ${n}`, subtitle: '', project_id: 'p1', navigation_url: `/runs/r/tests/t${n}`, relevance_score: 1, match_reasons: [], metadata: {} }
  }),
  total: matches, query: params.q, search_type: 'keyword', entity_counts: { test_case: matches }, page: params.page, size: params.size, pages: Math.ceil(matches / params.size),
})
const saved = (name: string, q: string, scope: string) =>
  ({ id: `saved-${q}`, user_id: 'me', project_id: 'p1', name, description: null, page: 'search', filters: { kind: 'search', q, scope, mode: 'keyword' }, is_shared: false, is_default: false, created_at: '2026-08-04T10:00:00Z', updated_at: null })

/** The saved searches the server holds. */
let views: ReturnType<typeof saved>[]

const reply = async (url: string, config?: { params?: unknown }): Promise<{ data: unknown }> => {
  if (url.endsWith('/search/global')) return { data: answer(config?.params as never) }
  if (url.endsWith('/search/entity-counts')) return { data: { test_case: 84, test_run: 12, suite: 3, defect: 2, flaky_test: 0, release: 1 } }
  if (url.endsWith('/search/recent')) return { data: { items: [], max: 20, retention_days: 30 } }
  if (url.endsWith('/saved-views')) return { data: views }
  if (url.endsWith('/search/suggested')) {
    const refund = { kind: 'failing_test', label: 'pays a refund', q: 'refund', scope: 'tests', detail: '4 failures' }
    return { data: { project_id: 'p1', window_days: 7, failing_tests: [refund], open_defects: [], active_release: null } }
  }
  return { data: undefined }
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  matches = 60
  views = [saved('Broken logins', 'login', 'tests'), saved('Cart suites', 'cart', 'suites')]
  window.scrollTo = vi.fn() as never // jsdom has none
  useAuthStore.setState({ user: { id: 'me', role: 'TESTER' } as never })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Shop' }, projects: [{ id: 'p1', name: 'Shop' }] } as never)
  get.mockImplementation(reply)
})
afterEach(() => {
  window.scrollTo = scrollTo
  useProjectStore.setState(initial.project, true)
  useAuthStore.setState(initial.auth, true)
})

const show = async (address = '/search') => {
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter initialEntries={[address]}><SearchPage /></MemoryRouter></SWRConfig>)
  await screen.findByText(matches ? /showing 1–25 of 60/ : '0 matches')
}
const box = () => screen.getByRole<HTMLInputElement>('textbox', { name: 'Search across the workspace' })
const type = (words: string) => fireEvent.change(box(), { target: { value: words } })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
/** The searches sent, oldest first. */
const searches = () => get.mock.calls.filter(([url]) => url.endsWith('/search/global')).map(([, config]) => (config as { params: object }).params)
const lastSearch = () => searches().slice(-1)[0]

describe('the keyboard', () => {
  const press = (key: string, where: Element = document.body) => fireEvent.keyDown(where, { key, ctrlKey: true })

  it('Ctrl K goes to the search box and selects what is in it, but not away from a text being written', async () => {
    await show('/search?q=login')
    box().blur()
    press('k')
    expect(box()).toHaveFocus()
    expect([box().selectionStart, box().selectionEnd]).toEqual([0, 5])

    for (const field of [document.createElement('textarea'), Object.assign(document.createElement('input'), { type: 'number' })]) {
      document.body.append(field)
      field.focus()
      press('k', field)
      expect(field).toHaveFocus()
      field.remove()
    }
  })

  it('Ctrl 2 runs the second saved search; a number with nothing saved does nothing', async () => {
    await show()
    await screen.findByText('Cart suites')
    expect(press('3')).toBe(true)
    expect(searches()).toHaveLength(1)
    expect(press('2')).toBe(false)
    await waitFor(() => expect(lastSearch()).toEqual({ q: 'cart', project_id: 'p1', entity_types: 'suite', page: 1, size: 25, record: true }))
    expect(box()).toHaveValue('cart')
    expect(within(screen.getByRole('radiogroup', { name: 'Entity scope' })).getByRole('radio', { name: /^Suites/ })).toBeChecked()
    expect(await screen.findByText('cart 1')).toBeInTheDocument()
  })
})

it('Clear empties the box and leaves the cursor in it, ready for other words', async () => {
  await show('/search?q=login')
  screen.getByRole('button', { name: 'Clear search' }).focus()
  click('Clear search')
  expect(box()).toHaveValue('')
  expect(box()).toHaveFocus()
  expect(searches()).toHaveLength(1)
  expect(screen.queryByRole('button', { name: 'Clear search' })).not.toBeInTheDocument()
})

describe('the searches offered beside the results', () => {
  it.each([
    ['suggested', /pays a refund/, { q: 'refund', entity_types: 'test_case' }, /^Tests/],
    ['saved', /Cart suites/, { q: 'cart', entity_types: 'suite' }, /^Suites/],
  ])('a %s one runs with its own words and scope', async (_label, name, asked, scope) => {
    await show()
    fireEvent.click(await screen.findByRole('button', { name }))
    await waitFor(() => expect(lastSearch()).toEqual({ project_id: 'p1', page: 1, size: 25, record: true, ...asked }))
    expect(box()).toHaveValue(asked.q)
    expect(within(screen.getByRole('radiogroup', { name: 'Entity scope' })).getByRole('radio', { name: scope })).toBeChecked()
  })

  it('a saved one that is deleted leaves the list, and its number goes to the next', async () => {
    vi.mocked(api.delete).mockImplementation(async (url) => { views = views.filter((view) => url !== `/api/v1/saved-views/${view.id}`); return { data: undefined } })
    await show()
    const card = within(await screen.findByTestId('saved-searches'))
    fireEvent.click(card.getAllByRole('button', { name: 'Delete' })[0])
    fireEvent.click(within(card.getByRole('group', { name: 'Delete the saved search “Broken logins”?' })).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.queryByText('Broken logins')).not.toBeInTheDocument())
    fireEvent.keyDown(document.body, { key: '1', ctrlKey: true })
    await waitFor(() => expect(lastSearch()).toMatchObject({ q: 'cart' }))
  })
})

it('an earlier search that fails late neither says so nor takes the newer rows away', async () => {
  await show()
  let refuse: (why: unknown) => void = () => {}
  get.mockReturnValueOnce(new Promise((_resolve, reject) => { refuse = reject }))
  type('slow')
  click('Search')
  type('login')
  click('Search')
  await screen.findByText('login 1')
  refuse(new Error('timeout'))
  await waitFor(() => expect(screen.queryByText('Searching…')).not.toBeInTheDocument())
  expect(screen.queryByTestId('search-failed')).not.toBeInTheDocument()
  expect(screen.getByText('login 1')).toBeInTheDocument()
})

describe('a search that gets no answer', () => {
  const failOnce = () => get.mockImplementationOnce(async () => { throw { response: { status: 503, data: { detail: 'The database is down' } } } })

  it('says why in place of the rows, and Retry asks the same page again', async () => {
    await show('/search?q=login')
    failOnce()
    click('Next page')
    const alert = await screen.findByTestId('search-failed')
    expect(alert).toHaveTextContent('The database is down')
    expect(screen.queryByText('login 1')).not.toBeInTheDocument()
    expect(screen.queryByText(/^Nothing matched/)).not.toBeInTheDocument()
    type('cart')
    click('Retry')
    expect(await screen.findByText('login 26')).toBeInTheDocument()
    expect(lastSearch()).toMatchObject({ q: 'login', page: 2 })
    expect(screen.queryByTestId('search-failed')).not.toBeInTheDocument()
  })

  it('is forgotten when the next one is answered', async () => {
    await show()
    failOnce()
    type('login')
    click('Search')
    await screen.findByTestId('search-failed')
    type('cart')
    click('Search')
    expect(await screen.findByText('cart 1')).toBeInTheDocument()
    expect(screen.queryByTestId('search-failed')).not.toBeInTheDocument()
  })
})

describe('the next page', () => {
  it('asks for the same search again, from the top, without recording it twice', async () => {
    await show('/search?q=login')
    click('Next page')
    expect(await screen.findByText('login 26')).toBeInTheDocument()
    expect(lastSearch()).toEqual({ q: 'login', project_id: 'p1', entity_types: undefined, page: 2, size: 25 })
    expect(screen.getByText(/showing 26–50 of 60/)).toBeInTheDocument()
    expect(window.scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' })
  })

  it('stays with the search on the screen while other words are being typed', async () => {
    await show('/search?q=login')
    type('cart')
    click('Next page')
    await waitFor(() => expect(searches()).toHaveLength(2))
    expect(lastSearch()).toMatchObject({ q: 'login', page: 2 })
    expect(box()).toHaveValue('cart')
  })
})

it('another project is asked for the search on the screen, not for words still being typed', async () => {
  await show('/search?q=login')
  type('cart')
  act(() => useProjectStore.setState({ activeProjectId: 'p2', activeProject: { id: 'p2', name: 'Bank' } } as never))
  await waitFor(() => expect(searches()).toHaveLength(2))
  expect(lastSearch()).toMatchObject({ q: 'login', project_id: 'p2', page: 1 })
})

it('“Nothing matched” names the words that were searched for', async () => {
  matches = 0
  await show('/search?q=logn')
  expect(screen.getByText(/^Nothing matched/)).toHaveTextContent('Nothing matched logn.')
  type('login')
  expect(screen.getByText(/^Nothing matched/)).toHaveTextContent('Nothing matched logn.')
  type('')
  expect(screen.getByText(/^Nothing matched/)).toHaveTextContent('Nothing matched logn.')
})

const scopeChip = (name: RegExp) => within(screen.getByRole('radiogroup', { name: 'Entity scope' })).getByRole('radio', { name })

it('typing does not turn the project’s counts into the matches of a search that was not sent', async () => {
  await show()
  await waitFor(() => expect(scopeChip(/^Tests/)).toHaveTextContent('84'))
  type('cart')
  expect(scopeChip(/^Tests/)).toHaveTextContent('84')
  click('Search')
  await waitFor(() => expect(scopeChip(/^Tests/)).toHaveTextContent('60'))
  type('')
  expect(scopeChip(/^Tests/)).toHaveTextContent('60')
})

it('counts that could not be read are not shown as 0', async () => {
  get.mockImplementation(async (url, config) => { if (url.endsWith('/search/entity-counts')) throw new Error('no'); return reply(url, config) })
  await show()
  expect(screen.getByText(/rows searchable across/)).toHaveTextContent('— rows searchable')
  expect(within(screen.getByRole('radiogroup', { name: 'Entity scope' })).getByRole('radio', { name: /^Tests/ })).not.toHaveTextContent('0')
  expect(scopeChip(/^All/)).toHaveTextContent(/^All$/)
  // Only Flaky has no stored count at any time, and says so.
  expect(scopeChip(/^Tests/)).not.toHaveAttribute('title')
  expect(scopeChip(/^Flaky/)).toHaveAttribute('title', expect.stringContaining('there is no stored count'))
})
