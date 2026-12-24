/**
 * SuiteCasesPage: what the two Move forms send, where a case may go, and what
 * the list shows afterwards or when the move is refused, over the real suite
 * hooks and shared cache (`SuiteCasesPage.test.tsx` covers the tabs, the
 * columns and where the forms open).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { refreshSuites } from '@/hooks/useSuites'
import { patchData } from '@/services/http'
import { suitesService } from '@/services/suitesService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import type { CanonicalTestCase, TestSuite } from '@/types/suites'
import SuiteCasesPage from './SuiteCasesPage'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/http', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/services/http')>()), patchData: vi.fn() }))
vi.mock('@/services/suitesService', () => ({
  suitesService: { get: vi.fn(), list: vi.fn(), listSuiteCases: vi.fn(), linkCanonicalToSuite: vi.fn(), bulkLinkCanonicals: vi.fn() },
}))
// The window's analytics and the charts have their own tests: here the suite never ran.
vi.mock('@/hooks/useMetrics', () => ({ useSuiteDetail: () => ({ data: undefined, isLoading: false, error: undefined }) }))
vi.mock('./SuiteDetailPage', () => ({ SuiteChartsPanel: () => null }))
const service = vi.mocked(suitesService)

const suite = (id: string, name: string, over: Partial<TestSuite> = {}): TestSuite => ({
  id, name, project_id: 'project-1', description: null, is_default: false, tags: null, test_case_count: null, created_at: '2026-10-01T09:00:00Z', updated_at: null, ...over,
})
const testCase = (id: string, name: string): CanonicalTestCase => ({
  id, test_name: name, project_id: 'project-1', test_suite_id: 'suite-a', test_suite_name: 'Login Suite', test_fingerprint: `fp-${id}`, class_name: 'auth.LoginTest',
  status: 'active', source: 'execution', first_seen_run_id: null, last_seen_run_id: null, deleted_at_run_id: null, managed_test_case_id: null, review_tag: null,
  tags: null, run_count: null, created_at: '2026-10-01T09:00:00Z', updated_at: null,
})
const refused = (detail?: string, status = 400) => ({ response: { status, data: { detail } } })
/** What the server holds; a move changes it, every read answers from it. */
let suites: TestSuite[]
let cases: CanonicalTestCase[]
const move = (ids: string[], to: string) => { cases = cases.map((c) => (ids.includes(c.id) ? { ...c, test_suite_id: to } : c)) }

function open(suiteId = 'suite-a') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={[`/suites/${suiteId}`]}>
        <Routes>
          <Route path="/suites/:suiteId" element={<SuiteCasesPage />} />
          <Route path="*" element={<p>Another page</p>} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}
const listed = () => screen.queryAllByRole('link', { name: /^test_/ }).map((link) => link.textContent)
const openMove = async (name: string) =>
  fireEvent.click(within((await screen.findByRole('link', { name })).closest('tr') as HTMLElement).getByRole('button', { name: 'Move' }))
const tick = async (...names: string[]) => { for (const name of names) fireEvent.click(await screen.findByLabelText(`Select ${name}`)) }
const bar = () => screen.queryByRole('region', { name: 'Bulk actions' })
const openBulk = () => fireEvent.click(within(bar() as HTMLElement).getByRole('button', { name: 'Move' }))
/** The Move form that is open (a row's or the bulk one: never both). */
const form = () => within(screen.getByRole('region', { name: /^Move / }))
const target = () => form().getByLabelText('Target suite') as HTMLSelectElement
const choose = (id: string) => fireEvent.change(target(), { target: { value: id } })
const offered = () => within(target()).getAllByRole('option').map((o) => o.textContent)
const submit = () => form().getByRole('button', { name: /^Mov(e|ing)/ })
const formGone = () => waitFor(() => expect(screen.queryByRole('region', { name: /^Move / })).toBeNull())

beforeEach(() => {
  vi.resetAllMocks()
  suites = [suite('suite-a', 'Login Suite'), suite('suite-b', 'Regression'), suite('suite-all', 'All Tests', { is_default: true })]
  cases = [testCase('c-login', 'test_login'), testCase('c-logout', 'test_logout'), testCase('c-reset', 'test_reset')]
  service.get.mockImplementation(async (id) => {
    const found = suites.find((s) => s.id === id)
    if (!found) throw refused('Test suite not found', 404)
    return found
  })
  service.list.mockImplementation(async (projectId) => {
    const items = suites.filter((s) => !projectId || s.project_id === projectId)
    return { items, total: items.length }
  })
  service.listSuiteCases.mockImplementation(async (id) => {
    const items = cases.filter((c) => c.test_suite_id === id)
    return { items, total: items.length }
  })
  act(() => {
    useAuthStore.setState({ user: { id: 'eng', role: 'QA_ENGINEER' } as never })
    useProjectStore.setState({ activeProjectId: 'project-1', activeProject: { id: 'project-1', name: 'Web Shop' } as never })
  })
})
afterEach(() => act(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
}))

