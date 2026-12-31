/**
 * /test-management Cases: the list's own controls (the "/" key, Automation
 * tests, Type and Suite, an empty answer, a refused retirement, the bulk bar's
 * page, a failed export, the last run, Escape, a project switch).
 *
 * The real hooks run on a fresh SWR cache and only the services are stubbed,
 * so "the list asks for X" is the request that left, project first.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { SWRConfig } from 'swr'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useLibraryHealth } from '@/hooks/useTestLibrary'
import { api } from '@/services/api'
import { onboardingService } from '@/services/onboardingService'
import { projectsService } from '@/services/projectsService'
import { suitesService } from '@/services/suitesService'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { LIBRARY_HEALTH_FIXTURE } from '@/test/testLibraryMocks'
import type { ManagedTestCase } from '@/types/test-management'
import TestManagementPage from './TestManagementPage'
import { EXPORT_FAILED } from './test-management/exportCasesModel'

const flags = vi.hoisted(() => ({ lifecycleV2: true }))
vi.mock('@/services/savedViewsService', () => ({ listSavedViews: vi.fn(async () => []) }))
vi.mock('@/services/caseImportService', () => ({
  caseImportService: { list: vi.fn(async () => ({ items: [], total: 0, check: null })) },
}))
vi.mock('@/hooks/useFeatureFlags', () => ({
  useFeatureEnabled: (flag: string) => flag === 'test_case_lifecycle_v2' && flags.lifecycleV2,
}))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('@/hooks/useNow', () => ({ useNow: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('@/hooks/useDataFreshness', () => ({ useDataFreshness: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    testManagementService: {
      ...real.testManagementService,
      listCases: vi.fn(), getCase: vi.fn(), getAuditLog: vi.fn(), getCaseReviews: vi.fn(), transitionCase: vi.fn(), deleteCase: vi.fn(),
      getEvidenceGaps: vi.fn(), listStrategies: vi.fn(),
    },
  }
})
vi.mock('@/services/testCaseEditingService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testCaseEditingService')>()
  return { ...real, testCaseEditingService: { ...real.testCaseEditingService, bulkUpdate: vi.fn() } }
})
// The Audit tab reads the project's earlier exports when it opens: there are none.
vi.mock('@/services/caseExportJobService', () => ({ caseExportJobService: { list: async () => [] } }))
const roleHere = vi.hoisted(() => vi.fn())
vi.mock('@/services/permissionsService', () => ({ permissionsService: { getMine: (id: string) => roleHere(id) } }))
vi.mock('@/services/suitesService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/suitesService')>()
  return { suitesService: { ...real.suitesService, listOrphanedCanonicals: vi.fn() } }
})
vi.mock('@/services/projectsService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/projectsService')>()
  return { ...real, projectsService: { ...real.projectsService, update: vi.fn() } }
})

const service = vi.mocked(testManagementService)
const bulkUpdate = vi.mocked(testCaseEditingService.bulkUpdate)
const mutateHealth = vi.fn()

function base(overrides: Partial<ManagedTestCase>): ManagedTestCase {
  return {
    id: 'case-x', project_id: 'project-1', title: 'x', test_type: 'functional', priority: 'high',
    severity: 'major', test_suite_id: null, status: 'draft', version: 1, is_automated: false,
    automation_status: 'not_automated', ai_generated: false, source: 'managed', author_id: 'u-author',
    allowed_actions: ['deprecate'], reason_required_actions: ['deprecate'],
    created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-09T00:00:00Z', ...overrides,
  }
}

const REFUND = base({ id: 'c-1', title: 'Verify refund email', version: 3 })
const SSO = base({ id: 'c-2', title: 'Sign in with SSO', version: 4 })
const CART = base({ id: 'c-3', title: 'Cart keeps its items', version: 1 })
const OTHER = base({ id: 'c-9', project_id: 'project-2', title: 'Ship an order' })

const pageOf = (items: ManagedTestCase[], { page = 1, pages = 1, total = items.length } = {}) =>
  ({ items, total, page, size: 25, pages })

function Where() { return <output data-testid="search">{useLocation().search}</output> }
const search = () => screen.getByTestId('search').textContent ?? ''

const mount = (query = '', beside: ReactNode = null) => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
    <MemoryRouter initialEntries={[`/test-management${query}`]}>
      <Where />
      {beside}
      <Routes>
        <Route path="/test-management" element={<TestManagementPage />} />
        <Route path="/runs/r-7" element={<h1>Run 7</h1>} />
      </Routes>
    </MemoryRouter>
  </SWRConfig>,
)

/** The page, on its Cases tab, once the list has answered. */
async function arrive(query = '', beside: ReactNode = null) {
  const view = mount(query, beside)
  await waitFor(() => expect(document.querySelector('[data-cases-footer-count]') ?? screen.queryByText(EMPTY)).not.toBeNull())
  return view
}

