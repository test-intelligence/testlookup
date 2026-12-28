/**
 * GenerationReviewPanel: accepting and rejecting drafts, one at a time, and a
 * refusal (`GenerationReviewPanel.test.tsx` covers the citations, a preview and
 * the accept that works).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ragService } from '@/services/ragGenerationService'
import { useAuthStore } from '@/store/authStore'
import type { RagGenerateResponse } from '@/types/rag-generation'
import GenerationReviewPanel from './GenerationReviewPanel'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/ragGenerationService', () => ({ ragService: { acceptCase: vi.fn(), rejectCase: vi.fn() } }))
const service = vi.mocked(ragService)

const draft = (title: string) => ({ title, description: null, steps: [], test_type: 'functional', priority: 'high', severity: 'major' })
const RESULT: RagGenerateResponse = {
  batch_id: 'batch-1', generation_mode: 'ungrounded', citations: [], coverage_summary: null, gaps_noted: [],
  test_cases: [draft('Coupon applies once'), draft('Tax rounds per line')], created_ids: ['tc-1', 'tc-2'],
}

function open(result: Partial<RagGenerateResponse> = {}) {
  const onCaseAccepted = vi.fn()
  render(<MemoryRouter><GenerationReviewPanel projectId="p1" result={{ ...RESULT, ...result }} onCaseAccepted={onCaseAccepted} /></MemoryRouter>)
  return onCaseAccepted
}
const card = (title: string) => screen.getByRole('heading', { name: title }).closest('.space-y-2') as HTMLElement
const press = (title: string, name: string) => fireEvent.click(within(card(title)).getByRole('button', { name }))
const buttons = (title: string) => within(card(title)).queryAllByRole('button').map((b) => b.textContent)

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'u-qa', role: 'QA_ENGINEER' } as never })
})
afterEach(() => useAuthStore.setState({ user: null }))

describe('GenerationReviewPanel: a decision on one draft', () => {
  it('Reject is sent for that draft; it is marked and can no longer be decided, the other can', async () => {
    let answer: () => void = () => undefined
    service.rejectCase.mockReturnValueOnce(new Promise((resolve) => { answer = () => resolve({ id: 'tc-2', status: 'rejected' } as never) }))
    const onCaseAccepted = open()
    press('Tax rounds per line', 'Reject draft')
    // One decision at a time, on any card.
    for (const button of screen.getAllByRole('button')) expect(button).toBeDisabled()
    await act(async () => answer())

    expect(service.rejectCase.mock.calls).toEqual([['batch-1', 'tc-2']])
    expect(toast.success).toHaveBeenCalledWith('Case rejected')
    expect(within(card('Tax rounds per line')).getByText('Rejected')).toBeInTheDocument()
    expect(buttons('Tax rounds per line')).toEqual([])
    expect(within(card('Tax rounds per line')).queryByRole('link')).toBeNull()
    expect(buttons('Coupon applies once')).toEqual(['Accept draft', 'Reject draft'])
    expect(within(card('Coupon applies once')).getByRole('button', { name: 'Accept draft' })).toBeEnabled()
    expect(onCaseAccepted).not.toHaveBeenCalled()
  })

  it('Accept is sent for that draft and the host is told once', async () => {
    service.acceptCase.mockResolvedValue({ id: 'tc-2', status: 'draft' })
    const onCaseAccepted = open()
    press('Tax rounds per line', 'Accept draft')
    expect(await within(card('Tax rounds per line')).findByText('Accepted as draft')).toBeInTheDocument()
    expect(service.acceptCase.mock.calls).toEqual([['batch-1', 'tc-2']])
    expect(onCaseAccepted).toHaveBeenCalledTimes(1)
    expect(within(card('Coupon applies once')).queryByText('Accepted as draft')).toBeNull()
  })

  it.each([
    { name: 'Accept draft', call: 'acceptCase', words: 'Failed to accept case', marks: 'Accepted as draft' },
    { name: 'Reject draft', call: 'rejectCase', words: 'Failed to reject case', marks: 'Rejected' },
  ] as const)('a refused "$name" says so and the draft stays undecided', async ({ name, call, words, marks }) => {
    service[call].mockRejectedValueOnce(new Error('409'))
    const onCaseAccepted = open()
    press('Coupon applies once', name)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(words))
    expect(toast.success).not.toHaveBeenCalled()
    expect(screen.queryByText(marks)).toBeNull()
    expect(onCaseAccepted).not.toHaveBeenCalled()
    await waitFor(() => expect(within(card('Coupon applies once')).getByRole('button', { name })).toBeEnabled())
    expect(buttons('Coupon applies once')).toEqual(['Accept draft', 'Reject draft'])
  })
})

describe('GenerationReviewPanel: what the batch covers', () => {
  it('names the coverage and every requirement no case covers', () => {
    open({ coverage_summary: '2 of 3 requirements', gaps_noted: ['Refund over 30 days', 'Gift cards'] })
    expect(screen.getByText('2 cases generated')).toBeInTheDocument()
    expect(screen.getByText('Coverage: 2 of 3 requirements')).toBeInTheDocument()
    const gaps = screen.getByText('Uncovered Requirements').parentElement as HTMLElement
    expect(within(gaps).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['- Refund over 30 days', '- Gift cards'])
  })

  it('says nothing about gaps or coverage when the answer has none', () => {
    open()
    expect(screen.queryByText('Uncovered Requirements')).toBeNull()
    expect(screen.queryByText(/Coverage:/)).toBeNull()
    // Without knowledge sources there is no evidence to miss.
    expect(screen.queryByText('No verified citations')).toBeNull()
  })
})
