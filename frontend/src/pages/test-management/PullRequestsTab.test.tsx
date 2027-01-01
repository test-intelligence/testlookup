import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import PullRequestsTab from './PullRequestsTab'

const correct = vi.hoisted(() => vi.fn())
const list = vi.hoisted(() => vi.fn())
const detail = vi.hoisted(() => vi.fn())
const generate = vi.hoisted(() => vi.fn())
const measures = vi.hoisted(() => vi.fn())
const access = vi.hoisted(() => ({ canViewSettings: false }))
const store = vi.hoisted(() => ({ projects: [{ id: 'second' }], setActiveProject: vi.fn() }))
vi.mock('@/store/projectStore', () => ({
  useProjectStore: (selector: (state: typeof store) => unknown) => selector(store),
}))
vi.mock('@/services/pullRequests', () => ({ pageSize: 20, pullRequests: { list, detail, generate, measures, correct } }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => access }))

const pr = {
  id: 'one', number: 4, title: 'Totals <b>visible</b>', author_login: null, repository: 'example/tools',
  state: 'draft', url: 'https://github.com/example/tools/pull/4', head_sha: 'c'.repeat(40), base_branch: 'main',
  snapshot_state: 'skipped', reason: 'draft', draft_count: 0, created_at: '2026-10-01T12:00:00Z',
}
const page = { items: [pr], total: 1 }
const full = { ...pr, snapshots: [], runs: [], more_runs: false, more_snapshots: false }

function mount(projectId: string | null = 'first', initial = '/') {
  const cache = new Map()
  const tree = (id: string | null) => (
    <MemoryRouter initialEntries={[initial]}>
      <SWRConfig value={{ provider: () => cache, shouldRetryOnError: false, dedupingInterval: 0 }}>
        <PullRequestsTab projectId={id} />
      </SWRConfig>
    </MemoryRouter>
  )
  const view = render(tree(projectId))
  return (id: string | null) => view.rerender(tree(id))
}