const EMPTY = 'No test cases match your filters.'
const ALL = { page: 1, size: 25, include_automation: true }
const row = (id: string) => document.querySelector<HTMLElement>(`tr[data-case-row="${id}"]`)
const pane = (title: string) => screen.queryByRole('complementary', { name: title })
const searchBox = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Search cases' })
const button = (name: string) => screen.getByRole('button', { name })
const tick = (tc: ManagedTestCase) => fireEvent.click(screen.getByRole('checkbox', { name: `Select ${tc.title}` }))
const openCase = (tc: ManagedTestCase) => fireEvent.click(row(tc.id) as HTMLElement)
/** The last list request: [project, params]. */
const lastRead = () => service.listCases.mock.lastCall

/** Toggle one option of a filter, then close the filter again. */
function pick(label: string, option: string) {
  const trigger = screen.getByRole('button', { name: new RegExp(`^${label}`) })
  fireEvent.click(trigger)
  fireEvent.click(screen.getByRole('option', { name: option }))
  fireEvent.click(trigger)
}

function health(overrides: Partial<typeof LIBRARY_HEALTH_FIXTURE> = {}) {
  vi.mocked(useLibraryHealth).mockReturnValue({
    data: { ...LIBRARY_HEALTH_FIXTURE, ...overrides }, error: undefined, isLoading: false, mutate: mutateHealth,
  } as unknown as ReturnType<typeof useLibraryHealth>)
}

const switchTo = (id: string) =>
  act(() => useProjectStore.setState({ activeProjectId: id, activeProject: { id, name: id } as never }))

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  flags.lifecycleV2 = true
  act(() => useAuthStore.setState({ user: { id: 'u-1', username: 'qa', role: 'QA_LEAD' } as never }))
  roleHere.mockImplementation(async (id: string) => ({ project_id: id, project_role: 'QA_LEAD' }))
  switchTo('project-1')
  health()
  service.listCases.mockResolvedValue(pageOf([REFUND, SSO, CART]))
  service.getAuditLog.mockResolvedValue({ items: [], total: 0, page: 1, size: 5, pages: 0 })
  service.getCaseReviews.mockResolvedValue([])
  service.getEvidenceGaps.mockResolvedValue({ items: [], total: 0 } as never)
  service.listStrategies.mockResolvedValue([])
  vi.mocked(suitesService.listOrphanedCanonicals).mockResolvedValue({ items: [], total: 0 } as never)
})
afterEach(() => {
  vi.restoreAllMocks()
  act(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: 'all', activeProject: null })
  })
})