describe('SuiteCasesPage: Move one case', () => {
  it('sends that case to the chosen suite; it leaves the list and the count', async () => {
    let answer: () => void = () => undefined
    let readAgain: () => void = () => undefined
    service.linkCanonicalToSuite.mockReturnValueOnce(new Promise((done) => { answer = () => { move(['c-logout'], 'suite-b'); done(cases[1]) } }))
    open()
    await openMove('test_logout')
    choose('suite-b')
    fireEvent.click(form().getByRole('button', { name: 'Move to Regression' }))
    expect(submit()).toBeDisabled()
    expect(submit()).toHaveTextContent('Moving…')
    service.listSuiteCases.mockReturnValueOnce(new Promise((done) => { readAgain = () => done({ items: cases.filter((c) => c.test_suite_id === 'suite-a'), total: 2 }) }))
    await act(async () => answer())
    expect(service.linkCanonicalToSuite.mock.calls).toEqual([['c-logout', 'suite-b']])
    expect(toast.success).toHaveBeenCalledWith('Moved "test_logout" to Regression')
    // Done is done: the form does not wait for the list.
    expect(screen.queryByRole('region', { name: /^Move / })).toBeNull()
    await act(async () => readAgain())
    await waitFor(() => expect(listed()).toEqual(['test_login', 'test_reset']))
    expect(screen.getByRole('tab', { name: /^Tests/ })).toHaveTextContent('Tests2')
  })

  it.each([
    { detail: 'Suite was deleted', says: 'Suite was deleted' },
    { detail: undefined, says: 'Failed to move test case' },
  ])('a refusal says "$says" and keeps the row and the chosen suite', async ({ detail, says }) => {
    service.linkCanonicalToSuite.mockRejectedValueOnce(refused(detail))
    open()
    await openMove('test_login')
    choose('suite-b')
    fireEvent.click(submit())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    expect(toast.success).not.toHaveBeenCalled()
    await waitFor(() => expect(submit()).toBeEnabled())
    expect(target()).toHaveValue('suite-b')
    expect(listed()).toEqual(['test_login', 'test_logout', 'test_reset'])
  })

  it('pressing the same row’s Move again keeps the chosen suite; Cancel sends nothing', async () => {
    open()
    await openMove('test_login')
    choose('suite-b')
    await openMove('test_login')
    expect(screen.queryByText(/Discard your changes/)).toBeNull()
    expect(target()).toHaveValue('suite-b')
    fireEvent.click(form().getByRole('button', { name: 'Cancel' }))
    await formGone()
    expect(service.linkCanonicalToSuite).not.toHaveBeenCalled()
  })
})

describe('SuiteCasesPage: where a case may go', () => {
  it('in All Projects, only to the other suites of this suite’s own project', async () => {
    act(() => useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null }))
    suites.push(suite('suite-x', 'Search Smoke', { project_id: 'project-2' }))
    open()
    await openMove('test_login')
    await waitFor(() => expect(offered()).toEqual(['Choose a suite', 'Regression', 'All Tests (default)']))
    expect(service.list.mock.calls).toEqual([[null]])
    fireEvent.click(form().getByRole('button', { name: 'Close' }))
    await tick('test_login')
    openBulk()
    expect(offered()).toEqual(['Choose a suite', 'Regression', 'All Tests (default)'])
  })

  it('with another project selected, to the other suites of this suite’s own project too', async () => {
    act(() => useProjectStore.setState({ activeProjectId: 'project-2', activeProject: { id: 'project-2', name: 'Search' } as never }))
    suites.push(suite('suite-x', 'Search Smoke', { project_id: 'project-2' }))
    open()
    await openMove('test_login')
    await waitFor(() => expect(offered()).toEqual(['Choose a suite', 'Regression', 'All Tests (default)']))
  })

  it('a list of suites that could not be read is not "no other suites", in either form', async () => {
    service.list.mockRejectedValue(refused('Database is busy', 503))
    open()
    await openMove('test_login')
    await waitFor(() => expect(offered()).toEqual(['Could not load the suites. Reload the page to try again.']))
    fireEvent.click(form().getByRole('button', { name: 'Close' }))
    await tick('test_login')
    openBulk()
    expect(offered()).toEqual(['Could not load the suites. Reload the page to try again.'])
  })

  it('with no other suite both forms say so and send nothing, not even on Enter', async () => {
    suites = [suites[0]]
    open()
    await openMove('test_login')
    expect(offered()).toEqual(['No other suites available'])
    expect(submit()).toBeDisabled()
    fireEvent.submit(target().closest('form') as HTMLFormElement)
    await tick('test_login')
    openBulk()
    expect(offered()).toEqual(['No other suites available'])
    expect(submit()).toBeDisabled()
    fireEvent.submit(target().closest('form') as HTMLFormElement)
    expect(service.linkCanonicalToSuite).not.toHaveBeenCalled()
    expect(service.bulkLinkCanonicals).not.toHaveBeenCalled()
  })
})

