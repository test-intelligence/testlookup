/**
 * Approvals: what a reviewer's buttons send, what stays when the server
 * refuses, and what the queue shows afterwards. The real `useTestCases` runs
 * on a fresh SWR cache over a stubbed service, so the queue is what the two
 * list reads answered (`ApprovalsTab.test.tsx` covers the merge of the two
 * lists, the audit notes and the failed refresh).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { useProjectStore } from '@/store/projectStore'
import type { AIReviewResult, ManagedTestCase } from '@/types/test-management'
import ApprovalsTab from './ApprovalsTab'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    testManagementService: {
      ...real.testManagementService,
      listCases: vi.fn(), aiReview: vi.fn(), reviewAction: vi.fn(), transitionCase: vi.fn(),
    },
  }
})
const service = vi.mocked(testManagementService)

function reviewCase(overrides: Partial<ManagedTestCase> = {}): ManagedTestCase {
  return {
    id: 'c-1', project_id: 'project-1', title: 'Verify refund email', test_type: 'functional', priority: 'high', severity: 'major',
    test_suite_id: null, status: 'review_requested', version: 3, is_automated: false, automation_status: 'not_automated',
    ai_generated: false, allowed_actions: ['claim_review', 'reject', 'withdraw_review'],
    created_at: '2026-10-01T15:00:00Z', updated_at: '2026-10-05T15:00:00Z', ...overrides,
  }
}
const REFUND = reviewCase()
const SSO = reviewCase({ id: 'c-2', title: 'Sign in with SSO', version: 5 })
const CLAIMED = reviewCase({ status: 'under_review', version: 4, allowed_actions: ['approve', 'request_changes', 'reject', 'unclaim'] })

/** The server's two queues: what a read of each answers from now on. */
let queue: ManagedTestCase[]
let total: number | undefined

function renderTab({ lifecycleV2 = true } = {}) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <ApprovalsTab projectId="project-1" lifecycleV2={lifecycleV2} />
    </SWRConfig>,
  )
}

async function card(title: string): Promise<HTMLElement> {
  return (await screen.findByRole('heading', { name: title })).closest('.card') as HTMLElement
}
const buttons = (within_: HTMLElement) => within(within_).getAllByRole('button').map((b) => b.textContent)
const press = (within_: HTMLElement, name: string) => fireEvent.click(within(within_).getByRole('button', { name }))
const notes = (form: HTMLElement) => within(form).getByRole('textbox', { name: /Review notes/ })
/** Reads of each of the two lists so far. */
const reads = () => service.listCases.mock.calls.filter(([, params]) => params?.status === 'review_requested').length

beforeEach(() => {
  vi.resetAllMocks()
  queue = [REFUND, SSO]
  total = undefined
  act(() => useProjectStore.setState({ activeProjectId: 'project-1' }))
  service.listCases.mockImplementation((_project, params) => {
    const items = queue.filter((tc) => tc.status === params?.status)
    return Promise.resolve({ items, total: items.length > 0 && total ? total : items.length, page: 1, size: 50, pages: 1 })
  })
})
afterEach(() => { act(() => useProjectStore.setState({ activeProjectId: 'all' })) })