describe('the Cases list: what it asks the server for', () => {
  it('"/" goes to the search box and selects its text; inside a field it is only a character', async () => {
    await arrive('?q=refund')
    // Handled: the browser must not also type it into the box.
    expect(fireEvent.keyDown(document.body, { key: '/' })).toBe(false)
    expect(searchBox()).toHaveFocus()
    expect([searchBox().selectionStart, searchBox().selectionEnd]).toEqual([0, 6])

    searchBox().setSelectionRange(6, 6)
    expect(fireEvent.keyDown(searchBox(), { key: '/' })).toBe(true)
    expect([searchBox().selectionStart, searchBox().selectionEnd]).toEqual([6, 6])

    fireEvent.click(button('New test case from catalog toolbar'))
    const preconditions = within(screen.getByRole('region', { name: 'New Test Case' })).getByLabelText('Preconditions')
    preconditions.focus()
    expect(fireEvent.keyDown(preconditions, { key: '/' })).toBe(true)
    expect(preconditions).toHaveFocus()
    expect(fireEvent.keyDown(document.body, { key: '?' })).toBe(true)
    expect(preconditions).toHaveFocus()
  })

  it('without Automation tests it asks for authored cases only, from page one, and remembers the choice', async () => {
    service.listCases.mockImplementation((_project, params) =>
      Promise.resolve(pageOf([REFUND], { page: Number(params?.page), pages: 3, total: 60 })))
    const { unmount } = await arrive()
    expect(lastRead()).toEqual(['project-1', ALL])
    fireEvent.click(button('Next page'))
    await screen.findByText('Page 2 of 3')
    expect(lastRead()).toEqual(['project-1', { ...ALL, page: 2 }])

    fireEvent.click(screen.getByRole('checkbox', { name: 'Automation tests' }))
    await screen.findByText('Page 1 of 3')
    expect(lastRead()).toEqual(['project-1', { page: 1, size: 25 }])

    unmount()
    service.listCases.mockClear()
    await arrive()
    expect(screen.getByRole('checkbox', { name: 'Automation tests' })).not.toBeChecked()
    expect(service.listCases.mock.calls).toEqual([['project-1', { page: 1, size: 25 }]])
  })

  it('Type takes several values and Suite one, in the request and in the link', async () => {
    health({ suite_names: ['Checkout', 'Payments'] })
    await arrive()
    pick('Type', 'Smoke')
    pick('Type', 'API')
    pick('Suite', 'Payments')
    await waitFor(() => expect(lastRead()).toEqual(['project-1', { ...ALL, test_type: ['smoke', 'api'], suite_name: 'Payments' }]))
    expect(Object.fromEntries(new URLSearchParams(search()))).toEqual({ type: 'smoke,api', cases_suite: 'Payments' })

    // One suite at a time: the chosen one goes before another is offered.
    pick('Suite', 'Payments')
    await waitFor(() => expect(lastRead()).toEqual(['project-1', { ...ALL, test_type: ['smoke', 'api'] }]))
    pick('Type', 'Smoke')
    await waitFor(() => expect(lastRead()).toEqual(['project-1', { ...ALL, test_type: 'api' }]))
    expect(Object.fromEntries(new URLSearchParams(search()))).toEqual({ type: 'api' })
  })

  it('an owner in the link: mine in every scope, someone else\'s only within one project (the server refuses it otherwise)', async () => {
    const PRIYA = '6f1c2a54-0000-4000-8000-000000000002'
    const { unmount } = await arrive(`?owner=${PRIYA}`)
    expect(lastRead()).toEqual(['project-1', { ...ALL, owner: PRIYA }])
    unmount()
    act(() => useProjectStore.setState({ activeProjectId: 'all', activeProject: null }))
    const all = await arrive(`?owner=${PRIYA}`)
    expect(lastRead()).toEqual([null, ALL])
    all.unmount()
    await arrive('?owner=me')
    expect(lastRead()).toEqual([null, { ...ALL, owner: 'me' }])
  })

  it('nothing matches: Reset filters empties the search and shows the whole list again', async () => {
    service.listCases.mockImplementation((_project, params) =>
      Promise.resolve(params?.search ? pageOf([]) : pageOf([REFUND, SSO, CART])))
    await arrive('?q=zzz&priority=low&type=smoke')
    expect(screen.getByText(EMPTY)).toBeInTheDocument()

    fireEvent.click(button('Reset filters'))
    await waitFor(() => expect(row('c-1')).not.toBeNull())
    expect(lastRead()).toEqual(['project-1', ALL])
    expect(searchBox()).toHaveValue('')
    expect(search()).toBe('')
  })

  it('nothing matches: a tester is offered both ways to add a case, a viewer only the reset', async () => {
    service.listCases.mockResolvedValue(pageOf([]))
    const { unmount } = await arrive()
    const offer = () => screen.getByText(EMPTY).parentElement as HTMLElement
    fireEvent.click(within(offer()).getByRole('button', { name: 'AI Generate' }))
    expect(screen.getByRole('region', { name: 'AI Generate Test Cases' })).toBeInTheDocument()
    fireEvent.click(within(offer()).getByRole('button', { name: 'New test case' }))
    expect(screen.getByRole('region', { name: 'New Test Case' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'AI Generate Test Cases' })).toBeNull()
    unmount()

    act(() => useAuthStore.setState({ user: { id: 'u-2', role: 'VIEWER' } as never }))
    await arrive()
    expect(within(offer()).getAllByRole('button').map((b) => b.textContent)).toEqual(['Reset filters'])
  })

  it.each([['QA_LEAD', true], ['QA_ENGINEER', false]])('a %s of the project is offered the version history export: %s', async (here, offered) => {
    roleHere.mockResolvedValue({ project_id: 'project-1', project_role: here })
    vi.spyOn(api, 'get').mockResolvedValue({ data: { items: [] } }) // the menu lists its background exports
    await arrive()
    await waitFor(() => expect(roleHere).toHaveBeenCalledExactlyOnceWith('project-1'))
    fireEvent.click(button('Export'))
    expect(document.querySelector('[data-export-format="excel"]')).not.toBeNull()
    if (offered) expect(await screen.findByText('History, CSV')).toBeInTheDocument()
    else expect(screen.queryByText('History, CSV')).toBeNull()
  })

  it.each([
    ['QA_ENGINEER', 1],
    ['TESTER', 0], // the files are shown, their job is not asked for
  ])('a case written by AI, opened by a %s of the project, reads its generation job %i times', async (here, jobs) => {
    roleHere.mockResolvedValue({ project_id: 'project-1', project_role: here })
    const drafted = base({ id: 'c-5', title: 'Checkout totals', ai_generated: true })
    service.listCases.mockResolvedValue(pageOf([drafted]))
    service.getCase.mockResolvedValue(drafted)
    const asked = vi.spyOn(api, 'get').mockResolvedValue({ data: [] })
    await arrive()
    openCase(drafted)
    await waitFor(() => expect(roleHere).toHaveBeenCalledWith('project-1'))
    fireEvent.click(await screen.findByRole('button', { name: 'Show generated tests' }))
    await screen.findByText('No test files available for review.')
    const urls = asked.mock.calls.map(([url]) => url)
    expect(urls.filter((url) => url.endsWith('/c-5/generated-tests'))).toHaveLength(1)
    expect(urls.filter((url) => url.endsWith('/c-5/generated-tests/job'))).toHaveLength(jobs)
  })

  it('a failed export says so and saves no file', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('500'))
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    await arrive()
    fireEvent.click(button('Export'))
    fireEvent.click(document.querySelector('[data-export-format="excel"]') as HTMLElement)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(EXPORT_FAILED))
    expect(click).not.toHaveBeenCalled()
  })

  it('says to choose a project when there is none, and asks for nothing', () => {
    act(() => useProjectStore.setState({ activeProjectId: null, activeProject: null }))
    render(<MemoryRouter><TestManagementPage /></MemoryRouter>)
    expect(screen.getByText('No project selected')).toBeInTheDocument()
    expect(screen.getByText('Select a project from the top bar to manage test cases')).toBeInTheDocument()
    expect(service.listCases).not.toHaveBeenCalled()
  })
})