describe('SuiteCasesPage: Move the ticked cases', () => {
  it('sends exactly the ticked ones, says how many moved and why the rest did not, and unticks them', async () => {
    let answer: () => void = () => undefined
    service.bulkLinkCanonicals.mockReturnValueOnce(new Promise((done) => {
      answer = () => { move(['c-login', 'c-logout', 'c-reset'], 'suite-b'); done({ moved: 1, skipped_already_in_target: 1, missing_ids: ['c-reset'] }) }
    }))
    cases.push(testCase('c-stays', 'test_stays'))
    open()
    await tick('test_login', 'test_logout', 'test_reset', 'test_stays')
    await tick('test_stays')
    openBulk()
    choose('suite-b')
    fireEvent.click(form().getByRole('button', { name: 'Move 3 to Regression' }))
    expect(submit()).toBeDisabled()
    await act(async () => answer())
    expect(service.bulkLinkCanonicals.mock.calls).toEqual([['suite-b', ['c-login', 'c-logout', 'c-reset']]])
    expect(toast.success).toHaveBeenCalledWith('Moved 1 of 3 to Regression · 1 already there · 1 not found')
    await waitFor(() => expect(listed()).toEqual(['test_stays']))
    expect(bar()).toBeNull()
    await formGone()
  })

  it('sends them in the order in which they were ticked', async () => {
    service.bulkLinkCanonicals.mockResolvedValueOnce({ moved: 2, skipped_already_in_target: 0, missing_ids: [] })
    open()
    await tick('test_reset', 'test_login')
    openBulk()
    choose('suite-b')
    fireEvent.click(submit())
    await formGone()
    expect(service.bulkLinkCanonicals.mock.calls).toEqual([['suite-b', ['c-reset', 'c-login']]])
  })

  it('names no exception when every one moved', async () => {
    service.bulkLinkCanonicals.mockImplementationOnce(async (to, ids) => { move(ids, to); return { moved: ids.length, skipped_already_in_target: 0, missing_ids: [] } })
    open()
    fireEvent.click(await screen.findByLabelText('Select all'))
    openBulk()
    choose('suite-all')
    fireEvent.click(submit())
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Moved 3 of 3 to All Tests'))
    expect(await screen.findByText('No test cases in this suite')).toBeInTheDocument()
  })

  it.each([
    { detail: 'Cannot move test cases to a suite in a different project', says: 'Cannot move test cases to a suite in a different project' },
    { detail: undefined, says: 'Failed to move test cases' },
  ])('a refusal says "$says" and keeps the ticks and the chosen suite', async ({ detail, says }) => {
    service.bulkLinkCanonicals.mockRejectedValueOnce(refused(detail))
    open()
    await tick('test_login', 'test_reset')
    openBulk()
    choose('suite-b')
    // The bar's Move again changes nothing and asks nothing.
    openBulk()
    expect(screen.queryByText(/Discard your changes/)).toBeNull()
    expect(target()).toHaveValue('suite-b')
    fireEvent.click(submit())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    await waitFor(() => expect(submit()).toBeEnabled())
    expect(target()).toHaveValue('suite-b')
    expect(screen.getByText('2 selected')).toBeInTheDocument()
    expect(listed()).toHaveLength(3)
  })

  it('takes 200 at a time, the most the server moves at once', async () => {
    cases = Array.from({ length: 201 }, (_, i) => testCase(`c-${i}`, `test_${i}`))
    open()
    fireEvent.click(await screen.findByLabelText('Select all'))
    expect(bar()).toHaveTextContent('201 selected(max 200 per move)')
    expect(within(bar() as HTMLElement).getByRole('button', { name: 'Move' })).toBeDisabled()
    await tick('test_0')
    expect(bar()).toHaveTextContent(/^200 selected Move/)
    expect(within(bar() as HTMLElement).getByRole('button', { name: 'Move' })).toBeEnabled()
  })

  it('Deselect all takes the open form with the ticks', async () => {
    open()
    fireEvent.click(await screen.findByLabelText('Select all'))
    openBulk()
    fireEvent.click(screen.getByLabelText('Deselect all'))
    expect(bar()).toBeNull()
    await formGone()
    await tick('test_login')
    expect(screen.queryByRole('region', { name: /^Move / })).toBeNull()
    expect(service.bulkLinkCanonicals).not.toHaveBeenCalled()
  })

  it('a ticked case that its own Move took away is not moved again with the rest', async () => {
    service.linkCanonicalToSuite.mockImplementationOnce(async (id, to) => { move([id], to); return cases[0] })
    service.bulkLinkCanonicals.mockImplementationOnce(async (to, ids) => { move(ids, to); return { moved: ids.length, skipped_already_in_target: 0, missing_ids: [] } })
    open()
    await tick('test_login', 'test_logout')
    await openMove('test_login')
    choose('suite-b')
    fireEvent.click(submit())
    await waitFor(() => expect(listed()).toEqual(['test_logout', 'test_reset']))
    await formGone()
    openBulk()
    choose('suite-all')
    fireEvent.click(submit())
    await waitFor(() => expect(service.bulkLinkCanonicals.mock.calls).toEqual([['suite-all', ['c-logout']]]), { timeout: 1000 })
  })

  it('a ticked case that someone else moved away is no longer counted, nor moved with the rest', async () => {
    service.bulkLinkCanonicals.mockResolvedValueOnce({ moved: 1, skipped_already_in_target: 0, missing_ids: [] })
    open()
    await tick('test_login', 'test_logout')
    expect(screen.getByText('2 selected')).toBeInTheDocument()
    move(['c-login'], 'suite-b')
    await act(async () => { await refreshSuites() })
    await waitFor(() => expect(screen.getByText('1 selected')).toBeInTheDocument())
    openBulk()
    choose('suite-all')
    fireEvent.click(submit())
    await waitFor(() => expect(service.bulkLinkCanonicals.mock.calls).toEqual([['suite-all', ['c-logout']]]))
  })
})