describe('Approvals: the queue', () => {
  it('asks for both review states of this project and shows what a reviewer needs to choose', async () => {
    queue = [reviewCase({ feature_area: 'Payments', objective: 'The buyer is told', ai_quality_score: 82, steps: [{ step_number: 1, action: 'a', expected_result: 'b' }] })]
    renderTab()
    const refund = await card('Verify refund email')
    expect(screen.getByText('1 test cases awaiting review')).toBeInTheDocument()
    for (const text of ['high', 'functional', 'Payments', 'The buyer is told', 'Requested Oct 5, 2026', '1 steps', '82']) {
      expect(within(refund).getByText(text)).toBeInTheDocument()
    }
    expect(service.listCases.mock.calls).toEqual([
      ['project-1', { status: 'review_requested', size: 50 }],
      ['project-1', { status: 'under_review', size: 50 }],
    ])
    // Withdrawing is the author's move, not the reviewer's: it has no button here.
    expect(buttons(refund)).toEqual(['AI Review', 'Claim review', 'Reject'])
  })

  it('says there is nothing to review', async () => {
    queue = []
    renderTab()
    expect(await screen.findByText('No pending reviews')).toBeInTheDocument()
    expect(screen.getByText('0 test cases awaiting review')).toBeInTheDocument()
  })

  it('a list that failed is read again on Retry, and its cases get their buttons back', async () => {
    service.listCases.mockRejectedValueOnce(new Error('503'))
    renderTab()
    expect(await screen.findByRole('alert')).toHaveTextContent('The review queue could not be loaded completely.')
    expect(screen.queryByText('No pending reviews')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Retry both lists' }))
    expect(buttons(await card('Verify refund email'))).toEqual(['AI Review', 'Claim review', 'Reject'])
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('counts every case that waits, not only the 50 it read', async () => {
    queue = Array.from({ length: 50 }, (_, i) => reviewCase({ id: `c-${i}`, title: `Case ${i}` }))
    total = 72
    renderTab()
    await card('Case 0')
    expect(screen.getByText(/72/)).toBeInTheDocument()
    expect(screen.getByText(/72/)).toHaveTextContent('72 test cases awaiting review · 50 shown. The Cases tab lists them all by status.')
  })
})

describe('Approvals: claiming and deciding', () => {
  it('Claim is sent at once with the version shown; the card then offers the decision', async () => {
    let answer: (tc: ManagedTestCase) => void = () => undefined
    service.transitionCase.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
    renderTab()
    press(await card('Verify refund email'), 'Claim review')
    expect(service.transitionCase.mock.calls).toEqual([['c-1', { action: 'claim_review', expected_version: 3 }]])
    // One decision at a time: every case's moves wait for the answer.
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'Saving…' })).toBeDisabled()
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'Reject' })).toBeDisabled()
    expect(within(await card('Sign in with SSO')).getByRole('button', { name: 'Claim review' })).toBeDisabled()

    queue = [CLAIMED, SSO]
    await act(async () => answer(CLAIMED))
    expect(toast.success).toHaveBeenCalledWith('Review claimed')
    expect(buttons(await card('Verify refund email'))).toEqual(['AI Review', 'Approve', 'Request changes', 'Reject', 'Unclaim'])
    expect(within(await card('Sign in with SSO')).getByRole('button', { name: 'Claim review' })).toBeEnabled()
    await waitFor(() => expect(reads()).toBe(2))
  })

  it('Unclaim puts the case back among the requested ones, even before the lists answer', async () => {
    queue = [CLAIMED]
    service.transitionCase.mockResolvedValueOnce(reviewCase({ version: 5 }))
    renderTab()
    press(await card('Verify refund email'), 'Unclaim')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Review unclaimed'))
    expect(buttons(await card('Verify refund email'))).toEqual(['AI Review', 'Claim review', 'Reject'])
    expect(screen.getByText('1 test cases awaiting review')).toBeInTheDocument()
  })

  it('an approved case leaves the queue; the other stays', async () => {
    queue = [CLAIMED, SSO]
    service.transitionCase.mockResolvedValueOnce(reviewCase({ status: 'approved', version: 5 }))
    renderTab()
    press(await card('Verify refund email'), 'Approve')
    const form = screen.getByRole('region', { name: 'Approve' })
    fireEvent.change(notes(form), { target: { value: ' Covers the refund ' } })
    press(form, 'Approve')
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Test case approved'))
    expect(service.transitionCase.mock.calls).toEqual([['c-1', { action: 'approve', expected_version: 4, notes: 'Covers the refund' }]])
    expect(screen.queryByRole('heading', { name: 'Verify refund email' })).toBeNull()
    expect(screen.getByText('1 test cases awaiting review')).toBeInTheDocument()
  })

  it('a refused decision says so and keeps the case, the form and the notes', async () => {
    queue = [CLAIMED]
    service.transitionCase.mockRejectedValueOnce(new Error('409'))
    renderTab()
    press(await card('Verify refund email'), 'Reject')
    fireEvent.change(notes(screen.getByRole('region', { name: 'Reject' })), { target: { value: 'Duplicate of TC-9' } })
    press(screen.getByRole('region', { name: 'Reject' }), 'Reject')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Action failed'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(notes(screen.getByRole('region', { name: 'Reject' }))).toHaveValue('Duplicate of TC-9')
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'Approve' })).toBeEnabled()
    expect(reads()).toBe(1)
  })

  it('one decision form at a time: the same button does nothing, another asks over typed notes, Cancel drops it', async () => {
    queue = [CLAIMED]
    renderTab()
    const refund = await card('Verify refund email')
    press(refund, 'Approve')
    fireEvent.change(notes(screen.getByRole('region', { name: 'Approve' })), { target: { value: 'Looks right' } })
    fireEvent.click(within(refund).getAllByRole('button', { name: 'Approve' })[0])
    expect(notes(screen.getByRole('region', { name: 'Approve' }))).toHaveValue('Looks right')
    expect(screen.queryByText(/Discard your changes/)).toBeNull()

    press(refund, 'Request changes')
    expect(screen.getByText(/Discard your changes/)).toHaveTextContent('Discard your changes to "Approve"?')
    press(refund, 'Discard changes')
    const form = screen.getByRole('region', { name: 'Request changes' })
    expect(notes(form)).toHaveValue('')
    press(form, 'Cancel')
    expect(screen.queryByRole('region', { name: 'Request changes' })).toBeNull()
    expect(service.transitionCase).not.toHaveBeenCalled()
  })

  it('a case submitted again after its changes is back in the queue', async () => {
    queue = [CLAIMED, SSO]
    service.transitionCase
      .mockResolvedValueOnce(reviewCase({ status: 'draft', version: 5 }))
      .mockResolvedValueOnce(reviewCase({ ...SSO, status: 'under_review', version: 6 }))
    renderTab()
    press(await card('Verify refund email'), 'Request changes')
    fireEvent.change(notes(screen.getByRole('region', { name: 'Request changes' })), { target: { value: 'Name the amount' } })
    press(screen.getByRole('region', { name: 'Request changes' }), 'Request changes')
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Verify refund email' })).toBeNull())

    // Its author changes it and asks again; the reviewer's next move re-reads the lists.
    queue = [reviewCase({ version: 7 }), { ...SSO, status: 'under_review', version: 6 }]
    press(await card('Sign in with SSO'), 'Claim review')
    await waitFor(() => expect(reads()).toBe(3))
    await act(async () => undefined)
    expect(screen.queryByRole('heading', { name: 'Verify refund email' })).not.toBeNull()
  })

  it('a claimed case that someone else decided leaves the queue', async () => {
    service.transitionCase
      .mockResolvedValueOnce(CLAIMED)
      .mockResolvedValueOnce(reviewCase({ ...SSO, status: 'under_review', version: 6 }))
    renderTab()
    const refund = await card('Verify refund email')
    queue = [CLAIMED, SSO]
    press(refund, 'Claim review')
    await waitFor(() => expect(reads()).toBe(2))
    await act(async () => undefined)
    expect(buttons(await card('Verify refund email'))).toContain('Approve')

    // A lead approves it; the reviewer's next move re-reads the lists.
    queue = [{ ...SSO, status: 'under_review', version: 6 }]
    press(await card('Sign in with SSO'), 'Claim review')
    await waitFor(() => expect(reads()).toBe(3))
    await act(async () => undefined)
    expect(screen.queryByRole('heading', { name: 'Verify refund email' })).toBeNull()
    expect(screen.getByText('1 test cases awaiting review')).toBeInTheDocument()
  })
})