describe('the Cases list: retiring a case from its row', () => {
  const reasonForm = (verb: string) => screen.getByRole('region', { name: `${verb} test case` })
  const reason = (form: HTMLElement) => within(form).getByRole('textbox')

  it.each([
    { verb: 'Deprecate', lifecycleV2: true, refused: 'Failed to deprecate test case', done: 'Test case deprecated' },
    { verb: 'Delete', lifecycleV2: false, refused: 'Failed to delete test case', done: 'Test case deleted' },
  ])('a refused $verb says so and keeps the typed reason for another try', async ({ verb, lifecycleV2, refused, done }) => {
    flags.lifecycleV2 = lifecycleV2
    const send = lifecycleV2 ? service.transitionCase : service.deleteCase
    send.mockRejectedValueOnce(new Error('409')).mockResolvedValueOnce(REFUND as never)
    await arrive()
    fireEvent.click(button(`${verb} Verify refund email`))
    fireEvent.change(reason(reasonForm(verb)), { target: { value: ' Replaced by the new flow ' } })
    fireEvent.click(within(reasonForm(verb)).getByRole('button', { name: verb }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(refused))
    expect(toast.success).not.toHaveBeenCalled()
    expect(reason(reasonForm(verb))).toHaveValue(' Replaced by the new flow ')
    expect(service.listCases).toHaveBeenCalledTimes(1)

    fireEvent.click(within(reasonForm(verb)).getByRole('button', { name: verb }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(done))
    expect(screen.queryByRole('region', { name: `${verb} test case` })).toBeNull()
    const sent = lifecycleV2
      ? ['c-1', { action: 'deprecate', reason: 'Replaced by the new flow', expected_version: 3 }]
      : ['c-1', 'Replaced by the new flow']
    expect(send.mock.calls).toEqual([sent, sent])
    await waitFor(() => expect(service.listCases).toHaveBeenCalledTimes(2))
  })

  it('the same trash button again keeps the typed reason and asks nothing', async () => {
    await arrive()
    fireEvent.click(button('Deprecate Verify refund email'))
    // The button is not the row: the case itself stays shut.
    expect(pane('Verify refund email')).toBeNull()
    fireEvent.change(reason(reasonForm('Deprecate')), { target: { value: 'Replaced' } })
    fireEvent.click(button('Deprecate Verify refund email'))
    expect(reason(reasonForm('Deprecate'))).toHaveValue('Replaced')
    expect(screen.queryByText(/Discard your changes/)).toBeNull()
  })
})

describe('the Cases list: the bulk bar', () => {
  const bar = () => screen.queryByRole('toolbar', { name: 'Bulk edit' })
  const applyPriority = (priority: string) => {
    fireEvent.change(within(bar() as HTMLElement).getByRole('combobox', { name: 'Action' }), { target: { value: 'set_priority' } })
    fireEvent.change(within(bar() as HTMLElement).getByRole('combobox', { name: 'Priority' }), { target: { value: priority } })
    fireEvent.click(within(bar() as HTMLElement).getByRole('button', { name: 'Apply' }))
  }

  it('selects the page from the bar, and a case ticked off again is left out of the change', async () => {
    bulkUpdate.mockResolvedValue({ action: 'set_priority', requested: 2, changed: 2, unchanged: 0, skipped: 0, not_found: 0, results: [] })
    await arrive()
    // Another shortcut of the browser is not this one.
    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true })
    expect(bar()).toBeNull()
    fireEvent.keyDown(document.body, { key: 'e', ctrlKey: true })
    fireEvent.click(within(bar() as HTMLElement).getByRole('button', { name: 'Select all 3 on this page' }))
    tick(SSO)
    applyPriority('low')
    await waitFor(() => expect(bulkUpdate).toHaveBeenCalledTimes(1))
    expect(bulkUpdate).toHaveBeenCalledWith({
      project_id: 'project-1', case_ids: ['c-1', 'c-3'], expected_versions: { 'c-1': 3, 'c-3': 1 },
      action: 'set_priority', priority: 'low',
    })
  })

  it('ticks that a filter cleared do not come back with Ctrl+E', async () => {
    await arrive()
    tick(REFUND)
    pick('Type', 'Functional')
    await waitFor(() => expect(bar()).toBeNull())
    fireEvent.keyDown(document.body, { key: 'e', ctrlKey: true })
    expect(bar()).not.toBeNull()
    // The case is still listed under the filter, and is not ticked.
    expect(screen.getByRole('checkbox', { name: 'Select Verify refund email' })).not.toBeChecked()
  })

  it.each([
    { outcome: 'changed', shown: '4' },
    { outcome: 'skipped', shown: '3' },
  ] as const)('the open case, $outcome: the pane shows version $shown', async ({ outcome, shown }) => {
    bulkUpdate.mockResolvedValue({
      action: 'set_priority', requested: 1, changed: outcome === 'changed' ? 1 : 0, unchanged: 0, skipped: outcome === 'changed' ? 0 : 1, not_found: 0,
      results: [{ id: 'c-1', outcome, version: Number(shown), status: 'draft' }],
    })
    await arrive()
    openCase(REFUND)
    tick(REFUND)
    // The page after the change; a skipped case stays as the reader opened it.
    service.listCases.mockResolvedValue(pageOf([{ ...REFUND, version: 4, priority: 'low' }, SSO, CART]))
    applyPriority('low')
    await waitFor(() => expect(service.listCases).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(within(row('c-1') as HTMLElement).getByText('P3')).toBeInTheDocument())
    expect(within(pane('Verify refund email') as HTMLElement).getByText('Version').parentElement).toHaveTextContent(`Version${shown}`)
  })
})

