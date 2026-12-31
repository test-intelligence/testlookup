/**
 * /test-management Suites: what a suite's card does. Its owner and its review
 * are saved from it, and it opens on the suite's cases, page by page, with the
 * recent changes and the deleted tests under them.
 *
 * The real hooks run on a fresh SWR cache over stubbed services.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { suitesService } from '@/services/suitesService'
import { testManagementService, usersService, type SuiteReviewItem } from '@/services/testManagementService'
import { userManagementService } from '@/services/userManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import TestManagementPage from './TestManagementPage'

vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: () => false }))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    usersService: { listUsers: vi.fn() },
    testManagementService: {
      ...real.testManagementService,
      listSuites: vi.fn(), setSuiteOwner: vi.fn(), listReviewsForRun: vi.fn(), upsertSuiteReview: vi.fn(),
      getSuiteCases: vi.fn(), getSuiteDeleted: vi.fn(), getSuiteChanges: vi.fn(),
    },
  }
})
vi.mock('@/services/suitesService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/suitesService')>()
  return { suitesService: { ...real.suitesService, list: vi.fn() } }
})
vi.mock('@/services/userManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/userManagementService')>()
  return { ...real, userManagementService: { ...real.userManagementService, listProjectMembers: vi.fn() } }
})

const service = vi.mocked(testManagementService)

const suite = (name: string, overrides: Record<string, unknown> = {}) => ({
  suite_name: name, test_count: 2, passed_count: 1, failed_count: 1, pass_rate: 50,
  last_run_at: '2026-10-01T18:00:00Z', last_run_id: 'run-1',
  owner_user_id: 'u-old', owner_email: 'old@example.com', owner_full_name: 'Old Owner', owner_is_fallback: false,
  ...overrides,
})
const row = (id: string, overrides: Record<string, unknown> = {}) => ({
  id, test_name: `test_${id}`, suite_name: 'Checkout', status: 'passed', duration_ms: 1234, class_name: null,
  package_name: null, created_at: null, test_run_id: 'run-1', source: 'automation', ...overrides,
})
const casesPage = (items: unknown[], overrides: Record<string, unknown> = {}) =>
  ({ items, total: items.length, page: 1, size: 25, pages: 1, ...overrides }) as never
const review = (name: string, overrides: Partial<SuiteReviewItem> = {}): SuiteReviewItem => ({
  id: `r-${name}`, project_id: 'project-1', suite_name: name, test_run_id: 'run-1', state: 'confirmed', note: null,
  reviewer_user_id: 'u-1', reviewer_email: 'rae@example.com', reviewed_at: '2026-10-03T18:00:00Z',
  created_at: '2026-10-03T18:00:00Z', updated_at: '2026-10-03T18:00:00Z', ...overrides,
})
const member = (id: string, role: string, fullName: string | null) => ({
  id: `m-${id}`, user_id: id, project_id: 'project-1', role, created_at: '2026-01-01T00:00:00Z',
  username: id, email: `${id}@example.com`, full_name: fullName,
})

/** What axios throws for a refusal: the server's sentence is in the answer, not in `message`. */
const refusal = (detail: string) => Object.assign(new Error('Request failed with status code 400'), { response: { status: 400, data: { detail } } })

const signIn = (role: string) => act(() => useAuthStore.setState({ user: { id: 'u-me', role } as never }))
const selectProject = (id: string) => act(() => useProjectStore.setState({
  activeProjectId: id, activeProject: id === 'all' ? null : ({ id, name: id } as never),
}))

async function renderSuites(first = 'Checkout') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={['/test-management?tab=suites']}>
        <Routes>
          <Route path="/test-management" element={<TestManagementPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
  await waitFor(() => expect(card(first)).not.toBeNull())
}
const card = (name: string) => document.getElementById(`suite-card-${name}`) as HTMLElement
/** Opens or closes a suite's card. */
const toggle = (name = 'Checkout') => fireEvent.click(within(card(name)).getByRole('heading', { name }))
const cells = (text: string) =>
  within(screen.getByText(text).closest('tr') as HTMLElement).getAllByRole('cell').map((cell) => cell.textContent)

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  signIn('QA_LEAD')
  selectProject('project-1')
  service.listSuites.mockResolvedValue([suite('Checkout'), suite('Cart')] as never)
  service.listReviewsForRun.mockResolvedValue([])
  service.getSuiteCases.mockResolvedValue(casesPage([row('a')]))
  service.getSuiteDeleted.mockResolvedValue([])
  service.getSuiteChanges.mockResolvedValue([])
  vi.mocked(suitesService.list).mockResolvedValue({ items: [], total: 0 })
  vi.mocked(usersService.listUsers).mockResolvedValue([])
  vi.mocked(userManagementService.listProjectMembers).mockResolvedValue([
    member('zoe', 'QA_LEAD', 'Zoe Lead'), member('tim', 'TESTER', 'Tim Tester'), member('amir', 'QA_LEAD', null),
  ] as never)
})
afterEach(() => {
  act(() => useAuthStore.setState({ user: null }))
  selectProject('all')
})