describe('Pull requests', () => {
  beforeEach(() => {
    list.mockReset().mockResolvedValue(page)
    detail.mockReset().mockResolvedValue(full)
    generate.mockReset()
    measures.mockReset()
    store.setActiveProject.mockReset()
    access.canViewSettings = false
  })

  it('presents a merge request and links to the configured GitLab instance', async () => {
    const item = { ...pr, provider: 'gitlab', url: 'https://git.example.test/example/tools/-/merge_requests/4' }
    list.mockResolvedValue({ git_provider: 'gitlab', items: [item], total: 1 })
    detail.mockResolvedValue({ ...full, ...item })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /!4 Totals/ }))
    expect(await screen.findByRole('link', { name: 'Open !4 on GitLab' })).toHaveAttribute('href', item.url)
    expect(screen.getByText(/mark this merge request ready/)).toBeInTheDocument()
    expect(screen.getByLabelText('Find a merge request')).toBeInTheDocument()
  })

  it('identifies unverified builds without linking to a host or offering generation', async () => {
    const item = { ...pr, provider: 'ci', state: 'open', snapshot_state: 'ready', reason: null }
    list.mockResolvedValue({ items: [item], total: 1 })
    detail.mockResolvedValue({ ...full, ...item, retry: { snapshot_id: 'old', revision: 1 } })
    mount()
    expect(await screen.findByText('Build report · Unverified')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /#4 Totals/ }))
    expect(await screen.findByText(/Reported by the build/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /GitHub/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Generate again' })).not.toBeInTheDocument()
  })

  it('waits for the project in a GitHub link before looking up the PR number', async () => {
    const switchTo = mount('first', '/test-management?tab=pull-requests&project=second&prNumber=4')
    expect(store.setActiveProject).toHaveBeenCalledWith({ id: 'second' })
    expect(list).not.toHaveBeenCalled()
    switchTo('second')
    await waitFor(() => expect(list).toHaveBeenCalledWith('second', '4', '', '', 1, ''))
    expect(screen.getByRole('searchbox')).toHaveValue('4')
  })

  it('does not resolve a GitHub link against another project if membership is missing', () => {
    mount('first', '/test-management?tab=pull-requests&project=private&prNumber=4')
    expect(screen.getByRole('alert')).toHaveTextContent('linked project is unavailable')
    expect(store.setActiveProject).not.toHaveBeenCalled()
    expect(list).not.toHaveBeenCalled()
  })

  it('keeps matched case titles as text and links each case, including similar drafts', async () => {
    detail.mockResolvedValue({
      ...full,
      snapshots: [{
        id: 'current', head_sha: pr.head_sha, created_at: pr.created_at, state: 'drafted', attempt: 1,
        duplicate_count: 2, duplicates: [{ id: 'match', title: '<img src=x> Verify totals' }],
        similar_cases: [{ draft: { id: 'new', title: 'New draft' }, existing: { id: 'other', title: 'Other case' } }],
      }],
    })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    expect(await screen.findByText('2 duplicates left out')).toBeVisible()
    expect(screen.getByRole('link', { name: '<img src=x> Verify totals' })).toHaveAttribute('href', '/test-management?case=match')
    expect(screen.getByRole('link', { name: 'New draft' })).toHaveAttribute('href', '/test-management?case=new')
    expect(screen.getByRole('link', { name: 'Other case' })).toHaveAttribute('href', '/test-management?case=other')
    expect(screen.getByText(/Similar case exists/)).toBeVisible()
    expect(document.querySelector('img[src=x]')).toBeNull()
  })

  it('shows the historical count when the duplicate target has been deleted', async () => {
    detail.mockResolvedValue({
      ...full, snapshots: [{ id: 's', head_sha: pr.head_sha, created_at: pr.created_at, state: 'no_tests', attempt: 2, duplicate_count: 1, duplicates: [] }],
    })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    expect(await screen.findByText('1 duplicate left out')).toBeVisible()
    expect(screen.getByText('Matching cases are no longer available.')).toBeVisible()
  })

  it('loads measures on demand and distinguishes unknown usage from a measured zero', async () => {
    access.canViewSettings = true
    const empty = {
      acceptance_percent: null, rejection_reasons: {}, median_review_seconds: null,
      unreviewed_prs: null, cost_usd: null, cost_basis: 'unknown',
    }
    measures.mockResolvedValueOnce(empty).mockResolvedValue({
      ...empty, acceptance_percent: 25, accepted: 1, rejected: 3, acceptance_limit: 50, below_limit: true,
      rejection_reasons: { 'too vague': 3 }, median_review_seconds: 1800, unreviewed_prs: 0,
      cost_usd: 0, cost_basis: 'reported',
    })
    mount()
    expect(measures).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Review measures' }))
    expect(await screen.findByText('Incomplete usage')).toBeVisible()
    expect(screen.getAllByText('No data')).toHaveLength(5)
    expect(screen.queryByRole('alert')).toBeNull()
    expect(measures).toHaveBeenCalledWith('first', 30)
    fireEvent.change(screen.getByLabelText('Period'), { target: { value: '7' } })
    expect(await screen.findByText('25%')).toBeVisible()
    expect(measures).toHaveBeenLastCalledWith('first', 7)
    expect(screen.getByText('30 min')).toBeVisible()
    expect(screen.getByText('$0.00')).toBeVisible()
    expect(screen.getByText('too vague ·')).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent('below the project target of 50%')
  })

  it('does not offer the lead measures panel to a regular member', () => {
    mount()
    expect(screen.queryByRole('button', { name: 'Review measures' })).toBeNull()
    expect(measures).not.toHaveBeenCalled()
  })

  it('asks for one project and never reads a cross-project list', () => {
    mount(null)
    expect(screen.getByText(/Choose a project/)).toBeVisible()
    expect(list).not.toHaveBeenCalled()
  })

  it.each([true, false])('explains setup and respects settings access (%s)', async (allowed) => {
    access.canViewSettings = allowed
    list.mockResolvedValue({ items: [], total: 0 })
    mount()
    expect(await screen.findByText(/Connect a repository in Admin → Integrations → GitHub and enable/)).toBeVisible()
    expect(Boolean(screen.queryByRole('link', { name: 'Open GitHub settings' }))).toBe(allowed)
  })

  it('treats PR text as text, explains a skip and only fetches history on expansion', async () => {
    mount()
    const title = await screen.findByRole('button', { name: '#4 Totals <b>visible</b>' })
    expect(title.querySelector('b')).toBeNull()
    expect(screen.getByText(/Waiting for the author/)).toBeVisible()
    expect(detail).not.toHaveBeenCalled()
    fireEvent.click(title)
    expect(await screen.findByRole('button', { name: 'Generate again' })).toBeDisabled()
    expect(detail).toHaveBeenCalledWith('first', 'one', 0, 0)
    expect(screen.getByRole('link', { name: 'Open #4 on GitHub' })).toHaveAttribute('rel', 'noopener noreferrer')
    fireEvent.click(title)
    expect(screen.queryByText('Test runs')).toBeNull()
  })

  it.each(['failed', 'skipped', 'drafted', 'no_tests'])('queues the displayed %s revision once', async (state) => {
    const retry = { snapshot_id: 'latest', revision: 8 }
    detail.mockResolvedValueOnce({ ...full, state: 'open', snapshot_state: state, retry })
      .mockResolvedValue({ ...full, state: 'open', snapshot_state: 'ready', retry: null })
    generate.mockResolvedValue({ attempt: 3 })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Generate again' }))
    expect(await screen.findByText('Attempt 3 queued.')).toBeVisible()
    expect(generate).toHaveBeenCalledTimes(1)
    expect(generate).toHaveBeenCalledWith('first', 'one', retry)
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Generate again' })).toBeNull())
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('does not resubmit or expose provider errors on a stale attempt', async () => {
    detail.mockResolvedValue({ ...full, state: 'open', snapshot_state: 'failed', retry: { snapshot_id: 's', revision: 8 } })
    generate.mockRejectedValue(new Error('private details'))
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Generate again' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Check the latest attempt')
    expect(screen.queryByText(/private details/)).toBeNull()
    expect(generate).toHaveBeenCalledTimes(1)
  })

  it('filters by hint and corrects only the head and label that were reviewed', async () => {
    const item = { ...full, can_correct: true, authorship: 'agent', authorship_reason: 'branch', authorship_description: 'Agent branch' }
    detail.mockResolvedValue(item)
    mount()
    fireEvent.change(screen.getByLabelText('Authorship'), { target: { value: 'agent' } })
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    expect(list).toHaveBeenLastCalledWith('first', '', '', '', 1, 'agent')
    expect(await screen.findByText(/Agent branch/)).toBeVisible()
    correct.mockRejectedValueOnce(new Error('stale'))
    fireEvent.change(screen.getByLabelText('Correct authorship'), { target: { value: 'person' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save label' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Refresh')
    expect(correct).toHaveBeenCalledWith('first', 'one', {
      head: pr.head_sha, previous: 'agent', previous_reason: 'branch', label: 'person',
    })
    detail.mockResolvedValue({ ...item, authorship: 'person', authorship_reason: 'manual', authorship_description: 'Reviewer correction' })
    fireEvent.click(screen.getByRole('button', { name: 'Save label' }))
    expect(await screen.findByText(/Reviewer correction/)).toBeVisible()
  })

  it('pages the list, returns to page one on filter changes and clears all filters', async () => {
    list.mockResolvedValue({ ...page, total: 42 })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('first', '', '', '', 2, ''))
    fireEvent.change(screen.getByLabelText('PR state'), { target: { value: 'open' } })
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('first', '', 'open', '', 1, ''))
    fireEvent.change(screen.getByLabelText('Drafting status'), { target: { value: 'failed' } })
    fireEvent.change(screen.getByLabelText('Find a pull request'), { target: { value: ' #8 ' } })
    list.mockResolvedValue({ items: [], total: 0 })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText(/No pull requests match/)).toBeVisible()
    expect(list).toHaveBeenLastCalledWith('first', '#8', 'open', 'failed', 1, '')
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('first', '', '', '', 1, ''))
  })

  it('does not retain detail or filters when changing projects', async () => {
    const switchTo = mount()
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    expect(await screen.findByText('Test runs')).toBeVisible()
    list.mockResolvedValue({ items: [], total: 0 })
    switchTo('second')
    expect(screen.queryByText(/Totals/)).toBeNull()
    expect(screen.queryByText('Test runs')).toBeNull()
    expect(await screen.findByText('No pull requests yet')).toBeVisible()
    expect(list).toHaveBeenLastCalledWith('second', '', '', '', 1, '')
  })

  it('separates loading failures from empty results and lets the user retry', async () => {
    list.mockRejectedValueOnce(new Error('private provider detail'))
    detail.mockRejectedValueOnce(new Error('private provider detail'))
    mount()
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load pull requests')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    fireEvent.click(await screen.findByRole('button', { name: /#4 Totals/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load pull request details')
    expect(screen.queryByText(/private provider/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Test runs')).toBeVisible()
  })
})