describe('the Cases list: the last run', () => {
  it.each([
    ['failed', '2026-10-10T11:59:30Z', 'FAIL · just now'],
    ['passed', '2026-10-10T11:01:00Z', 'PASS · 59m'],
    ['PASSED', '2026-10-10T11:00:00Z', 'PASS · 1h'],
    ['broken', '2026-10-09T12:00:01Z', 'FAIL · 23h'],
    ['error', '2026-10-09T12:00:00Z', 'FAIL · 1d'],
    ['BLOCKED', '2026-10-10T09:00:00Z', 'BLOCKED · 3h'],
    ['skipped', '2026-10-07T12:00:00Z', '3d ago'],
    [undefined, '2026-10-10T09:00:00Z', '3h ago'],
    ['passed', '2026-10-10T12:00:01Z', '—'],
    ['passed', undefined, '—'],
  ])('%s at %s reads "%s"', async (last_execution_status, last_executed_at, text) => {
    service.listCases.mockResolvedValue(pageOf([{ ...REFUND, last_execution_status, last_executed_at }]))
    await arrive()
    // Test case, Status, Owner, Last run.
    expect(within(row('c-1') as HTMLElement).getAllByRole('cell')[3]).toHaveTextContent(text)
    expect(within(row('c-1') as HTMLElement).getAllByRole('cell')[3].textContent).toBe(text)
  })

  it('a skipped run under a minute old reads "just now"', async () => {
    service.listCases.mockResolvedValue(pageOf([{ ...REFUND, last_execution_status: 'skipped', last_executed_at: '2026-10-10T11:59:30Z' }]))
    await arrive()
    expect(within(row('c-1') as HTMLElement).getAllByRole('cell')[3].textContent).toBe('just now')
  })
})