describe('SuiteCasesPage: reads and the header', () => {
  it('a suite that is gone is "not found", with none of the page', async () => {
    open('suite-gone')
    expect(await screen.findByText('Suite not found')).toBeInTheDocument()
    expect(screen.queryByRole('tab')).toBeNull()
  })

  it('a suite that could not be read is not called deleted: it says why, and Retry opens it', async () => {
    service.get.mockRejectedValueOnce(refused('Database is busy', 503))
    open()
    expect(await screen.findByText('Database is busy')).toBeInTheDocument()
    expect(screen.queryByText('Suite not found')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Login Suite' })).toBeInTheDocument()
  })

  it('a failed read of the open suite takes nothing off the page', async () => {
    open()
    await screen.findByRole('link', { name: 'test_login' })
    service.get.mockRejectedValue(refused('Database is busy', 503))
    await act(async () => { await refreshSuites() })
    expect(service.get).toHaveBeenCalledTimes(2)
    expect(listed()).toEqual(['test_login', 'test_logout', 'test_reset'])
  })

  it('a catalog that could not be read is not called empty', async () => {
    service.listSuiteCases.mockRejectedValue(refused('Database is busy'))
    open()
    const panel = await screen.findByRole('tabpanel', { name: 'Tests' })
    await waitFor(() => expect(panel).not.toBeEmptyDOMElement())
    await waitFor(() => expect(panel.querySelector('.animate-spin')).toBeNull())
    expect(within(panel).queryByText('No test cases in this suite')).toBeNull()
    expect(within(panel).getByRole('alert')).toHaveTextContent('Database is busy')
    service.listSuiteCases.mockResolvedValue({ items: cases, total: cases.length })
    fireEvent.click(within(panel).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(listed()).toEqual(['test_login', 'test_logout', 'test_reset']))
  })

  it('Edit suite puts the saved name in the header; left unchanged it closes at once', async () => {
    vi.mocked(patchData).mockImplementationOnce(async () => { suites[0] = { ...suites[0], name: 'Sign-in' }; return suites[0] })
    open()
    const edit = () => within(screen.getByRole('region', { name: 'Edit suite' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Edit suite' }))
    fireEvent.click(edit().getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name: 'Edit suite' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Edit suite' }))
    fireEvent.change(edit().getByLabelText('Name'), { target: { value: 'Sign-in' } })
    fireEvent.click(edit().getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Sign-in' })).toBeInTheDocument()
    expect(vi.mocked(patchData).mock.calls).toEqual([['/api/v1/suites/suite-a', { name: 'Sign-in' }, { suppressToast: true }]])
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Edit suite' })).toBeNull())
  })
})
