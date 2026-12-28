import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PullRequestsTab from './PullRequestsTab'
import { reviewUrl } from './prReviewUrl'

const preview = vi.hoisted(() => vi.fn())
const actions = vi.hoisted(() => ({ setHidden: vi.fn(), acceptDraft: vi.fn(), rejectDraft: vi.fn(), acceptDrafts: vi.fn() }))
const edit = vi.hoisted(() => vi.fn())
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('@/services/testCaseEditingService', async (original) => ({
  ...await original<typeof import('@/services/testCaseEditingService')>(), testCaseEditingService: { getCaseFresh: edit },
}))
vi.mock('@/services/pullRequests', () => ({ pageSize: 20, pullRequests: { preview, ...actions } }))

const batch = 'b4f157d1-5a48-4692-9de0-32d80a399ac7'
const head = 'f'.repeat(40)
const excerpt = {
  id: 'a', scope: 'case', kind: 'removed', source: 'cart.ts', first_line: 8, last_line: 9,
  side: 'base', commit_sha: 'a'.repeat(40), excerpt: '<button>Run me</button>\nreturn 0',
  url: 'https://github.com/acme/demo/blob/abc/cart.ts#L8-L9',
}
const draft = {
  version: 1, status: 'draft', bulk_eligible: false,
  id: 'case1', title: '<img> Check cart', steps: [{ action: 'Click', expected_result: 'Shown' }],
  expected_result: 'Ready', priority: 'high', test_type: 'unit', severity: 'major',
  disposition: 'pending', observation: true, similar_id: 'tc1', similar_title: 'Cart total',
  evidence: [excerpt, { ...excerpt, id: 'b', kind: 'ticket', scope: 'behaviour', side: null, excerpt: 'Ticket text' }],
}
const data = {
  batch_id: batch, project_id: 'one', number: 7, title: 'Receipt fees', repository: 'acme/demo', state: 'open',
  head_sha: head, generated_at: '2026-01-01T12:15:00Z', attempt: 2, manifest_available: true,
  cases: [draft, { ...draft, id: 'case2', title: 'Older draft', disposition: 'rejected', evidence: [] }],
  omissions: [], omission_total: 0,
}
function mount(id = batch) {
  const cache = new Map()
  const tree = (projectId: string) => (
    <MemoryRouter initialEntries={[reviewUrl(id)]}>
      <SWRConfig value={{ provider: () => cache, shouldRetryOnError: false }}>
        <PullRequestsTab projectId={projectId} />
      </SWRConfig>
    </MemoryRouter>
  )
  const view = render(tree('one'))
  return () => view.rerender(tree('two'))
}