describe('the Cases list: what opens and closes', () => {
  it('issue 1000: a case\'s title is a real button that opens the case (once)', async () => {
    await arrive()
    const title = within(row(REFUND.id) as HTMLElement).getByRole('button', { name: 'Verify refund email' })
    expect(title.className).toContain('hover:underline')
    fireEvent.click(title)
    // Opened, and not closed again by the row's own click.
    expect(pane('Verify refund email')).not.toBeNull()
    expect(search()).toContain('case=c-1')
  })

  it('Escape closes the open case, but not one that belongs to a dialog or to another control', async () => {
    await arrive()
    openCase(REFUND)
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    dialog.setAttribute('aria-modal', 'true')
    document.body.appendChild(dialog)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(pane('Verify refund email')).not.toBeNull()
    dialog.remove()

    const used = (event: Event) => event.preventDefault()
    document.body.addEventListener('keydown', used)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    document.body.removeEventListener('keydown', used)
    expect(pane('Verify refund email')).not.toBeNull()

    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(pane('Verify refund email')).toBeNull()
    expect(search()).toBe('')
  })

  it('a linked case that turns out to be gone does not take the link of the case opened meanwhile', async () => {
    let gone: (reason: unknown) => void = () => undefined
    service.getCase.mockReturnValueOnce(new Promise((_, reject) => { gone = reject }))
    await arrive('?case=c-77')
    await waitFor(() => expect(service.getCase.mock.calls).toEqual([['c-77']]))
    openCase(REFUND)
    expect(new URLSearchParams(search()).get('case')).toBe('c-1')
    await act(async () => gone(new Error('404')))
    expect(new URLSearchParams(search()).get('case')).toBe('c-1')
    expect(pane('Verify refund email')).not.toBeNull()
  })

  it('Import closes on Cancel, with nothing sent', async () => {
    await arrive()
    fireEvent.click(button('Import'))
    const form = screen.getByRole('region', { name: 'Import test cases' })
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name: 'Import test cases' })).toBeNull()
    expect(service.listCases).toHaveBeenCalledTimes(1)
  })

  it('a new automation target is saved on this project and the library health is read again', async () => {
    vi.mocked(projectsService.update).mockResolvedValue({} as never)
    await arrive()
    fireEvent.click(screen.getByRole('button', { name: /^Insights/ }))
    const insights = screen.getByRole('complementary', { name: 'Insights' })
    fireEvent.click(within(insights).getByRole('button', { name: 'Change target' }))
    fireEvent.change(within(insights).getByLabelText('Automation target (%)'), { target: { value: '75' } })
    fireEvent.click(within(insights).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(mutateHealth).toHaveBeenCalledTimes(1))
    expect(projectsService.update).toHaveBeenCalledWith('project-1', { automation_target_pct: 75 }, { suppressToast: true })
  })
})

