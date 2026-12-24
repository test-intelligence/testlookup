/**
 * The duplicate review queue: filters, a detection run, and what dismissing or
 * merging does to the list. The real SWR hook runs, so the optimistic removal
 * and the re-read are both exercised.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import type { DuplicateCandidate } from '@/types/test-management'
import DuplicatesTab from './DuplicatesTab'

vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: {
    getDuplicateCandidates: vi.fn(), runDuplicateDetection: vi.fn(), dismissDuplicate: vi.fn(), mergeDuplicate: vi.fn(),
  },
}))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
const service = vi.mocked(testManagementService)

const pair = (id: string, over: Partial<DuplicateCandidate> = {}): DuplicateCandidate => ({
  id, project_id: 'project-1', band: 'strong', score: 0.945, method: 'structural', status: 'open', detected_at: '',
  reason: `reason ${id}`, component_scores: { step_overlap: 0.5 },
  case_a: { id: `${id}-a`, title: `${id} first`, suite_name: 'Login', status: 'active' },
  case_b: { id: `${id}-b`, title: `${id} second` }, ...over,
} as DuplicateCandidate)
const list = (...items: DuplicateCandidate[]) => ({ items, total: items.length, open_count: items.length })

const show = (projectId: string | null = 'project-1') => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
    <DuplicatesTab projectId={projectId} />
  </SWRConfig>,
)
const selectHolding = (option: string) => screen.getByRole('option', { name: option }).closest('select') as HTMLElement

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
  service.getDuplicateCandidates.mockResolvedValue(list(pair('p1'), pair('p2')))
})
afterEach(() => useAuthStore.setState({ user: null }))

describe('DuplicatesTab queue', () => {
  it('All projects: asks for one project and reads nothing', () => {
    show(null)
    expect(screen.getByText('Select a single project')).toBeInTheDocument()
    expect(service.getDuplicateCandidates).not.toHaveBeenCalled()
  })

  it('shows each pair with its 0-1 scores as percentages', async () => {
    show()
    const card = (await screen.findByText('reason p1')).closest('.rounded-xl') as HTMLElement
    expect(card).toHaveTextContent('95% match')
    expect(card).toHaveTextContent('step overlap50%')
    expect(card).toHaveTextContent('Structural')
    expect(screen.getByText(/2 open\./)).toBeInTheDocument()
  })

  it('the filters are sent to the server, and an empty answer is worded for the filter', async () => {
    show()
    await screen.findByText('reason p1')
    expect(service.getDuplicateCandidates).toHaveBeenLastCalledWith('project-1', { status: 'open', size: 200 })
    service.getDuplicateCandidates.mockResolvedValue(list())
    fireEvent.change(selectHolding('All bands'), { target: { value: 'exact' } })
    expect(await screen.findByText('No duplicate candidates')).toBeInTheDocument()
    fireEvent.change(selectHolding('Merged'), { target: { value: 'merged' } })
    expect(await screen.findByText('No merged candidates')).toBeInTheDocument()
    expect(service.getDuplicateCandidates).toHaveBeenLastCalledWith('project-1', { band: 'exact', status: 'merged', size: 200 })
  })

  it('dismissing a pair takes it off the list at once, before the re-read answers', async () => {
    service.dismissDuplicate.mockResolvedValue({} as never)
    show()
    await screen.findByText('reason p1')
    service.getDuplicateCandidates.mockReturnValue(new Promise(() => {}))
    const card = screen.getByText('reason p1').closest('.rounded-xl') as HTMLElement
    fireEvent.click(within(card).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(screen.queryByText('reason p1')).toBeNull())
    expect(service.dismissDuplicate).toHaveBeenCalledWith('project-1', 'p1')
    expect(screen.getByText('reason p2')).toBeInTheDocument()
    expect(screen.getByText(/1 open\./)).toBeInTheDocument()
  })

  it('a refused dismissal keeps the pair actionable', async () => {
    service.dismissDuplicate.mockRejectedValue(new Error('500'))
    service.getDuplicateCandidates.mockResolvedValue(list(pair('p1')))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to dismiss pair'))
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeEnabled()
    expect(screen.getByText('reason p1')).toBeInTheDocument()
  })

  it('merging keeps the case the lead picked, and a refusal leaves the pair open', async () => {
    service.mergeDuplicate.mockRejectedValue(new Error('409'))
    service.getDuplicateCandidates.mockResolvedValue(list(pair('p1')))
    show()
    fireEvent.change(await screen.findByRole('combobox', { name: 'Keep' }), { target: { value: 'p1-b' } })
    fireEvent.click(screen.getByRole('button', { name: 'Merge' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to merge pair'))
    expect(service.mergeDuplicate).toHaveBeenCalledWith('project-1', 'p1', {
      candidate_id: 'p1', keep_case_id: 'p1-b', deprecate_loser: true,
    })
    expect(screen.getByRole('button', { name: 'Merge' })).toBeEnabled()
  })

  it('a pair that is no longer open offers no actions', async () => {
    service.getDuplicateCandidates.mockResolvedValue(list(pair('p1', { status: 'dismissed' })))
    show()
    await screen.findByText('reason p1')
    expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Merge' })).toBeNull()
  })
})

describe('DuplicatesTab detection', () => {
  it('reports a sampled scan and its note, then shows what was found', async () => {
    service.getDuplicateCandidates.mockResolvedValue(list())
    service.runDuplicateDetection.mockResolvedValue({
      project_id: 'project-1', candidates_created: 3, candidates_total: 3, cases_scanned: 500, sampled: true, note: 'Semantic search is off',
    })
    show()
    await screen.findByText('No duplicate candidates')
    service.getDuplicateCandidates.mockResolvedValue(list(pair('found')))
    fireEvent.click(screen.getByRole('button', { name: 'Detect duplicates' }))
    expect(screen.getByRole('button', { name: 'Detecting…' })).toBeDisabled()
    expect(await screen.findByText('reason found')).toBeInTheDocument()
    expect(vi.mocked(toast.success).mock.calls[0][0]).toBe('Scanned 500 cases (sampled) — 3 new candidate(s)')
    expect(vi.mocked(toast).mock.calls[0][0]).toBe('Semantic search is off')
  })

  it('a failed scan says so and can be run again', async () => {
    service.runDuplicateDetection.mockRejectedValue(new Error('500'))
    show()
    await screen.findByText('reason p1')
    fireEvent.click(screen.getByRole('button', { name: 'Detect duplicates' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Detect duplicates' })).toBeEnabled())
    expect(toast.error).toHaveBeenCalledWith('Detection failed — please try again')
  })

  it('a failed read is not reported as an empty queue', async () => {
    service.getDuplicateCandidates.mockRejectedValue(new Error('503'))
    show()
    await vi.waitFor(() => expect(document.querySelector('.animate-spin')).toBeNull())
    expect(screen.queryByText('No duplicate candidates')).toBeNull()
    service.getDuplicateCandidates.mockResolvedValue(list(pair('p1')))
    fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('reason p1')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a queue that cannot be read again stays on the page', async () => {
    service.runDuplicateDetection.mockResolvedValue({ cases_scanned: 2, candidates_created: 0, sampled: false, note: null } as never)
    show()
    await screen.findByText('reason p1')
    service.getDuplicateCandidates.mockRejectedValue(new Error('503'))
    fireEvent.click(screen.getByRole('button', { name: 'Detect duplicates' }))
    await waitFor(() => expect(service.getDuplicateCandidates).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Detect duplicates' })).toBeEnabled())
    expect(screen.getByText('reason p1')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
