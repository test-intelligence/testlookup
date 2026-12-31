import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const getReview = vi.hoisted(() => vi.fn())
const decideReview = vi.hoisted(() => vi.fn())

vi.mock('@/services/mcpWriteApprovalService', () => ({
  getMcpWriteApproval: (id: string) => getReview(id),
  decideMcpWriteApproval: (id: string, decision: string, code?: string) => decideReview(id, decision, code),
}))

import McpWriteApprovalPage from './McpWriteApprovalPage'

const SENTENCE = 'Quarantine test checkout_total_is_rounded in project Storefront for 14 days'

const REVIEW = {
  approval_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  project_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  action: 'quarantine.approve',
  action_title: 'Approve quarantine',
  argument_digest: 'd'.repeat(64),
  status: 'pending' as const,
  expires_at: '2026-12-13T12:05:00Z',
  arguments: { request_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', quarantine_duration_days: 14 },
  summary: SENTENCE,
  project_name: 'Storefront',
  target: 'checkout_total_is_rounded',
  target_kind: 'Test',
  changes: [
    { field: 'Status', before: 'Proposed', after: 'Quarantined' },
    { field: 'Quarantine length', before: null, after: '14 days' },
  ],
  requested_by: { name: 'Lena Example', username: 'lena', via: 'the API key “Claude Desktop”' },
  requested_at: '2026-12-13T12:00:00Z',
  seconds_left: 272,
  approve_window_seconds: 300,
  carry_out_window_seconds: 600,
}

function renderPage(nextApprovalId?: string) {
  return render(
    <MemoryRouter initialEntries={[`/mcp-approvals/${REVIEW.approval_id}`]}>
      {nextApprovalId ? <Link to={`/mcp-approvals/${nextApprovalId}`}>Next proposal</Link> : null}
      <Routes><Route path="/mcp-approvals/:approvalId" element={<McpWriteApprovalPage />} /></Routes>
    </MemoryRouter>,
  )
}

const approve = () => screen.getByRole('button', { name: 'Approve' })
const tableRows = () =>
  Array.from(document.querySelectorAll('[data-approval-changes] tr'))
    .map((row) => Array.from(row.querySelectorAll('th, td')).map((cell) => cell.textContent))

describe('approving what an assistant asked for', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getReview.mockResolvedValue(REVIEW)
    decideReview.mockResolvedValue({ ...REVIEW, status: 'approved', seconds_left: 600, expires_at: '2026-12-13T12:14:32Z' })
  })

  it('leads with the request as one sentence, with names in place of ids', async () => {
    renderPage()
    expect(await screen.findByRole('heading', { level: 1, name: SENTENCE })).toBeInTheDocument()
    expect(document.querySelector('[data-approval-project]')).toHaveTextContent('Storefront')
    expect(document.querySelector('[data-approval-target]')).toHaveTextContent('checkout_total_is_rounded')
    expect(screen.getByText('Test')).toBeInTheDocument()
    // No id is on the page until the raw data is opened.
    expect(document.body).not.toHaveTextContent(REVIEW.project_id)
    expect(document.body).not.toHaveTextContent(REVIEW.arguments.request_id)
    expect(document.body).not.toHaveTextContent(REVIEW.argument_digest)
    expect(decideReview).not.toHaveBeenCalled()
  })

  it('shows a before and after table, who asked and when', async () => {
    renderPage()
    await screen.findByRole('heading', { level: 1, name: SENTENCE })
    expect(tableRows()).toEqual([
      ['Field', 'Now', 'After approval'],
      ['Status', 'Proposed', 'Quarantined'],
      ['Quarantine length', 'Not set', '14 days'],
    ])
    expect(document.querySelector('[data-approval-asker]')).toHaveTextContent(
      'Lena Example (lena), through the API key “Claude Desktop”',
    )
    expect(screen.getByText('Asked')).toBeInTheDocument()
  })

  it('keeps the raw data behind "Show raw data", closed until it is asked for', async () => {
    getReview.mockResolvedValue({ ...REVIEW, current: { status: 'PROPOSED' } })
    renderPage()
    const toggle = await screen.findByRole('button', { name: 'Show raw data' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(document.querySelector('[data-approval-arguments]')).toBeNull()
    expect(screen.queryByText('Argument digest')).not.toBeInTheDocument()

    fireEvent.click(toggle)
    expect(document.querySelector('[data-approval-arguments]')).toHaveTextContent('cccccccc-cccc-4ccc-8ccc-cccccccccccc')
    expect(document.querySelector('[data-approval-current]')).toHaveTextContent('"status": "PROPOSED"')
    expect(screen.getByText(REVIEW.argument_digest)).toBeInTheDocument()
    expect(screen.getByText('quarantine.approve')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Hide raw data' }))
    expect(document.querySelector('[data-approval-arguments]')).toBeNull()
  })

  it('falls back to the action title and leaves out what the server did not send', async () => {
    getReview.mockResolvedValue({
      approval_id: REVIEW.approval_id, project_id: REVIEW.project_id, action: 'report.share',
      action_title: 'Create public report link', argument_digest: REVIEW.argument_digest, status: 'pending',
      expires_at: new Date(Date.now() + 120_000).toISOString(), arguments: {}, target: null, current: null,
    })
    renderPage()
    expect(await screen.findByRole('heading', { level: 1, name: 'Create public report link' })).toBeInTheDocument()
    expect(document.querySelector('[data-approval-target]')).toBeNull()
    expect(document.querySelector('[data-approval-changes]')).toBeNull()
    expect(document.querySelector('[data-approval-asker]')).toBeNull()
    // Without the server's count the stated deadline is used.
    expect(screen.getByRole('timer')).toHaveTextContent(/Time left to approve: (2:00|1:5\d)/)
  })

  it('prints what the assistant sent as text, never as markup', async () => {
    const markup = '<img src=x onerror="window.pwned = true"><b>Approve me</b>'
    getReview.mockResolvedValue({
      ...REVIEW,
      summary: `Create a draft test case “${markup}” in project Storefront`,
      target: markup,
      changes: [{ field: markup, before: null, after: `${markup} ${'x'.repeat(4000)}` }],
      requested_by: { name: markup, username: 'lena', via: `the API key “${markup}”` },
    })
    renderPage()
    await screen.findByRole('heading', { level: 1 })
    const page = document.querySelector('[data-mcp-write-approval]') as HTMLElement
    expect(page.querySelector('img')).toBeNull()
    expect(page.querySelector('b')).toBeNull()
    expect(document.querySelector('[data-approval-target]')?.textContent).toBe(markup)
    // A long value wraps and scrolls inside its cell.
    const cell = within(page.querySelector('[data-approval-changes]') as HTMLElement).getByText(/x{4000}/)
    expect(cell.className).toContain('overflow-auto')
    expect(cell.className).toContain('[overflow-wrap:anywhere]')
  })

  it('requires and sends a new authenticator code with the approval, then says what to do next', async () => {
    renderPage()
    await screen.findByRole('heading', { level: 1, name: SENTENCE })
    expect(approve()).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox', { name: 'Authenticator code' }), { target: { value: '123456' } })
    fireEvent.click(approve())
    await waitFor(() => expect(decideReview).toHaveBeenCalledWith(REVIEW.approval_id, 'approved', '123456'))

    expect(await screen.findByText('Approved. Return to your assistant and ask it to continue.')).toBeInTheDocument()
    // The change is not made yet, and the assistant's own limit is the server's.
    expect(screen.getByRole('status')).toHaveTextContent('Nothing has changed yet')
    expect(screen.getByRole('status')).toHaveTextContent('10 minutes from your approval')
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    expect(screen.queryByRole('timer')).not.toBeInTheDocument()
    // What was approved stays readable.
    expect(screen.getByRole('heading', { level: 1, name: SENTENCE })).toBeInTheDocument()
  })

  it('says that nothing was changed after a rejection, without asking for a code', async () => {
    decideReview.mockResolvedValue({
      approval_id: REVIEW.approval_id, project_id: REVIEW.project_id, action: REVIEW.action,
      action_title: REVIEW.action_title, argument_digest: REVIEW.argument_digest, status: 'rejected',
      expires_at: REVIEW.expires_at, seconds_left: 0,
    })
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    expect(await screen.findByText('Rejected. Nothing was changed.')).toBeInTheDocument()
    expect(decideReview).toHaveBeenCalledWith(REVIEW.approval_id, 'rejected', undefined)
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })

  it.each([
    ['expired', 'This request expired. Ask your assistant to send it again.'],
    ['executed', 'This change was made.'],
    ['consumed', 'Your assistant is making this change now.'],
    ['failed', 'Your assistant tried to make this change and it did not go through.'],
  ])('a request that is %s says so and offers no decision', async (status, sentence) => {
    getReview.mockResolvedValue({ ...REVIEW, status, seconds_left: 0, arguments: {}, changes: [] })
    renderPage()
    expect(await screen.findByText(sentence)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    expect(screen.queryByRole('timer')).not.toBeInTheDocument()
  })

  it('turns into the expired page when the server refuses a late decision', async () => {
    decideReview.mockRejectedValue({ response: { status: 410, data: { detail: { code: 'approval_expired', message: 'x' } } } })
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    expect(await screen.findByText('This request expired. Ask your assistant to send it again.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
  })

  it('shows the server\'s refusal of a wrong code and leaves the request open', async () => {
    decideReview.mockRejectedValue({
      response: { status: 422, data: { detail: { code: 'approval_factor_invalid', message: 'The code is wrong.' } } },
    })
    renderPage()
    await screen.findByRole('heading', { level: 1, name: SENTENCE })
    fireEvent.change(screen.getByRole('textbox', { name: 'Authenticator code' }), { target: { value: '000000' } })
    fireEvent.click(approve())
    expect(await screen.findByRole('alert')).toHaveTextContent('The code is wrong.')
    expect(approve()).toBeEnabled()
    expect(screen.getByRole('timer')).toBeInTheDocument()
  })

  it('clears the previous request and authenticator code when the URL changes', async () => {
    const next = {
      ...REVIEW,
      approval_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
      summary: 'Evaluate the release gate of release R1 in project Storefront',
    }
    let finishLoading!: (review: typeof next) => void
    getReview.mockResolvedValueOnce(REVIEW).mockReturnValueOnce(new Promise<typeof next>((resolve) => {
      finishLoading = resolve
    }))
    renderPage(next.approval_id)
    fireEvent.change(await screen.findByRole('textbox', { name: 'Authenticator code' }), {
      target: { value: '123456' },
    })

    fireEvent.click(screen.getByRole('link', { name: 'Next proposal' }))
    expect(screen.getByText('Loading the request…')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: SENTENCE })).not.toBeInTheDocument()

    await act(async () => { finishLoading(next) })
    expect(await screen.findByRole('heading', { name: next.summary })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Authenticator code' })).toHaveValue('')
    expect(approve()).toBeDisabled()
  })

  it('offers a retry when the request could not be loaded', async () => {
    getReview.mockRejectedValueOnce({ response: { status: 503 } })
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 503')
    expect(screen.getByRole('heading', { level: 1, name: 'Approve a request from your assistant' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(await screen.findByRole('heading', { name: SENTENCE })).toBeInTheDocument()
    expect(getReview).toHaveBeenCalledTimes(2)
  })

  it('shows the separate-session instruction when the proposer opens the review', async () => {
    getReview.mockRejectedValueOnce({
      response: {
        status: 403,
        data: { detail: { message: 'Review this action in a different signed-in browser session.' } },
      },
    })
    renderPage()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Review this action in a different signed-in browser session.',
    )
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })
})

describe('the countdown to the deadline', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers()
    // A browser clock that is hours off: the countdown must not depend on it.
    vi.setSystemTime(new Date('2026-12-13T03:00:00Z'))
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  const load = async (review: object) => {
    getReview.mockResolvedValue(review)
    renderPage()
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
  }
  const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

  it('counts down each second from the time the server says is left', async () => {
    await load({ ...REVIEW, seconds_left: 272 })
    expect(screen.getByRole('timer')).toHaveTextContent('Time left to approve: 4:32')
    await tick(1000)
    expect(screen.getByRole('timer')).toHaveTextContent('Time left to approve: 4:31')
    await tick(31_000)
    expect(screen.getByRole('timer')).toHaveTextContent('Time left to approve: 4:00')
    await tick(181_000)
    expect(screen.getByRole('timer')).toHaveTextContent('Time left to approve: 0:59')
  })

  it('states the limit the server gave, not a number of its own', async () => {
    await load({ ...REVIEW, seconds_left: 100, approve_window_seconds: 120 })
    expect(screen.getByRole('timer')).toHaveTextContent('Time left to approve: 1:40')
    expect(screen.getByRole('timer')).toHaveTextContent('A request can be approved for 2 minutes after the assistant sends it.')
    expect(document.body).not.toHaveTextContent('5 minutes')
  })

  it('becomes the expired page at zero, with the buttons gone', async () => {
    await load({ ...REVIEW, seconds_left: 3 })
    fireEvent.change(screen.getByRole('textbox', { name: 'Authenticator code' }), { target: { value: '123456' } })
    expect(approve()).toBeEnabled()
    await tick(2000)
    expect(screen.getByRole('timer')).toHaveTextContent('Time left to approve: 0:01')
    expect(screen.queryByText('This request expired. Ask your assistant to send it again.')).not.toBeInTheDocument()

    await tick(1000)
    expect(screen.getByText('This request expired. Ask your assistant to send it again.')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveAttribute('data-approval-outcome', 'expired')
    expect(screen.queryByRole('timer')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Authenticator code' })).not.toBeInTheDocument()
    expect(decideReview).not.toHaveBeenCalled()
  })
})
