import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PullRequestsTab from './PullRequestsTab'
import { reviewUrl } from './prReviewUrl'

const preview = vi.hoisted(() => vi.fn())
vi.mock('@/services/pullRequests', () => ({ pageSize: 20, pullRequests: { preview } }))

const batch = 'b4f157d1-5a48-4692-9de0-32d80a399ac7'
const head = 'f'.repeat(40)
const excerpt = {
  id: 'a', scope: 'case', kind: 'removed', source: 'cart.ts', first_line: 8, last_line: 9,
  side: 'base', commit_sha: 'a'.repeat(40), excerpt: '<button>Run me</button>\nreturn 0',
  url: 'https://github.com/acme/demo/blob/abc/cart.ts#L8-L9',
}
const draft = {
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
  beforeEach(() => { preview.mockReset().mockResolvedValue(data) })

  it('renders PR content as text and never shows an excerpt for another draft', async () => {
    mount()
    const evidence = await screen.findByRole('region', { name: 'Change evidence' })
    expect(within(evidence).getByText('<button>Run me</button>')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Run me' })).toBeNull()
    expect(within(evidence).getByRole('link')).toHaveAttribute('href', excerpt.url)
    expect(screen.getByRole('link', { name: 'Cart total' })).toHaveAttribute('href', '/test-management?tab=cases&case=tc1')
    fireEvent.click(screen.getByRole('button', { name: /Ticket/ }))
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
