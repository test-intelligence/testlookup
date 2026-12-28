import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const getReview = vi.hoisted(() => vi.fn())
const decideReview = vi.hoisted(() => vi.fn())

vi.mock('@/services/mcpWriteApprovalService', () => ({
  getMcpWriteApproval: (id: string) => getReview(id),
  decideMcpWriteApproval: (id: string, decision: string, code?: string) => decideReview(id, decision, code),
}))

import McpWriteApprovalPage from './McpWriteApprovalPage'

const REVIEW = {
  approval_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  project_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  action: 'report.share',
  action_title: 'Create public report link',
  argument_digest: 'd'.repeat(64),
  status: 'pending' as const,
  expires_at: '2026-12-13T12:05:00Z',
  arguments: { run_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', expiry_days: 7, layout: 'engineering' },
}

function renderPage(nextApprovalId?: string) {
  return render(
    <MemoryRouter initialEntries={[`/mcp-approvals/${REVIEW.approval_id}`]}>
      {nextApprovalId ? <Link to={`/mcp-approvals/${nextApprovalId}`}>Next proposal</Link> : null}
      <Routes><Route path="/mcp-approvals/:approvalId" element={<McpWriteApprovalPage />} /></Routes>
    </MemoryRouter>,
  )
}

describe('MCP write approval review', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getReview.mockResolvedValue(REVIEW)
    decideReview.mockResolvedValue({ ...REVIEW, status: 'approved' })
  })

  it('shows exact canonical data before an explicit decision', async () => {
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Create public report link' })).toBeInTheDocument()
    const argumentsView = document.querySelector('[data-approval-arguments]')
    expect(argumentsView).toHaveTextContent('cccccccc-cccc-4ccc-8ccc-cccccccccccc')
    expect(argumentsView).toHaveTextContent('engineering')
    expect(screen.getByText(REVIEW.argument_digest)).toBeInTheDocument()
    expect(decideReview).not.toHaveBeenCalled()
  })

  it('names the target in words and shows the values an edit replaces until it is decided', async () => {
    getReview.mockResolvedValue({
      ...REVIEW,
      action: 'case.update',
      action_title: 'Edit test case',
      arguments: { case_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', expected_version: 3, title: 'New title' },
      target: 'TC-CCCCCC Old title (version 3, approved)',
      current: { title: 'Old title' },
    })
    renderPage()
    expect(await screen.findByText('TC-CCCCCC Old title (version 3, approved)')).toBeInTheDocument()
    expect(document.querySelector('[data-approval-current]')).toHaveTextContent('{ "title": "Old title" }')
    expect(document.querySelector('[data-approval-arguments]')).toHaveTextContent('"title": "New title"')

    fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
    expect(await screen.findByText(/cannot be decided again/)).toBeInTheDocument()
    expect(document.querySelector('[data-approval-current]')).toBeNull()
  })

  it('leaves the target and the current values out when the action has none', async () => {
    getReview.mockResolvedValue({ ...REVIEW, target: null, current: null })
    renderPage()
    await screen.findByRole('heading', { name: 'Create public report link' })
    expect(screen.queryByText('Target')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Current values' })).not.toBeInTheDocument()
  })

  it('requires and sends fresh MFA proof with approval', async () => {
    renderPage()
    const approve = await screen.findByRole('button', { name: 'Approve this exact action' })
    expect(approve).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox', { name: 'Authenticator code' }), {
      target: { value: '123456' },
    })
    fireEvent.click(approve)
    await waitFor(() => expect(decideReview).toHaveBeenCalledWith(
      REVIEW.approval_id, 'approved', '123456',
    ))
    expect(await screen.findByText('This proposal is approved and cannot be decided again.')).toBeInTheDocument()
  })

  it('clears the previous proposal and authenticator code when the URL changes', async () => {
    const next = {
      ...REVIEW,
      approval_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
      action_title: 'Evaluate release gate',
      arguments: { release_id: 'ffffffff-ffff-4fff-8fff-ffffffffffff' },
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
    expect(screen.getByText('Loading MCP action review…')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: REVIEW.action_title })).not.toBeInTheDocument()

    finishLoading(next)
    expect(await screen.findByRole('heading', { name: next.action_title })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Authenticator code' })).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Approve this exact action' })).toBeDisabled()
  })

  it('offers a retry when the proposal could not be loaded', async () => {
    getReview.mockRejectedValueOnce({ response: { status: 503 } })
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 503')
    expect(screen.queryByRole('button', { name: 'Approve this exact action' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(await screen.findByRole('heading', { name: REVIEW.action_title })).toBeInTheDocument()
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
