import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import PullRequestsTab from './PullRequestsTab'

const list = vi.hoisted(() => vi.fn())
const detail = vi.hoisted(() => vi.fn())
const access = vi.hoisted(() => ({ canViewSettings: false }))
vi.mock('@/services/pullRequests', () => ({ pageSize: 20, pullRequests: { list, detail } }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => access }))

const pr = {
  id: 'one', number: 4, title: 'Totals <b>visible</b>', author_login: null, repository: 'example/tools',
  state: 'draft', url: 'https://github.com/example/tools/pull/4', head_sha: 'c'.repeat(40), base_branch: 'main',
  snapshot_state: 'skipped', reason: 'draft', draft_count: 0, created_at: '2026-10-01T12:00:00Z',
}
const page = { items: [pr], total: 1 }
const full = { ...pr, snapshots: [], runs: [], more_runs: false, more_snapshots: false }

function mount(projectId: string | null = 'first') {
  const cache = new Map()
  const tree = (id: string | null) => (
    <MemoryRouter>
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
    access.canViewSettings = false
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
    expect(await screen.findByText(/Connect a repository in Settings/)).toBeVisible()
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

  it('pages the list, returns to page one on filter changes and clears all filters', async () => {
    list.mockResolvedValue({ ...page, total: 42 })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('first', '', '', '', 2))
    fireEvent.change(screen.getByLabelText('PR state'), { target: { value: 'open' } })
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('first', '', 'open', '', 1))
    fireEvent.change(screen.getByLabelText('Drafting status'), { target: { value: 'failed' } })
    fireEvent.change(screen.getByLabelText('Find a pull request'), { target: { value: ' #8 ' } })
    list.mockResolvedValue({ items: [], total: 0 })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText(/No pull requests match/)).toBeVisible()
    expect(list).toHaveBeenLastCalledWith('first', '#8', 'open', 'failed', 1)
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('first', '', '', '', 1))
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
    expect(list).toHaveBeenLastCalledWith('second', '', '', '', 1)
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
