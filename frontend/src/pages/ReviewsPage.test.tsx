/**
 * E8.5: the AI-report review queue (`ReviewsBody`), rendered by Inbox ›
 * Approvals as its "AI reports" source (`/reviews` redirects there).
 *
 * QA leads accept or reject pending AI reports (a reject needs a reason code);
 * everyone else sees the queue read-only. All Projects mode is the host's
 * (the project prompt, no queue fetched): that case moved to
 * `inbox/ApprovalsTab.test.tsx` with the unrouted Review Queue page shell's
 * deletion (W25c HYG-01).
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Review } from '@/types/review'

const hookState = vi.hoisted(() => ({
  reviews: [] as unknown[],
  refresh: vi.fn(() => Promise.resolve()),
  lastState: '' as string,
  error: undefined as unknown,
  canAccessManagement: true,
}))

vi.mock('@/hooks/useReviews', () => ({
  useProjectReviews: (state: string) => {
    hookState.lastState = state
    return {
      reviews: hookState.reviews,
      isLoading: false,
      error: hookState.error,
      isError: !!hookState.error,
      refresh: hookState.refresh,
    }
  },
}))

vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ canAccessManagement: hookState.canAccessManagement }),
}))

vi.mock('@/services/reviewService', () => ({
  reviewService: {
    accept: vi.fn(() => Promise.resolve({})),
    reject: vi.fn(() => Promise.resolve({})),
  },
}))

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

import { ReviewsBody } from './ReviewsPage'
import { reviewService } from '@/services/reviewService'

function review(i: number, overrides: Partial<Review> = {}): Review {
  return {
    id: `rev-${i}`,
    project_id: 'proj-1',
    kind: 'report',
    subject_type: 'pipeline_run',
    subject_id: `pipe-${i}`,
    pipeline_run_id: `pipe-${i}`,
    test_run_id: `run-${i}`,
    workflow_type: 'deep',
    state: 'pending_review',
    reviewed: false,
    reviewed_at: null,
    reason_code: null,
    notes: null,
    evidence_bundle_sha256: null,
    superseded_by: null,
    created_at: '2026-09-12T10:00:00Z',
    requires_human_review: true,
    ai_disclaimer: 'AI-generated content. Verify before acting.',
    ai_disclaimer_version: '2026-09-12.v1',
    ...overrides,
  }
}

const renderPage = () =>
  render(
    <MemoryRouter>
      <ReviewsBody />
    </MemoryRouter>,
  )

beforeEach(() => {
  hookState.reviews = [review(1)]
  hookState.canAccessManagement = true
  hookState.error = undefined
  hookState.refresh.mockClear()
  vi.mocked(reviewService.accept).mockClear()
  vi.mocked(reviewService.reject).mockClear()
})

describe('ReviewsBody', () => {
  it('TL-05 distinguishes reports by their run identity before opening them', () => {
    hookState.reviews = [review(1), review(2)]
    renderPage()
    const rows = screen.getAllByTestId('review-row')
    expect(rows[0]).toHaveTextContent('Run run-1')
    expect(rows[1]).toHaveTextContent('Run run-2')
    expect(within(rows[1]).getByRole('link', { name: 'Open report' }))
      .toHaveAttribute('href', '/runs/run-2?tab=analysis')
  })
  it('a row says what is being approved: suite, build, verdict, failure count and age (issue 994)', () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-09-12T13:00:00Z'))
    try {
      hookState.reviews = [
        review(1, { run_suite_name: 'Checkout', run_build_number: 'main-412', run_verdict: 'NO_GO', run_failure_count: 14 }),
        // A bare number is a build, not a count; a run with no verdict and no failures says so.
        review(2, { run_suite_name: 'API', run_build_number: '413', run_verdict: null, run_failure_count: 0 }),
        // Nothing known about the run (an older server): each cell is a dash, never a made-up value.
        review(3),
        review(4, { test_run_id: null }),
      ]
      renderPage()
      expect(screen.getAllByRole('columnheader').map((th) => th.textContent)).toEqual(
        ['Report', 'Suite', 'Build', 'Verdict', 'Failures', 'Age', 'State', 'Decision', ''],
      )
      const cells = (row: HTMLElement) =>
        Object.fromEntries(Array.from(row.querySelectorAll('[data-review-cell]')).map((td) => [td.getAttribute('data-review-cell'), td.textContent]))
      const [first, second, third, fourth] = screen.getAllByTestId('review-row')
      expect(cells(first)).toEqual({ suite: 'Checkout', build: 'main-412', verdict: 'No-Go', failures: '14', age: '3h ago' })
      expect(first.querySelector('[data-decision]')).toHaveAttribute('data-decision', 'no_go')
      expect(cells(second)).toEqual({ suite: 'API', build: 'Build 413', verdict: '—', failures: '0', age: '3h ago' })
      expect(cells(third)).toEqual({ suite: '—', build: 'Run run-3', verdict: '—', failures: '—', age: '3h ago' })
      expect(cells(fourth)).toMatchObject({ suite: '—', build: '—', verdict: '—', failures: '—' })
      expect(within(fourth).queryByRole('link')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('lists the pending queue by default with its disclaimer and a link to the report', () => {
    renderPage()
    expect(hookState.lastState).toBe('pending_review')
    expect(screen.getAllByTestId('review-row')).toHaveLength(1)
    expect(screen.getByText('Awaiting review')).toBeInTheDocument()
    // UX redesign P4: the run's Analysis tab, not the old /runs/:id/intelligence (which redirects there).
    expect(screen.getByRole('link', { name: 'Open report' })).toHaveAttribute('href', '/runs/run-1?tab=analysis')
    expect(screen.getByText('AI-generated content. Verify before acting.')).toBeInTheDocument()
  })

  it('an inline-input invocation row reads as one and links to the invocation, not to the run report (W23c)', () => {
    hookState.reviews = [
      review(1),
      review(2, { subject_type: 'invocation', subject_id: 'inv-2', test_run_id: 'run 2', workflow_type: 'offline' }),
    ]
    renderPage()
    const [reportRow, invocationRow] = screen.getAllByTestId('review-row')
    expect(invocationRow).toHaveTextContent('Agent invocation (inline input)')
    expect(invocationRow).not.toHaveTextContent('offline report')
    expect(within(invocationRow).getByRole('link', { name: 'Open invocation' }))
      .toHaveAttribute('href', '/agents?run=run%202&invocation=inv-2')
    expect(within(invocationRow).queryByRole('link', { name: 'Open report' })).toBeNull()
    // Every other row is unchanged.
    expect(reportRow).toHaveTextContent('deep report')
    expect(within(reportRow).getByRole('link', { name: 'Open report' })).toHaveAttribute('href', '/runs/run-1?tab=analysis')
  })

  it('switches the state filter from its chips', () => {
    // P4: a filter of the queue (a radio group), no longer a tab bar: the
    // queue sits inside Inbox › Approvals, whose tabs are the page's.
    renderPage()
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('radio', { name: 'Accepted' }))
    expect(hookState.lastState).toBe('accepted')
  })

  it('accepts a report with notes and refreshes the queue', async () => {
    renderPage()
    fireEvent.click(screen.getByTestId('review-accept'))
    fireEvent.change(screen.getByTestId('review-notes'), { target: { value: '  checked the logs ' } })
    fireEvent.click(screen.getByTestId('review-confirm'))
    await waitFor(() => expect(reviewService.accept).toHaveBeenCalledWith('rev-1', 'checked the logs'))
    await waitFor(() => expect(hookState.refresh).toHaveBeenCalled())
  })

  it('cannot reject without a reason code', async () => {
    renderPage()
    fireEvent.click(screen.getByTestId('review-reject'))
    const confirm = screen.getByTestId('review-confirm')
    expect(confirm).toBeDisabled()
    fireEvent.click(confirm)
    expect(reviewService.reject).not.toHaveBeenCalled()

    fireEvent.change(screen.getByTestId('review-reason'), { target: { value: 'unsupported_claim' } })
    expect(confirm).not.toBeDisabled()
    fireEvent.click(confirm)
    await waitFor(() => expect(reviewService.reject).toHaveBeenCalledWith('rev-1', 'unsupported_claim', undefined))
  })

  it('shows the queue read-only to someone who is not a QA lead', () => {
    hookState.canAccessManagement = false
    renderPage()
    expect(screen.getAllByTestId('review-row')).toHaveLength(1)
    expect(screen.queryByTestId('review-accept')).not.toBeInTheDocument()
    expect(screen.getByTestId('review-readonly-note')).toBeInTheDocument()
  })

  it('offers no actions on a settled review', () => {
    hookState.reviews = [review(1, { state: 'accepted', reviewed: true, reviewed_at: '2026-09-12T11:00:00Z' })]
    renderPage()
    expect(screen.queryByTestId('review-accept')).not.toBeInTheDocument()
  })

  it('shows a failed fetch as unavailable, not as an empty queue', () => {
    hookState.reviews = []
    hookState.error = new Error('Network Error')
    renderPage()
    expect(screen.getByTestId('data-unavailable')).toBeInTheDocument()
    expect(screen.queryByText('Nothing here')).not.toBeInTheDocument()
  })

  it('pages a long queue 25 rows at a time', () => {
    hookState.reviews = Array.from({ length: 30 }, (_, i) => review(i))
    renderPage()
    expect(screen.getAllByTestId('review-row')).toHaveLength(25)
    expect(screen.getByText('30 total results')).toBeInTheDocument()
  })
})