describe('the Cases list: another project is chosen in the top bar', () => {
  beforeEach(() => {
    service.listCases.mockImplementation((project, params) => Promise.resolve(
      project === 'project-2' ? pageOf([OTHER]) : pageOf([REFUND, SSO, CART], { page: Number(params?.page), pages: 3, total: 60 }),
    ))
  })

  it('shows the other project, without the bulk bar and the selection of the first', async () => {
    await arrive()
    fireEvent.keyDown(document.body, { key: 'e', ctrlKey: true })
    tick(REFUND)
    expect(screen.getByRole('toolbar', { name: 'Bulk edit' })).toBeInTheDocument()
    switchTo('project-2')
    await waitFor(() => expect(row('c-9')).not.toBeNull())
    expect(row('c-1')).toBeNull()
    expect(lastRead()?.[0]).toBe('project-2')
    expect(screen.queryByRole('toolbar', { name: 'Bulk edit' })).toBeNull()
  })

  it('closes the case of the project that was left', async () => {
    service.getCase.mockResolvedValue(REFUND)
    await arrive()
    openCase(REFUND)
    switchTo('project-2')
    await waitFor(() => expect(row('c-9')).not.toBeNull())
    expect(pane('Verify refund email')).toBeNull()
    expect(search()).toBe('')
  })

  it('keeps the open case when its own project is chosen, or All Projects', async () => {
    service.listCases.mockResolvedValue(pageOf([REFUND, OTHER]))
    act(() => useProjectStore.getState().setAllProjects())
    await arrive()
    openCase(OTHER)
    switchTo('project-2')
    await waitFor(() => expect(lastRead()?.[0]).toBe('project-2'))
    expect(pane('Ship an order')).not.toBeNull()
    act(() => useProjectStore.getState().setAllProjects())
    await waitFor(() => expect(lastRead()?.[0]).toBeNull())
    expect(pane('Ship an order')).not.toBeNull()
    expect(search()).toBe('?case=c-9')
  })

  it('keeps a linked case that is still being read', async () => {
    let answer: (tc: ManagedTestCase) => void = () => undefined
    service.getCase.mockReturnValue(new Promise((resolve) => { answer = resolve }))
    act(() => useProjectStore.getState().setAllProjects())
    await arrive('?case=c-8')
    // The top bar chooses the project of a reader who has only one.
    switchTo('project-2')
    await act(async () => answer({ ...OTHER, id: 'c-8', title: 'Return an order' }))
    await waitFor(() => expect(pane('Return an order')).not.toBeNull())
  })

  it('a case left open under another tab is closed as well', async () => {
    service.getCase.mockResolvedValue(REFUND)
    await arrive()
    openCase(REFUND)
    fireEvent.click(screen.getByRole('tab', { name: 'Approvals' }))
    expect(new URLSearchParams(search()).get('case')).toBe('c-1')
    switchTo('project-2')
    fireEvent.click(screen.getByRole('tab', { name: 'Cases' }))
    await waitFor(() => expect(row('c-9')).not.toBeNull())
    expect(pane('Verify refund email')).toBeNull()
    expect(search()).toBe('')
  })

  it('a search result of another project opens, though a case was open here', async () => {
    // One click in the top bar's search: the project first, then the page.
    function SearchResult() {
      const navigate = useNavigate()
      return <button onClick={() => { useProjectStore.getState().setActiveProject({ id: 'project-2', name: 'Two' } as never); navigate('/runs/r-7') }}>Run 7 of Two</button>
    }
    await arrive('', <SearchResult />)
    openCase(REFUND)
    fireEvent.click(button('Run 7 of Two'))
    expect(await screen.findByRole('heading', { name: 'Run 7' })).toBeInTheDocument()
  })

  it('asks for the first page of the new project', async () => {
    await arrive()
    fireEvent.click(button('Next page'))
    await screen.findByText('Page 2 of 3')
    switchTo('project-2')
    await waitFor(() => expect(lastRead()).toEqual(['project-2', ALL]), { timeout: 1000 })
  })

  it('asks for the first page of its unconfirmed retirements too', async () => {
    vi.spyOn(onboardingService, 'trackEvent').mockResolvedValue(undefined as never)
    const orphans = vi.mocked(suitesService.listOrphanedCanonicals)
    orphans.mockImplementation((project) => Promise.resolve({ items: [], total: project === 'project-1' ? 60 : 3 } as never))
    await arrive()
    fireEvent.click(await screen.findByRole('button', { name: /^Unconfirmed automation retirements/ }))
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Unconfirmed retirements pages' })).getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(orphans).toHaveBeenLastCalledWith('project-1', { page: 2, size: 25 }))
    switchTo('project-2')
    await waitFor(() => expect(orphans).toHaveBeenLastCalledWith('project-2', { page: 1, size: 25 }))
  })
})