describe('Approvals: AI Review', () => {
  const RESULT = { quality_score: 72, grade: 'B' } as AIReviewResult

  it('runs once per case, says so, and the lists are read again for the score', async () => {
    let answer: (result: AIReviewResult) => void = () => undefined
    service.aiReview.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
    renderTab()
    press(await card('Verify refund email'), 'AI Review')
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'AI Review' })).toBeDisabled()
    expect(within(await card('Sign in with SSO')).getByRole('button', { name: 'AI Review' })).toBeEnabled()

    queue = [{ ...REFUND, ai_quality_score: 72 }, SSO]
    await act(async () => answer(RESULT))
    expect(service.aiReview.mock.calls).toEqual([['c-1']])
    expect(toast.success).toHaveBeenCalledWith('AI review complete')
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'AI reviewed' })).toBeDisabled()
    expect(await within(await card('Verify refund email')).findByText('72')).toBeInTheDocument()
  })

  it('a failed review says so and can be run again', async () => {
    service.aiReview.mockRejectedValueOnce(new Error('503'))
    renderTab()
    press(await card('Verify refund email'), 'AI Review')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('AI review failed'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'AI Review' })).toBeEnabled()
    expect(reads()).toBe(1)
  })

  // A failed model call is answered 200, with `error` and a score of 0.
  it('a model that did not answer is not a completed review', async () => {
    service.aiReview.mockResolvedValueOnce({ error: 'LLM unavailable', quality_score: 0 } as unknown as AIReviewResult)
    renderTab()
    press(await card('Verify refund email'), 'AI Review')
    await waitFor(() => expect(vi.mocked(toast.success).mock.calls.length + vi.mocked(toast.error).mock.calls.length).toBe(1))
    expect(toast.success).not.toHaveBeenCalled()
    expect(within(await card('Verify refund email')).getByRole('button', { name: 'AI Review' })).toBeEnabled()
  })

  it('a failed review that was stored on the case is not shown as its score', async () => {
    queue = [{ ...REFUND, ai_quality_score: 0, ai_review_notes: { error: 'LLM unavailable', quality_score: 0 } }, { ...SSO, ai_quality_score: 0 }]
    renderTab()
    expect(within(await card('Verify refund email')).queryByText(/AI Score/)).toBeNull()
    expect(within(await card('Sign in with SSO')).getByText(/AI Score/)).toBeInTheDocument()
  })
})
