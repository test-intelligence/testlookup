/**
 * /test-management Cases: what the open case's tabs DO (AI Review, Reviews,
 * Comments, Lifecycle, History, a Status move, Promote).
 *
 * The real hooks run on a fresh SWR cache; only the services are stubbed, so
 * "the list is re-read" is a second `listCases` request, not a mutate spy.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useLibraryHealth } from '@/hooks/useTestLibrary'
import { suitesService } from '@/services/suitesService'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type {
  AIReviewResult, ManagedTestCase, TestCaseComment, TestCaseReview, TestCaseVersion,
} from '@/types/test-management'
import { TestCasesTab } from './TestManagementPage'

// Its own read, tested in signing.test.tsx.
vi.mock('@/components/testManagement/SignatureList', () => ({ default: () => null }))
vi.mock('@/services/permissionsService', async () => (await import('@/test/projectRoleMocks')).sameRoleInEveryProject())
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('@/hooks/useNow', () => ({ useNow: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('@/hooks/useDataFreshness', () => ({ useDataFreshness: () => Date.parse('2026-10-10T12:00:00Z') }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    testManagementService: {
      ...real.testManagementService,
      listCases: vi.fn(), getAuditLog: vi.fn(), getCaseReviews: vi.fn(), getCaseComments: vi.fn(),
      getCaseHistory: vi.fn(), getAllowedTransitions: vi.fn(), aiReview: vi.fn(), requestReview: vi.fn(),
      transitionCase: vi.fn(), addComment: vi.fn(),
    },
  }
})
vi.mock('@/services/testCaseEditingService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testCaseEditingService')>()
  return { ...real, testCaseEditingService: { ...real.testCaseEditingService, getCaseFresh: vi.fn(), restoreVersion: vi.fn() } }
})

const service = vi.mocked(testManagementService)
const editing = vi.mocked(testCaseEditingService)
const mutateHealth = vi.fn()

function base(overrides: Partial<ManagedTestCase>): ManagedTestCase {
  return {
    id: 'case-x', project_id: 'project-1', title: 'x', test_type: 'functional', priority: 'high',
    severity: 'major', test_suite_id: null, status: 'draft', version: 1, is_automated: false,
    automation_status: 'not_automated', ai_generated: false, source: 'managed', author_id: 'u-author',
    allowed_actions: ['activate', 'request_review'], reason_required_actions: [],
    created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-09T00:00:00Z', ...overrides,
  }
}

const REFUND = base({ id: 'c-1', title: 'Verify refund email', version: 3, tags: ['payments', 'email'] })
const IN_REVIEW = base({ id: 'c-2', title: 'Sign in with SSO', status: 'under_review' })
const REVIEWED = base({ id: 'c-3', title: 'Reviewed before', ai_review_notes: { summary: 'Fine as it is' } })
const AUTOMATION = base({
  id: 'auto-1', title: 'checkout_spec.ts › pays', source: 'automation', allowed_actions: [], canonical_test_case_id: 'canon-9',
})

function signIn(role: string) {
  act(() => useAuthStore.setState({ user: { id: 'u-1', username: 'qa', role } as never }))
}

/** The Cases tab with one case open; answers its pane. */
async function open(caseItem: ManagedTestCase, { lifecycleV2 = true, projectId = 'project-1' as string | null } = {}) {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={['/test-management']}>
        <Routes>
          <Route path="/test-management" element={<TestCasesTab followAiTask={vi.fn()} projectId={projectId} lifecycleV2={lifecycleV2} />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
  await waitFor(() => expect(row(caseItem.id)).not.toBeNull())
  fireEvent.click(row(caseItem.id) as HTMLElement)
  return pane(caseItem.title)
}

const row = (id: string) => document.querySelector<HTMLElement>(`tr[data-case-row="${id}"]`)
const pane = (title: string) => screen.getByRole('complementary', { name: title })
const tab = (panel: HTMLElement, name: string) => fireEvent.click(within(panel).getByRole('button', { name }))
const cell = (panel: HTMLElement, label: string) => within(panel).getByText(label).parentElement as HTMLElement

/** The list and the library health are read again (one read each on arrival). */
async function expectListsReRead() {
  await waitFor(() => expect(service.listCases).toHaveBeenCalledTimes(2))
  expect(service.listCases.mock.calls[1][0]).toBe('project-1')
  expect(mutateHealth).toHaveBeenCalled()
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  signIn('QA_LEAD')
  act(() => useProjectStore.setState({ activeProjectId: 'project-1' }))
  vi.mocked(useLibraryHealth).mockReturnValue(
    { data: undefined, error: undefined, isLoading: false, mutate: mutateHealth } as unknown as ReturnType<typeof useLibraryHealth>,
  )
  service.listCases.mockResolvedValue({ items: [REFUND, IN_REVIEW, REVIEWED, AUTOMATION], total: 4, page: 1, size: 25, pages: 1 })
  service.getAuditLog.mockResolvedValue({ items: [], total: 0, page: 1, size: 5, pages: 0 })
  service.getCaseReviews.mockResolvedValue([])
  service.getCaseComments.mockResolvedValue([])
  service.getCaseHistory.mockResolvedValue([])
  service.getAllowedTransitions.mockResolvedValue([])
})
afterEach(() => {
  vi.restoreAllMocks()
  act(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: 'all' })
  })
})