describe('another project is chosen while Approvals, the Audit log or Strategy is open', () => {
  it('the strategy form, whose text describes the first project, is closed', async () => {
    mount('?tab=strategy')
    fireEvent.click((await screen.findAllByRole('button', { name: 'Generate Strategy' }))[0])
    fireEvent.change(screen.getByRole('textbox', { name: /Project Context/ }), { target: { value: 'Payments team' } })
    switchTo('project-2')
    await waitFor(() => expect(service.listStrategies).toHaveBeenLastCalledWith('project-2'))
    expect(await screen.findByText('No test strategy')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /Project Context/ })).toBeNull()
  })

  it('a review claimed in the first project is not listed in the second', async () => {
    const waiting = { ...REFUND, status: 'review_requested' as const, allowed_actions: ['claim_review' as const] }
    service.listCases.mockImplementation((project, params) => Promise.resolve(
      pageOf(project === 'project-1' && params?.status === 'review_requested' ? [waiting] : []),
    ))
    service.transitionCase.mockResolvedValue({ ...waiting, status: 'under_review', version: 4, allowed_actions: ['approve'] })
    mount('?tab=approvals')
    fireEvent.click(await screen.findByRole('button', { name: 'Claim review' }))
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument()
    switchTo('project-2')
    expect(await screen.findByText('No pending reviews')).toBeInTheDocument()
  })

  it('the audit log starts at the new project\'s first page', async () => {
    const entry = { id: 'e-1', entity_type: 'test_case', entity_id: 'c-1', action: 'updated', created_at: '2026-10-01T00:00:00Z' }
    service.getAuditLog.mockImplementation((_project, params) => Promise.resolve(
      { items: [entry], total: 60, page: Number(params?.page), size: 25, pages: 3 } as never,
    ))
    mount('?tab=audit')
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }))
    await screen.findByText('Page 2 of 3')
    switchTo('project-2')
    await waitFor(() => expect(service.getAuditLog.mock.lastCall).toEqual(['project-2', { page: 1, size: 25, entity_type: undefined }]))
  })
})