describe('a suite\'s owner', () => {
  const picker = (name = 'Checkout') => within(card(name)).queryByRole('combobox')
  const change = (name = 'Checkout') => fireEvent.click(within(card(name)).getByRole('button', { name: 'change' }))

  it('is chosen among this project\'s QA leads, saved for that suite, and shown on its card only', async () => {
    service.setSuiteOwner.mockResolvedValue({
      project_id: 'project-1', suite_name: 'Checkout', owner_user_id: 'zoe', owner_email: 'zoe@example.com',
      owner_full_name: 'Zoe Lead', is_fallback: false,
    })
    await renderSuites()
    change()
    // Sorted by the name shown; a member without a full name shows the username; the tester is not offered.
    await waitFor(() => expect(within(picker() as HTMLElement).getAllByRole('option').map((o) => o.textContent)).toEqual([
      '— Unassigned (use default) —', 'amir (amir@example.com)', 'Zoe Lead (zoe@example.com)',
    ]))
    expect(userManagementService.listProjectMembers).toHaveBeenCalledWith('project-1')
    fireEvent.change(picker() as HTMLElement, { target: { value: 'zoe' } })

    await waitFor(() => expect(within(card('Checkout')).getByText('Zoe Lead')).toBeInTheDocument())
    expect(service.setSuiteOwner.mock.calls).toEqual([['Checkout', 'project-1', 'zoe']])
    expect(within(card('Cart')).getByText('Old Owner')).toBeInTheDocument()
    expect(picker()).toBeNull()
    expect(toast.success).toHaveBeenCalledWith('Suite owner assigned')
    // Picking an owner never opens the card.
    expect(service.getSuiteCases).not.toHaveBeenCalled()
  })

  it('"Unassigned" clears it, and the card shows the project\'s default owner as such', async () => {
    service.setSuiteOwner.mockResolvedValue({
      project_id: 'project-1', suite_name: 'Checkout', owner_user_id: 'amir', owner_email: 'amir@example.com',
      owner_full_name: null, is_fallback: true,
    })
    service.listSuites.mockResolvedValue([suite('Checkout', { owner_user_id: 'zoe' })] as never)
    await renderSuites()
    change()
    await waitFor(() => expect(picker()).toHaveValue('zoe'))
    fireEvent.change(picker() as HTMLElement, { target: { value: '' } })
    await waitFor(() => expect(within(card('Checkout')).getByText('amir@example.com (default)')).toBeInTheDocument())
    expect(service.setSuiteOwner.mock.calls).toEqual([['Checkout', 'project-1', null]])
    expect(toast.success).toHaveBeenCalledWith('Suite owner cleared')
  })

  it('a refusal says why and keeps the owner', async () => {
    service.setSuiteOwner.mockRejectedValue(refusal('User is not a QA lead on this project'))
    await renderSuites()
    change()
    await waitFor(() => expect(picker()).not.toBeNull())
    fireEvent.change(picker() as HTMLElement, { target: { value: 'amir' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('User is not a QA lead on this project'))
    expect(toast.success).not.toHaveBeenCalled()
    // Leaving the picker puts the stored owner back.
    fireEvent.blur(picker() as HTMLElement)
    expect(within(card('Checkout')).getByText('Old Owner')).toBeInTheDocument()
    expect(service.setSuiteOwner).toHaveBeenCalledTimes(1)
  })

  it('leaving the picker without a choice sends nothing', async () => {
    await renderSuites()
    change()
    await waitFor(() => expect(picker()).not.toBeNull())
    fireEvent.blur(picker() as HTMLElement)
    expect(picker()).toBeNull()
    expect(within(card('Checkout')).getByRole('button', { name: 'change' })).toBeInTheDocument()
    expect(service.setSuiteOwner).not.toHaveBeenCalled()
  })

  it('in All Projects nobody is told that the project has no QA lead', async () => {
    selectProject('all')
    await renderSuites()
    const offered = within(card('Checkout')).queryByRole('button', { name: 'change' })
    if (offered) fireEvent.click(offered)
    expect(userManagementService.listProjectMembers).not.toHaveBeenCalled()
    expect(within(card('Checkout')).queryByText('No QA Leads on this project')).toBeNull()
  })

  it('a project without a QA lead says so instead of an empty list', async () => {
    vi.mocked(userManagementService.listProjectMembers).mockResolvedValue([member('tim', 'TESTER', 'Tim Tester')] as never)
    await renderSuites()
    await waitFor(() => expect(userManagementService.listProjectMembers).toHaveBeenCalledWith('project-1'))
    change()
    expect(within(card('Checkout')).getByText('No QA Leads on this project')).toHaveAttribute('title', 'Add a project member with the QA Lead role before assigning.')
    expect(picker()).toBeNull()
  })

  it('a QA engineer reads the owner and cannot change it, nor add a suite', async () => {
    signIn('QA_ENGINEER')
    await renderSuites()
    expect(within(card('Checkout')).getByText('Old Owner')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'change' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Add test suite' })).toBeNull()
  })
})

describe('a suite\'s review', () => {
  // The buttons and the badge share their words: the badge is the one beside the name.
  const badge = (name: string) => within(card(name)).getByRole('heading', { name }).nextElementSibling
  const mark = (name: string, label: string) => within(card(name)).getByRole('button', { name: label })

  it('is read once per run and shown on the suite it is about', async () => {
    service.listSuites.mockResolvedValue([suite('Checkout'), suite('Cart'), suite('Search', { last_run_id: 'run-2' })] as never)
    service.listReviewsForRun.mockImplementation(async (run) => {
      if (run === 'run-2') throw new Error('500')
      return [review('Cart', { state: 'acknowledged' })]
    })
    await renderSuites()
    // One run's failed read does not cost the other runs their reviews.
    await waitFor(() => expect(badge('Cart')).toHaveTextContent('Acknowledged'))
    expect(service.listReviewsForRun.mock.calls).toEqual([['run-1'], ['run-2']])
    expect(card('Cart')).toHaveTextContent('by rae@example.com · Oct 3, 2026')
    expect(badge('Checkout')).toHaveTextContent('Pending review')
    expect(card('Checkout')).not.toHaveTextContent('rae@example.com')
  })

  it.each([
    ['Confirmed', 'confirmed'], ['Acknowledged', 'acknowledged'], ['Review later', 'review_later'],
  ] as const)('"%s" is saved for the suite\'s latest run and replaces its earlier review', async (label, state) => {
    const earlier = state === 'confirmed' ? 'review_later' : 'confirmed'
    service.listReviewsForRun.mockResolvedValue([review('Checkout', { state: earlier }), review('Cart', { state: earlier })])
    service.upsertSuiteReview.mockResolvedValue(review('Checkout', { state, reviewer_email: 'me@example.com' }))
    await renderSuites()
    await waitFor(() => expect(badge('Checkout')).not.toHaveTextContent('Pending review'))
    fireEvent.click(mark('Checkout', label))
    await waitFor(() => expect(badge('Checkout')).toHaveTextContent(label))
    expect(service.upsertSuiteReview.mock.calls).toEqual([['run-1', 'Checkout', state]])
    expect(card('Checkout')).toHaveTextContent('by me@example.com')
    // Cart ran in the same run and keeps its own review.
    expect(card('Cart')).toHaveTextContent('by rae@example.com')
    expect(badge('Cart')).not.toHaveTextContent(label)
    expect(toast.success).toHaveBeenCalledWith(`Marked ${label.toLowerCase()}`)
    expect(service.getSuiteCases).not.toHaveBeenCalled()
  })

  it('a refusal says why, keeps the state, and only that suite\'s buttons waited', async () => {
    let refuse: (reason: unknown) => void = () => undefined
    service.upsertSuiteReview.mockReturnValueOnce(new Promise((_, reject) => { refuse = reject }))
    await renderSuites()
    fireEvent.click(mark('Checkout', 'Confirmed'))
    expect(mark('Checkout', 'Review later')).toBeDisabled()
    expect(mark('Cart', 'Confirmed')).toBeEnabled()
    await act(async () => { refuse(refusal('The run is closed')) })
    expect(toast.error).toHaveBeenCalledWith('The run is closed')
    expect(toast.success).not.toHaveBeenCalled()
    expect(badge('Checkout')).toHaveTextContent('Pending review')
    expect(mark('Checkout', 'Confirmed')).toBeEnabled()
  })
})

describe('an open suite: its cases', () => {
  it('lists each case\'s class, result, seconds, runs and last run; a run\'s case links to its page', async () => {
    service.getSuiteCases.mockResolvedValue(casesPage([
      row('a', { test_name: 'pays_by_card', class_name: 'PayTest', package_name: 'shop.pay', status: 'failed', execution_count: 7, last_execution_at: '2026-10-02T18:00:00Z' }),
      row('b', { test_name: 'Refund by hand', test_run_id: null, source: 'manual', duration_ms: null, created_at: '2026-09-20T18:00:00Z', status: 'pending' }),
    ]))
    await renderSuites()
    toggle()
    await screen.findByText('pays_by_card')
    expect(service.getSuiteCases.mock.calls).toEqual([['Checkout', 'project-1', { page: 1, size: 25 }]])
    expect(cells('pays_by_card')).toEqual(['pays_by_card', 'PayTest · shop.pay', 'failed', '1.23s', '7', 'Oct 2, 2026'])
    expect(cells('Refund by hand')).toEqual(['Refund by hand', '—', 'pending', '—', '—', 'Sep 20, 2026'])
    expect(screen.getByRole('link', { name: 'pays_by_card' })).toHaveAttribute('href', '/runs/run-1/tests/a')
    expect(screen.queryByRole('link', { name: 'Refund by hand' })).toBeNull()
    // One page: no pager.
    expect(within(card('Checkout')).queryByRole('button', { name: 'Next' })).toBeNull()
  })

  it('pages through them, and closing and opening the card asks for nothing again', async () => {
    service.getSuiteCases.mockImplementation(async (_name, _project, params) => params?.page === 2
      ? casesPage([row('z')], { page: 2, pages: 2, total: 26 })
      : casesPage([row('a')], { page: 1, pages: 2, total: 26 }))
    await renderSuites()
    toggle()
    await screen.findByText('test_a')
    const inCard = within(card('Checkout'))
    expect(inCard.getByText('Page 1 of 2 · 26 test cases total')).toBeInTheDocument()
    expect(inCard.getByRole('button', { name: 'Prev' })).toBeDisabled()
    fireEvent.click(inCard.getByRole('button', { name: 'Next' }))
    await screen.findByText('test_z')
    expect(screen.queryByText('test_a')).toBeNull()
    expect(inCard.getByText('Page 2 of 2 · 26 test cases total')).toBeInTheDocument()
    expect(inCard.getByRole('button', { name: 'Next' })).toBeDisabled()

    toggle()
    expect(screen.queryByText('test_z')).toBeNull()
    toggle()
    expect(await screen.findByText('test_z')).toBeInTheDocument()
    fireEvent.click(inCard.getByRole('button', { name: 'Prev' }))
    await screen.findByText('test_a')
    expect(service.getSuiteCases.mock.calls.map((call) => call[2])).toEqual([
      { page: 1, size: 25 }, { page: 2, size: 25 }, { page: 1, size: 25 },
    ])
    // The changes and the deleted tests are not paged: read once.
    expect(service.getSuiteChanges).toHaveBeenCalledTimes(1)
    expect(service.getSuiteDeleted).toHaveBeenCalledTimes(1)
  })

  it('shows the five latest changes, and every deleted test with its tag', async () => {
    service.getSuiteChanges.mockResolvedValue(Array.from({ length: 6 }, (_, i) => (
      { event_type: i === 0 ? 'added' : 'modified', test_name: `change_${i + 1}`, details: i === 0 ? 'first seen' : null }
    )) as never)
    service.getSuiteDeleted.mockResolvedValue([
      { id: 'd-1', test_name: 'gone_one', class_name: 'OldTest', review_tag: 'needs_review', deleted_at_run_id: 'run-1' },
      { id: 'd-2', test_name: 'gone_two', class_name: null, review_tag: null, deleted_at_run_id: null },
    ] as never)
    await renderSuites()
    toggle()
    const inCard = within(card('Checkout'))
    await inCard.findByText('Recent Changes')
    expect(inCard.getByText('change_1').parentElement).toHaveTextContent('addedchange_1first seen')
    expect(inCard.getByText('change_5')).toBeInTheDocument()
    expect(inCard.queryByText('change_6')).toBeNull()
    expect(inCard.getByText('Deleted from Suite (2 tests need review)')).toBeInTheDocument()
    expect(inCard.getByText('gone_one').parentElement).toHaveTextContent('✕gone_oneneeds_reviewOldTest')
    expect(inCard.getByText('gone_two')).toBeInTheDocument()
    expect(service.getSuiteChanges).toHaveBeenCalledWith('Checkout', 'project-1')
    expect(service.getSuiteDeleted).toHaveBeenCalledWith('Checkout', 'project-1')
  })

  it('still lists the cases when the changes and the deleted tests cannot be read', async () => {
    service.getSuiteChanges.mockRejectedValue(new Error('500'))
    service.getSuiteDeleted.mockRejectedValue(new Error('500'))
    await renderSuites()
    toggle()
    expect(await screen.findByText('test_a')).toBeInTheDocument()
    expect(toast.error).not.toHaveBeenCalled()
    expect(within(card('Checkout')).queryByText(/Recent Changes|Deleted from Suite/)).toBeNull()
  })

  it('a suite with counts but no rows says the rows are missing; a suite without tests says it has none', async () => {
    service.getSuiteCases.mockResolvedValue(casesPage([]))
    service.listSuites.mockResolvedValue([suite('Checkout', { test_count: 1 }), suite('Cart', { test_count: 0, authored_count: 1 })] as never)
    await renderSuites()
    toggle('Checkout')
    expect(await screen.findByText(/^1 test reported by the run, but per-test rows are missing\./)).toBeInTheDocument()
    toggle('Cart')
    expect(await screen.findByText('No test cases in this suite')).toBeInTheDocument()
    // One card open at a time.
    expect(screen.queryByText(/per-test rows are missing/)).toBeNull()
  })

  it('a failed read says so; opening the card again asks again', async () => {
    service.getSuiteCases.mockRejectedValueOnce(new Error('500'))
    await renderSuites()
    toggle()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load suite cases'))
    toggle()
    toggle()
    expect(await screen.findByText('test_a')).toBeInTheDocument()
    expect(service.getSuiteCases).toHaveBeenCalledTimes(2)
  })

  it('a failed read is not blamed on the run', async () => {
    service.getSuiteCases.mockRejectedValue(new Error('500'))
    await renderSuites()
    toggle()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load suite cases'))
    expect(within(card('Checkout')).queryByText(/per-test rows are missing/)).toBeNull()
    service.getSuiteCases.mockResolvedValue(casesPage([row('a')]))
    fireEvent.click(within(within(card('Checkout')).getByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await within(card('Checkout')).findByText('test_a')).toBeInTheDocument()
  })

  it('after a project switch a suite of the same name does not show the other project\'s cases', async () => {
    service.getSuiteCases.mockImplementation(async (_name, project) => casesPage([row(project === 'project-2' ? 'of_two' : 'of_one')]))
    await renderSuites()
    toggle()
    await screen.findByText('test_of_one')
    selectProject('project-2')
    await waitFor(() => expect(service.listSuites).toHaveBeenLastCalledWith('project-2'))
    await waitFor(() => expect(card('Checkout')).not.toBeNull())
    expect(screen.queryByText('test_of_one')).toBeNull()
  })
})

describe('a suite\'s numbers', () => {
  /** The texts at the start of the card's line of numbers, up to the owner. */
  const numbers = (name: string) => {
    const texts = Array.from(card(name).querySelector('[data-suite-counts]')?.parentElement?.children ?? [], (el) => el.textContent?.trim() ?? '')
    return texts.slice(0, texts.findIndex((text) => text.startsWith('Old Owner')))
  }
  const history = (over: Record<string, number>) =>
    ({ run_count: 3, total_executions: 139, total_passed: 120, total_failed: 12, total_skipped: 4, total_broken: 3, ...over })

  it('once it has run they count every execution, so an old failure is not hidden by a test\'s latest pass', async () => {
    // One test, last passed, in three runs. Of the 139 executions 135 have a result: 120 of them passed.
    service.listSuites.mockResolvedValue([
      suite('Checkout', { test_count: 1, passed_count: 1, failed_count: 0, pass_rate: 100, ...history({}) }),
      suite('Cart', history({ run_count: 1, total_executions: 2, total_passed: 1, total_failed: 0, total_skipped: 0, total_broken: 1 })),
    ] as never)
    await renderSuites()
    expect(numbers('Checkout')).toEqual(['139 executions · 1 test', '120 passed', '12 failed', '88.9% pass rate', '3 runs4 skipped3 broken'])
    // As many tests as executions: the tests are not named twice.
    expect(numbers('Cart')).toEqual(['2 executions', '1 passed', '0 failed', '50.0% pass rate', '1 run1 broken'])
  })

  it('a suite whose every execution was skipped has no pass rate, not 0%', async () => {
    service.listSuites.mockResolvedValue([
      suite('Checkout', { pass_rate: null, ...history({ run_count: 2, total_executions: 6, total_passed: 0, total_failed: 0, total_skipped: 6, total_broken: 0 }) }),
    ] as never)
    await renderSuites()
    expect(numbers('Checkout')).toEqual(['6 executions · 2 tests', '0 passed', '0 failed', '2 runs6 skipped'])
  })

  it('without run history they are the latest result of each test', async () => {
    service.listSuites.mockResolvedValue([suite('Checkout', { ...history({ run_count: 0, total_executions: 0 }) }), suite('Cart', { test_count: 1, failed_count: 0, pass_rate: 100 })] as never)
    await renderSuites()
    expect(numbers('Checkout')).toEqual(['2 tests', '1 passed', '1 failed', '50.0% pass rate'])
    expect(numbers('Cart')).toEqual(['1 test', '1 passed', '0 failed', '100.0% pass rate'])
  })
})

describe('the suites list', () => {
  it('All Projects reads every project\'s suites and says to pick a project to add one', async () => {
    selectProject('all')
    await renderSuites()
    expect(service.listSuites).toHaveBeenCalledWith(null)
    expect(screen.getByText(/2 suites/)).toHaveTextContent('2 suites · pick a project to add a new suite')
    expect(screen.queryByRole('button', { name: 'Add test suite' })).toBeNull()
    toggle()
    await screen.findByText('test_a')
    expect(service.getSuiteCases).toHaveBeenCalledWith('Checkout', null, { page: 1, size: 25 })
  })

  it('a failed read says so', async () => {
    service.listSuites.mockRejectedValue(new Error('500'))
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <MemoryRouter initialEntries={['/test-management?tab=suites']}><TestManagementPage /></MemoryRouter>
      </SWRConfig>,
    )
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load test suites'))
  })

  it('a failed read does not say there are none', async () => {
    service.listSuites.mockRejectedValue(new Error('500'))
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <MemoryRouter initialEntries={['/test-management?tab=suites']}><TestManagementPage /></MemoryRouter>
      </SWRConfig>,
    )
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not load test suites'))
    expect(screen.queryByText('No test suites found')).toBeNull()
    expect(screen.queryByText(/No test suites yet/)).toBeNull()
    service.listSuites.mockResolvedValue([suite('Checkout')] as never)
    fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(card('Checkout')).not.toBeNull())
  })
})

describe('a suite\'s card: its name and chevron are real controls (issue 1000)', () => {
  it('the chevron is a button that shows and hides the cases, once per click', async () => {
    await renderSuites()
    const chevron = () => card('Checkout').querySelector('[data-suite-toggle]') as HTMLElement
    expect(chevron().tagName).toBe('BUTTON')
    expect(chevron()).toHaveAccessibleName('Show the test cases of Checkout')
    expect(chevron()).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(chevron())
    await screen.findByText('test_a')
    expect(chevron()).toHaveAccessibleName('Hide the test cases of Checkout')
    expect(service.getSuiteCases).toHaveBeenCalledTimes(1)
    fireEvent.click(chevron())
    expect(screen.queryByText('test_a')).toBeNull()
  })

  it('a suite with no page of its own names itself in a button that shows its cases; one with a page links to it', async () => {
    vi.mocked(suitesService.list).mockResolvedValue({ items: [{ id: 'suite-9', name: 'Cart' }], total: 1 } as never)
    await renderSuites()
    const name = within(card('Checkout')).getByRole('button', { name: 'Checkout' })
    expect(name.className).toContain('hover:underline')
    fireEvent.click(name)
    await screen.findByText('test_a')
    expect(service.getSuiteCases).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(within(card('Cart')).getByRole('link', { name: 'Cart' })).toHaveAttribute('href', '/suites/suite-9'))
    expect(within(card('Cart')).queryByRole('button', { name: 'Cart' })).toBeNull()
  })
})