describe('Saved PR review', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    preview.mockResolvedValue(data)
  })

  const allowed = { ...data, can_decide: true, rejection_reasons: ['too vague', 'other'] }

  it('explains the project impact and re-reads the saved visibility decision', async () => {
    const item = { ...draft, disposition: 'accepted', hidden_from_agents: false }
    const lead = { ...allowed, can_manage_visibility: true }
    preview.mockResolvedValueOnce({ ...lead, cases: [item] })
      .mockResolvedValue({ ...lead, cases: [{ ...item, hidden_from_agents: true }] })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Hide from coding agents' }))
    expect(screen.getByText(/Agent keys across this project/)).toBeVisible()
    expect(actions.setHidden).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Hide case' }))
    expect(await screen.findByText(/Sandbox only/)).toBeVisible()
    expect(actions.setHidden).toHaveBeenCalledWith('one', item, true)
    expect(screen.getByRole('button', { name: 'Show to coding agents' })).toBeVisible()
  })

  it('keeps the older commit label on retained drafts and flags only changed accepted citations', async () => {
    preview.mockResolvedValue({
      ...data, older_commit: true, cases: [draft,
        { ...draft, id: 'unchanged', disposition: 'accepted' },
        { ...draft, id: 'changed', disposition: 'accepted', cited_lines_changed: true, status: 'needs_update' },
      ],
    })
    mount()
    expect(await screen.findByText('Based on an older commit')).toBeVisible()
    const picker = screen.getByLabelText('Drafts (3)')
    fireEvent.change(picker, { target: { value: 'unchanged' } })
    expect(screen.queryByText('Based on an older commit')).toBeNull()
    expect(screen.queryByText(/Cited lines changed/)).toBeNull()
    fireEvent.change(picker, { target: { value: 'changed' } })
    expect(screen.getByText('Needs update')).toBeVisible()
    expect(screen.getByText(/Cited lines changed/)).toBeVisible()
  })

  it('hides all write actions if the server only allows reading', async () => {
    mount()
    await screen.findByText('Awaiting decision')
    expect(screen.queryByRole('button', { name: /accept|reject|select drafts/i })).toBeNull()
  })

  it('requires a set reason, keeps the optional comment separate, then renders the saved disposition', async () => {
    preview.mockResolvedValueOnce(allowed).mockResolvedValue({
      ...allowed, cases: [{ ...draft, disposition: 'rejected', pr_rejection_reason: 'too vague' }],
    })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }))
    const confirm = screen.getByRole('button', { name: 'Confirm rejection' })
    fireEvent.change(screen.getByLabelText(/Comment/), { target: { value: 'Missing details' } })
    expect(confirm).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/Rejection reason/), { target: { value: 'too vague' } })
    fireEvent.click(confirm)
    expect(await screen.findByText('Rejected')).toBeVisible()
    expect(actions.rejectDraft).toHaveBeenCalledWith(batch, draft, 'too vague', 'Missing details', undefined)
    expect(screen.getByText('· too vague')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
  })

  it('offers only pending intent drafts with evidence, and does not preselect them', async () => {
    const eligible = { ...draft, id: 'case3', title: 'Tax amount', observation: false, bulk_eligible: true }
    preview.mockResolvedValue({ ...allowed, cases: [...data.cases, eligible, { ...eligible, id: 'case4', evidence: [] }] })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Select drafts' }))
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    expect(screen.getByRole('button', { name: /Accept selected/ })).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Tax amount' }))
    fireEvent.click(screen.getByText('Accept selected (1)'))
    await waitFor(() => expect(actions.acceptDrafts).toHaveBeenCalledWith(batch, [eligible]))
  })

  it('edits the fresh version with the full case editor and submits one atomic decision', async () => {
    preview.mockResolvedValueOnce(allowed).mockResolvedValue({ ...allowed, cases: [{ ...draft, disposition: 'accepted' }] })
    edit.mockResolvedValue({ ...draft, project_id: 'one', automation_status: 'not_automated', is_automated: false })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Edit and accept' }))
    fireEvent.change(await screen.findByRole('textbox', { name: 'Title' }), { target: { value: 'Reviewed title' } })
    fireEvent.change(screen.getByLabelText('Step 1 expected result'), { target: { value: 'Tax shown' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and accept' }))
    expect(await screen.findByText('Accepted')).toBeVisible()
    expect(actions.acceptDraft).toHaveBeenCalledWith(batch, draft, expect.objectContaining({
      title: 'Reviewed title', expected_version: 1,
      steps: [{ action: 'Click', expected_result: 'Tax shown', step_number: 1 }],
    }))
  })

  it('shows a single conflict, refreshes and never retries a decision', async () => {
    preview.mockResolvedValueOnce(allowed).mockResolvedValue({ ...allowed, cases: [{ ...draft, disposition: 'rejected' }] })
    actions.acceptDraft.mockRejectedValue({ response: { status: 409, data: { detail: {
      disposition: 'rejected', message: 'A reviewer already rejected this draft. Your decision was not saved.',
    } } } })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Accept' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already rejected')
    expect(await screen.findByText('Rejected')).toBeVisible()
    expect(actions.acceptDraft).toHaveBeenCalledTimes(1)
    expect(preview).toHaveBeenCalledTimes(2)
  })

  it('renders PR content as text and never shows an excerpt for another draft', async () => {
    mount()
    const evidence = await screen.findByRole('region', { name: 'Change evidence' })
    expect(within(evidence).getByText('<button>Run me</button>')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Run me' })).toBeNull()
    expect(within(evidence).getByRole('link')).toHaveAttribute('href', excerpt.url)
    expect(screen.getByRole('link', { name: 'Cart total' })).toHaveAttribute('href', '/test-management?tab=cases&case=tc1')
    const selected = () => within(evidence).getByRole('button', { pressed: true })
    expect(selected()).toHaveTextContent('Removed lines')
    fireEvent.click(within(evidence).getByRole('button', { name: /Ticket/ }))
    expect(selected()).toHaveTextContent('Ticket')
    expect(screen.getByText('Ticket text')).toBeVisible()
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'case2' } })
    expect(screen.getByText('Rejected')).toBeVisible()
    expect(screen.queryByText('Ticket text')).toBeNull()
    expect(preview).toHaveBeenCalledTimes(1)
  })

  it('discards cached content on project changes and refuses mismatched responses', async () => {
    const switchProject = mount()
    expect(await screen.findByText('Awaiting decision')).toBeVisible()
    switchProject()
    expect(screen.queryByText('Awaiting decision')).toBeNull()
    expect(await screen.findByRole('alert')).toHaveTextContent('selected project')
    expect(preview).toHaveBeenLastCalledWith('two', batch, 0)
  })

  it('does not make a request for an invalid batch parameter', () => {
    mount('../settings')
    expect(screen.getByRole('alert')).toBeVisible()
    expect(preview).not.toHaveBeenCalled()
  })

  it('offers reload on a failed read and shows a stored reason for no tests', async () => {
    preview.mockRejectedValueOnce(new Error('private')).mockResolvedValue({ ...data, cases: [], reason: 'Only comments changed.' })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Only comments changed.')).toBeVisible()
    expect(screen.queryByText('private')).toBeNull()
  })

  it('pages omissions and retains the selected case', async () => {
    const first = Array.from({ length: 25 }, (_, n) => ({ path: `dist/${n}.ts`, reason: 'generated' }))
    preview.mockResolvedValueOnce({ ...data, omissions: first, omission_total: 26 })
      .mockResolvedValue({ ...data, omissions: [{ path: 'lib.ts', reason: 'context limit' }], omission_total: 26 })
    mount()
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'case2' } })
    fireEvent.click(screen.getByText(/Files and excerpts/))
    fireEvent.click(screen.getByText('Next omissions'))
    await waitFor(() => expect(preview).toHaveBeenCalledWith('one', batch, 25))
    expect(await screen.findByText('lib.ts')).toBeVisible()
    expect(screen.getByText('Rejected')).toBeVisible()
  })
})