describe('the case pane: AI Review', () => {
  const RESULT: AIReviewResult = {
    quality_score: 72,
    grade: 'B',
    summary: 'Clear, but the refund amount is never checked.',
    issues: [
      { severity: 'critical', category: 'missing assertion', description: 'No step checks the amount', step: 2 },
      { severity: 'minor', category: 'wording', description: 'The title is vague' },
    ],
    suggestions: [{ field: 'expected_result', suggestion: 'Name the refunded amount' }],
    positive_aspects: ['Preconditions are complete'],
  }

  it('runs once, shows the score, every finding and its step, and re-reads the lists', async () => {
    let answer: (result: AIReviewResult) => void = () => undefined
    service.aiReview.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
    const panel = await open(REFUND)
    tab(panel, 'AI Review')
    expect(within(panel).queryByText('Quality Score')).toBeNull()

    fireEvent.click(within(panel).getByRole('button', { name: 'Run AI Review' }))
    const running = within(panel).getByRole('button', { name: /Reviewing…/ })
    expect(running).toBeDisabled()
    fireEvent.click(running)
    await act(async () => { answer(RESULT) })

    expect(service.aiReview.mock.calls).toEqual([['c-1']])
    expect(toast.success).toHaveBeenCalledWith('AI review complete')
    expect(cell(panel, 'Quality Score')).toHaveTextContent('72')
    expect(cell(panel, 'Grade')).toHaveTextContent('B')
    expect(within(panel).getByText('Clear, but the refund amount is never checked.')).toBeInTheDocument()
    expect(within(panel).getByText('missing assertion (Step #2)').parentElement).toHaveTextContent('No step checks the amount')
    // An issue about the whole case names no step.
    expect(within(panel).getByText('wording')).toBeInTheDocument()
    expect(cell(panel, 'expected_result')).toHaveTextContent('Name the refunded amount')
    expect(within(panel).getByText('Preconditions are complete')).toBeInTheDocument()
    await expectListsReRead()
  })

  it('a failed review says so, shows no score, and can be run again', async () => {
    service.aiReview.mockRejectedValueOnce(new Error('503'))
    const panel = await open(REFUND)
    tab(panel, 'AI Review')
    fireEvent.click(within(panel).getByRole('button', { name: 'Run AI Review' }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('AI review failed'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(within(panel).queryByText('Quality Score')).toBeNull()
    expect(service.listCases).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Run AI Review' })).toBeEnabled())
  })

  it('in All Projects a tester is told to choose a project, and nothing can be run', async () => {
    signIn('TESTER')
    const panel = await open(REFUND, { projectId: null })
    tab(panel, 'AI Review')
    expect(within(panel).getByText('Choose a project to run an AI review.')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Run AI Review' })).toBeNull()
  })

  it('shows the review the case already has; one without a score reads "—", never 0', async () => {
    const panel = await open(REVIEWED)
    tab(panel, 'AI Review')
    expect(within(panel).getByText('Fine as it is')).toBeInTheDocument()
    expect(cell(panel, 'Quality Score')).toHaveTextContent(/^—Quality Score$/)
    expect(within(panel).queryByText('Grade')).toBeNull()
    expect(within(panel).queryByText('Issues Found')).toBeNull()
    expect(service.aiReview).not.toHaveBeenCalled()
  })

  // A failed model call is answered 200, with `error` and a score of 0.
  it('an answer that carries an error is a failed review, not a score of 0', async () => {
    service.aiReview.mockResolvedValueOnce({ error: 'Failed to parse AI response', quality_score: 0 })
    const panel = await open(REFUND)
    tab(panel, 'AI Review')
    fireEvent.click(within(panel).getByRole('button', { name: 'Run AI Review' }))
    await waitFor(() => expect(service.aiReview).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Run AI Review' })).toBeEnabled())
    expect(toast.success).not.toHaveBeenCalled()
    expect(within(panel).queryByText('Quality Score')).toBeNull()
  })

  it('a failed review that was stored on the case is not shown as its score', async () => {
    const failed = { ...REFUND, ai_quality_score: 0, ai_review_notes: { error: 'Failed to parse AI response', quality_score: 0 } }
    service.listCases.mockResolvedValue({ items: [failed], total: 1, page: 1, size: 25, pages: 1 })
    const panel = await open(failed)
    tab(panel, 'AI Review')
    expect(within(panel).getByRole('button', { name: 'Run AI Review' })).toBeEnabled()
    expect(within(panel).queryByText('Quality Score')).toBeNull()
  })
})

describe('the case pane: Reviews and Comments', () => {
  const review = (overrides: Partial<TestCaseReview>): TestCaseReview => ({
    id: 'r-1', test_case_id: 'c-1', status: 'approved', ai_review_completed: false,
    created_at: '2026-10-02T15:00:00Z', updated_at: '2026-10-02T15:00:00Z', ...overrides,
  })
  const comment = (overrides: Partial<TestCaseComment>): TestCaseComment => ({
    id: 'm-1', test_case_id: 'c-1', content: 'Add the amount', comment_type: 'general', is_resolved: false,
    created_at: '2026-10-02T15:00:00Z', updated_at: '2026-10-02T15:00:00Z', ...overrides,
  })

  it('asks for the reviews of the open case only once its tab opens, and lists each with what it says', async () => {
    service.getCaseReviews.mockResolvedValue([
      review({ id: 'r-1', status: 'rejected', human_notes: 'Step 2 is missing' }),
      review({ id: 'r-2', status: 'approved', ai_review_completed: true, ai_quality_score: 0 }),
      // Not finished: its score is not one yet.
      review({ id: 'r-3', status: 'under_review', ai_quality_score: 55 }),
      // The model failed: its 0 is not a score.
      review({ id: 'r-4', status: 'under_review', ai_review_completed: true, ai_quality_score: 0, ai_review_notes: { error: 'timeout' } }),
    ])
    const panel = await open(REFUND)
    expect(service.getCaseReviews).not.toHaveBeenCalled()
    tab(panel, 'Reviews')

    expect(await within(panel).findByText('Step 2 is missing')).toBeInTheDocument()
    expect(service.getCaseReviews).toHaveBeenCalledWith('c-1')
    expect(within(panel).getByText('rejected')).toBeInTheDocument()
    // A score of 0 is a score; the unfinished and the failed review show none.
    expect(within(panel).getAllByText('AI Score:')).toHaveLength(1)
    expect(cell(panel, 'AI Score:')).toHaveTextContent('AI Score:0')
    expect(within(panel).queryByText('55')).toBeNull()
  })

  it('a case nobody reviewed says how to get one', async () => {
    const panel = await open(REFUND)
    tab(panel, 'Reviews')
    expect(await within(panel).findByText('No reviews')).toBeInTheDocument()
    expect(within(panel).getByText('Request a review to get feedback on this test case')).toBeInTheDocument()
  })

  it('lists the comments, and a posted one is sent for this case and read back', async () => {
    service.getCaseComments
      .mockResolvedValueOnce([comment({ step_number: 2 }), comment({ id: 'm-2', content: 'Done', is_resolved: true })])
      .mockResolvedValue([comment({ step_number: 2 }), comment({ id: 'm-3', content: 'Looks right now' })])
    service.addComment.mockResolvedValue(comment({ id: 'm-3', content: 'Looks right now' }))
    const panel = await open(REFUND)
    expect(service.getCaseComments).not.toHaveBeenCalled()
    tab(panel, 'Comments')

    const first = (await within(panel).findByText('Add the amount')).parentElement as HTMLElement
    expect(first).toHaveTextContent('Step #2')
    // A resolved comment is dimmed; an open one is not.
    expect(first).not.toHaveClass('opacity-60')
    expect(within(panel).getByText('Done').parentElement).toHaveClass('opacity-60')

    const box = within(panel).getByPlaceholderText('Add a comment…')
    fireEvent.change(box, { target: { value: '  Looks right now  ' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'Post Comment' }))
    expect(await within(panel).findByText('Looks right now')).toBeInTheDocument()
    expect(service.addComment).toHaveBeenCalledWith('c-1', { content: 'Looks right now', comment_type: 'general' })
    expect(service.getCaseComments).toHaveBeenCalledTimes(2)
    expect(box).toHaveValue('')
  })

  it('a comment the server refuses stays in the box and is not shown as posted', async () => {
    service.addComment.mockRejectedValueOnce(new Error('500'))
    const panel = await open(REFUND)
    tab(panel, 'Comments')
    await within(panel).findByText('No comments yet')
    const box = within(panel).getByPlaceholderText('Add a comment…')
    fireEvent.change(box, { target: { value: 'Keep me' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'Post Comment' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to add comment'))
    expect(box).toHaveValue('Keep me')
    expect(service.getCaseComments).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['Reviews', 'getCaseReviews', 'No reviews'],
    ['Comments', 'getCaseComments', 'No comments yet'],
    ['History', 'getCaseHistory', 'No history yet'],
  ] as const)('a failed %s read does not say there are none', async (label, read, empty) => {
    service[read].mockRejectedValue(new Error('500'))
    const panel = await open(REFUND)
    tab(panel, label)
    await waitFor(() => expect(service[read]).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(panel.querySelector('.animate-spin')).toBeNull())
    expect(within(panel).queryByText(empty)).toBeNull()
    service[read].mockResolvedValue([])
    fireEvent.click(within(within(panel).getByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await within(panel).findByText(empty)).toBeInTheDocument()
  })
})

describe('the case pane: moves that change the case', () => {
  it('a Status move is sent for the version on screen, shown in the pane, and both lists re-read', async () => {
    service.transitionCase.mockResolvedValue({ ...REFUND, status: 'active', version: 4 })
    const panel = await open(REFUND)
    fireEvent.click(within(panel).getByRole('button', { name: 'Make active' }))

    await waitFor(() => expect(cell(pane(REFUND.title), 'Version')).toHaveTextContent('4'))
    expect(service.transitionCase.mock.calls).toEqual([['c-1', { action: 'activate', expected_version: 3 }]])
    expect(within(pane(REFUND.title)).getByText('active')).toBeInTheDocument()
    await expectListsReRead()
  })

  it('the Lifecycle tab offers what the server allows; a move there updates the pane and the lists', async () => {
    service.getAllowedTransitions.mockResolvedValue([
      { action: 'request_review', allowed: true },
      { action: 'archive', allowed: false, blocked_reason: 'Deprecate the case first.' },
    ])
    service.transitionCase.mockResolvedValue({ ...REFUND, status: 'review_requested', version: 4 })
    const panel = await open(REFUND)
    tab(panel, 'Lifecycle')
    const lifecycle = await within(panel).findByRole('region', { name: 'Test case lifecycle' })
    fireEvent.click(await within(lifecycle).findByRole('button', { name: 'Request review' }))

    await expectListsReRead()
    expect(service.getAllowedTransitions).toHaveBeenCalledWith('c-1')
    expect(service.transitionCase).toHaveBeenCalledWith('c-1', { action: 'request_review', expected_version: 3 })
    // The pane shows the state the server answered (its own pill and the panel's).
    expect(within(pane(REFUND.title)).getAllByText('review requested')).toHaveLength(2)
  })

  it('without lifecycle v2: Request Review asks for this case and re-reads the lists; Edit still opens the form', async () => {
    service.requestReview.mockResolvedValue({} as TestCaseReview)
    const panel = await open(REFUND, { lifecycleV2: false })
    expect(within(panel).queryByRole('button', { name: 'Lifecycle' })).toBeNull()
    fireEvent.click(within(panel).getByRole('button', { name: 'Request Review' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Review requested'))
    expect(service.requestReview.mock.calls).toEqual([['c-1']])
    await expectListsReRead()

    fireEvent.click(within(panel).getByRole('button', { name: 'Edit' }))
    expect(within(panel).getByRole('region', { name: 'Edit test case' })).toBeInTheDocument()
  })

  it('a refused Request Review says so and changes nothing', async () => {
    service.requestReview.mockRejectedValue(new Error('409'))
    const panel = await open(REFUND, { lifecycleV2: false })
    fireEvent.click(within(panel).getByRole('button', { name: 'Request Review' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to request review'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(service.listCases).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Request Review' })).toBeEnabled())
  })

  it('a case already in review is not offered a second request', async () => {
    const panel = await open(IN_REVIEW, { lifecycleV2: false })
    expect(within(panel).getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Request Review' })).toBeNull()
  })

  it('Promote on an automation row creates the managed case, closes the pane and re-reads the lists', async () => {
    const promote = vi.spyOn(suitesService, 'promoteCanonical').mockResolvedValue({} as never)
    const panel = await open(AUTOMATION)
    fireEvent.click(within(within(panel).getByTestId('tm-case-promote')).getByRole('button', { name: 'Promote to managed case' }))
    await waitFor(() => expect(screen.queryByRole('complementary', { name: AUTOMATION.title })).toBeNull())
    expect(promote.mock.calls).toEqual([['canon-9']])
    await expectListsReRead()
  })

  it('a refused Promote keeps the pane open with the server\'s reason', async () => {
    vi.spyOn(suitesService, 'promoteCanonical').mockRejectedValue({ response: { data: { detail: 'Already linked to another case.' } } })
    const panel = await open(AUTOMATION)
    fireEvent.click(within(within(panel).getByTestId('tm-case-promote')).getByRole('button', { name: 'Promote to managed case' }))
    expect(await within(panel).findByRole('alert')).toHaveTextContent('Already linked to another case.')
    expect(pane(AUTOMATION.title)).toBeInTheDocument()
    expect(service.listCases).toHaveBeenCalledTimes(1)
  })
})

describe('the case pane: History when someone else saved first', () => {
  const version = (n: number): TestCaseVersion => ({
    id: `v-${n}`, test_case_id: 'c-1', version: n, title: `Title ${n}`, status: 'draft',
    change_type: n === 1 ? 'created' : 'updated', created_at: `2026-10-0${n}T00:00:00Z`,
  })

  async function refusedRestore() {
    service.getCaseHistory.mockResolvedValue([version(3), version(2), version(1)])
    editing.restoreVersion.mockRejectedValue({ response: { status: 409 } })
    const panel = await open(REFUND)
    tab(panel, 'History')
    await waitFor(() => expect(panel.querySelector('[data-history-version="1"]')).not.toBeNull())
    const card = panel.querySelector('[data-history-version="1"]') as HTMLElement
    fireEvent.click(within(card).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(card).getByRole('button', { name: 'Restore' }))
    expect(await within(card).findByRole('alert')).toHaveTextContent('This test case changed since you opened it.')
    return within(card).getByRole('button', { name: 'Reload' })
  }

  it('Reload puts the saved case in the pane and reads the history again', async () => {
    editing.getCaseFresh.mockResolvedValue({ ...REFUND, title: 'Verify refund email v4', version: 4 })
    const reload = await refusedRestore()
    expect(editing.getCaseFresh).not.toHaveBeenCalled()
    fireEvent.click(reload)
    expect(await screen.findByRole('complementary', { name: 'Verify refund email v4' })).toBeInTheDocument()
    expect(editing.getCaseFresh).toHaveBeenCalledWith('c-1')
    await waitFor(() => expect(service.getCaseHistory).toHaveBeenCalledTimes(2))
  })

  it('a Reload that fails leaves the case that was open', async () => {
    editing.getCaseFresh.mockRejectedValue(new Error('500'))
    const reload = await refusedRestore()
    fireEvent.click(reload)
    await waitFor(() => expect(service.getCaseHistory).toHaveBeenCalledTimes(2))
    // Let the refused read land before looking.
    await act(async () => undefined)
    expect(pane(REFUND.title)).toBeInTheDocument()
  })
})

describe('the case pane: Details', () => {
  it('shows the case\'s tags', async () => {
    const panel = await open(REFUND)
    expect(within(cell(panel, 'Tags')).getByText('payments')).toBeInTheDocument()
    expect(within(cell(panel, 'Tags')).getByText('email')).toBeInTheDocument()
  })

  it('a click on the tab already open keeps a half-typed edit and asks nothing', async () => {
    const panel = await open(REFUND)
    fireEvent.click(within(panel).getByRole('button', { name: 'Edit' }))
    const form = within(panel).getByRole('region', { name: 'Edit test case' })
    fireEvent.change(within(form).getByRole('textbox', { name: 'Title' }), { target: { value: 'Half typed' } })
    tab(panel, 'Details')
    expect(within(form).queryByText(/Discard your changes to/)).toBeNull()
    expect(within(panel).getByRole('textbox', { name: 'Title' })).toHaveValue('Half typed')
  })
})
