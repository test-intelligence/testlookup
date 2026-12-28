/**
 * TM-7: the Requirements section. When it asks the server nothing, what the
 * filters ask for, one requirement opened and changed, the grid, the retired
 * ones, the look-up, and what a person who may only read is offered.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { REQUIREMENT_ID, cell, item, lookup, matrix, record, run } from '@/test/requirementMocks'

const flags: Record<string, boolean | undefined> = {}
let writer = true
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureFlagStatus: (key: string) => flags[key] }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: (what: string) => writer && what === 'requirement.write' }) }))
vi.mock('@/hooks/useReleases', () => ({
  useReleases: () => ({ data: { items: [{ id: 'rel-1', name: 'Release 2.4', project_id: 'pr-1' }, { id: 'rel-9', name: 'Of another project', project_id: 'pr-2' }] } }),
}))
const useBaselines = vi.fn((project: string | null) => ({ data: project ? { items: [{ id: 'bl-1', name: 'Sign-off' }] } : undefined }))
vi.mock('@/hooks/useTestManagement', () => ({ useBaselines: (project: string | null) => useBaselines(project) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/requirementsService', () => ({
  requirementsService: {
    matrix: vi.fn(), list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), lookup: vi.fn(), setLookup: vi.fn(), lookUpNow: vi.fn(),
  },
}))

import toast from 'react-hot-toast'
import { requirementsService } from '@/services/requirementsService'
import RequirementsTab from './RequirementsTab'
import { NO_RECORD_TEXT, REQUIREMENTS_NEED_PROJECT, REQUIREMENTS_NONE_TITLE, REQUIREMENTS_OFF_TITLE, RETIRED_NONE } from './requirementMatrixModel'

const service = vi.mocked(requirementsService)
const refusal = (status: number, text: string) => Object.assign(new Error('x'), { isAxiosError: true, response: { status, data: { detail: text } } })
const SHOP = item('SHOP-41')
const FAILED = item('SHOP-42', {
  requirement_id: '9f700000-0000-4000-8000-000000000002', result: 'failed', linked_cases: 3, covering_cases: 2, result_counts: { passed: 1, failed: 1, blocked: 0, not_run: 0 },
  cases: [cell(2, 'Refund an order', { result: 'failed', run: run() }), cell(1, 'Pay with a saved card', { result: 'passed', run: run() }), cell(3, 'Sign in', { link_type: 'related' })],
})
const UNKNOWN = item('REQ-9', { requirement_id: null, title: null, source: null, sources: ['generation_batch'], coverage: 'no_link', result: 'not_covered', linked_cases: 0, covering_cases: 0, result_counts: { passed: 0, failed: 0, blocked: 0, not_run: 0 }, cases: [] })
const ALL = [SHOP, FAILED, UNKNOWN]

function Address() {
  return <output data-testid="address">{useLocation().search}</output>
}
function show(projectId: string | null = 'pr-1', path = '/test-management?tab=requirements') {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={[path]}><RequirementsTab projectId={projectId} /><Address /></MemoryRouter>
    </SWRConfig>,
  )
}
const asked = () => service.matrix.mock.calls[service.matrix.mock.calls.length - 1]?.[1]
const row = (key: string) => document.querySelector(`[data-requirement-row="${key}"]`) as HTMLElement

beforeEach(() => {
  vi.clearAllMocks()
  Object.assign(flags, { test_case_requirement_traceability: true, test_baselines: true })
  writer = true
  service.matrix.mockImplementation((_project, params) => Promise.resolve(
    params?.key ? matrix(ALL.filter((one) => one.normalized_key === params.key)) : matrix(ALL),
  ))
  service.get.mockResolvedValue(record())
  service.lookup.mockResolvedValue(lookup())
  service.list.mockResolvedValue({ items: [], total: 0, page: 1, size: 25, pages: 1 })
})

describe('RequirementsTab', () => {
  it('asks for a project, and says when requirements are off, without a request', () => {
    const { unmount } = show(null)
    expect(screen.getByText(REQUIREMENTS_NEED_PROJECT)).toBeInTheDocument()
    unmount()
    flags.test_case_requirement_traceability = false
    const off = show()
    expect(screen.getByText(REQUIREMENTS_OFF_TITLE)).toBeInTheDocument()
    off.unmount()
    flags.test_case_requirement_traceability = undefined
    show()
    expect(screen.queryByText(REQUIREMENTS_OFF_TITLE), 'not known yet is not off').toBeNull()
    expect(service.matrix).not.toHaveBeenCalled()
    expect(service.lookup).not.toHaveBeenCalled()
  })

  it('lists each requirement with its coverage, its result and where the result is from', async () => {
    show()
    expect(await screen.findByText('Title of SHOP-41')).toBeInTheDocument()
    expect(within(row('SHOP-41')).getByText('Covered')).toBeInTheDocument()
    expect(within(row('SHOP-41')).getByText('Verified')).toBeInTheDocument()
    expect(within(row('SHOP-41')).getByText('Release regression 2, Staging')).toBeInTheDocument()
    expect(within(row('SHOP-41')).getByText(/^Release 2\.4 · /)).toBeInTheDocument()
    expect(within(row('SHOP-42')).getByText('3 (1 related)')).toBeInTheDocument()
    expect(within(row('SHOP-42')).getByText('1 failed, 1 passed')).toBeInTheDocument()
    expect(within(row('REQ-9')).getByText('No test case')).toBeInTheDocument()
    expect(screen.getByText('From 3 closed test plan runs.')).toBeInTheDocument()
  })

  it('shows only the coverage while test plan runs are off', async () => {
    service.matrix.mockResolvedValue(matrix([{ ...SHOP, result: null, result_counts: null, cases: [cell(1, 'Pay')] }], {
      results: { measured: false, reason: 'Test plan runs are off for this project, so only the links are counted.' },
      summary: { requirements: 1, coverage: { no_link: 0, related_only: 0, partly_verified: 0, verified: 1 }, result: null },
    }))
    show()
    expect(await screen.findByText('Test plan runs are off for this project, so only the links are counted.')).toBeInTheDocument()
    expect(screen.queryByText('Last result in')).toBeNull()
    expect(document.querySelector('[data-requirement-result]')).toBeNull()
    expect(within(row('SHOP-41')).getByText('Covered')).toBeInTheDocument()
  })

  it('asks for a release, a baseline, a coverage, a result and a search, and starts at page one', async () => {
    service.matrix.mockImplementation(() => Promise.resolve(matrix(ALL, { total: 60, pages: 3 })))
    show()
    await screen.findByText('Title of SHOP-41')
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(asked()).toMatchObject({ page: 2 }))
    const releases = screen.getByLabelText('Release')
    expect(within(releases).queryByText('Of another project')).toBeNull()
    fireEvent.change(releases, { target: { value: 'rel-1' } })
    await waitFor(() => expect(asked()).toMatchObject({ page: 1, release_id: 'rel-1' }))
    fireEvent.change(screen.getByLabelText('Test cases of'), { target: { value: 'bl-1' } })
    fireEvent.change(screen.getByLabelText('Coverage'), { target: { value: 'related_only' } })
    fireEvent.click(document.querySelector('[data-requirement-result="failed"]') as HTMLElement)
    fireEvent.change(screen.getByLabelText('Search requirements'), { target: { value: ' refund ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(asked()).toEqual({ release_id: 'rel-1', baseline_id: 'bl-1', coverage: 'related_only', result: 'failed', q: 'refund', page: 1, size: 25 }))
  })

  it('offers no baseline where they are off, and asks for none', async () => {
    flags.test_baselines = false
    show()
    await screen.findByText('Title of SHOP-41')
    expect(screen.queryByLabelText('Test cases of')).toBeNull()
    expect(useBaselines).toHaveBeenLastCalledWith(null)
  })

  it('opens one with its description and test cases, at an address of its own', async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'SHOP-42' }))
    expect(await screen.findByText('A returning customer can pay.')).toBeInTheDocument()
    expect(screen.getByTestId('address')).toHaveTextContent('?tab=requirements&req=SHOP-42')
    const cases = document.querySelectorAll('[data-requirement-case]')
    expect(cases).toHaveLength(3)
    expect(within(cases[0] as HTMLElement).getByRole('link', { name: 'Release regression 2, Staging' })).toHaveAttribute('href', `/test-management?tab=plans&planRun=${run().id}`)
    fireEvent.click(screen.getByRole('button', { name: 'All requirements' }))
    expect(await screen.findByText('Title of SHOP-41')).toBeInTheDocument()
  })

  it('says when an address names no requirement', async () => {
    show('pr-1', '/test-management?tab=requirements&req=GONE-1')
    expect(await screen.findByText(/GONE-1 is not a requirement of this project, or it is retired\./)).toBeInTheDocument()
  })

  it('adds one, and shows a refusal in the form', async () => {
    service.create.mockRejectedValueOnce(refusal(409, 'SHOP-41 is already a requirement of this project.')).mockResolvedValueOnce(record({ key: 'SHOP-42', normalized_key: 'SHOP-42' }))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Add requirement' }))
    const save = screen.getByRole('button', { name: 'Add requirement' })
    expect(save).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Key *'), { target: { value: ' SHOP-41 ' } })
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: 'ftp://x' } })
    fireEvent.click(save)
    expect(screen.getByRole('alert')).toHaveTextContent('The link must be a web address')
    expect(service.create).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: 'https://tracker.example/SHOP-41' } })
    fireEvent.click(save)
    expect(await screen.findByText('SHOP-41 is already a requirement of this project.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Key *'), { target: { value: 'SHOP-42' } })
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Refunds' } })
    fireEvent.click(save)
    await waitFor(() => expect(service.create).toHaveBeenLastCalledWith({ project_id: 'pr-1', key: 'SHOP-42', title: 'Refunds', description: null, external_url: 'https://tracker.example/SHOP-41' }))
    expect(await screen.findByText('Refund an order')).toBeInTheDocument()
  })

  it('edits without the key, and empties what was cleared', async () => {
    service.update.mockResolvedValue(record())
    show('pr-1', '/test-management?tab=requirements&req=SHOP-41')
    await screen.findByText('A returning customer can pay.')
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(screen.getByLabelText('Key *')).toHaveAttribute('readonly')
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.update).toHaveBeenCalledWith(REQUIREMENT_ID, { title: 'Title of SHOP-41', description: null, external_url: null }))
  })

  it('retires one after asking, and offers Delete only where no test case links it', async () => {
    service.update.mockResolvedValue(record({ status: 'retired' }))
    show('pr-1', '/test-management?tab=requirements&req=SHOP-41')
    fireEvent.click(await screen.findByRole('button', { name: 'Retire' }))
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
    expect(service.update).not.toHaveBeenCalled()
    fireEvent.click(document.querySelector('[data-inline-confirm-action]') as HTMLElement)
    await waitFor(() => expect(service.update).toHaveBeenCalledWith(REQUIREMENT_ID, { status: 'retired' }))
    await waitFor(() => expect(screen.getByTestId('address')).toHaveTextContent('?tab=requirements'))
    expect(await screen.findByText('Title of SHOP-42')).toBeInTheDocument()
  })

  it('gives a key nobody added its details', async () => {
    service.create.mockResolvedValue(record({ key: 'REQ-9', normalized_key: 'REQ-9' }))
    show('pr-1', '/test-management?tab=requirements&req=REQ-9')
    expect(await screen.findByText(NO_RECORD_TEXT)).toBeInTheDocument()
    expect(screen.getByText('an AI generation')).toBeInTheDocument()
    expect(screen.getAllByText('REQ-9'), 'a key without a title is said once').toHaveLength(1)
    expect(service.get).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Add details' }))
    expect(screen.getByLabelText('Key *')).toHaveValue('REQ-9')
    fireEvent.click(screen.getByRole('button', { name: 'Add requirement' }))
    await waitFor(() => expect(service.create).toHaveBeenCalledWith(expect.objectContaining({ key: 'REQ-9' })))
  })

  it('draws the grid: a mark where a test case is linked, nothing where it is not', async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Grid' }))
    const grid = document.querySelector('[data-requirement-grid]') as HTMLElement
    const marks = (key: string) => [...(grid.querySelector(`[data-grid-row="${key}"]`) as HTMLElement).querySelectorAll('[data-grid-mark]')].map((one) => one.getAttribute('data-grid-mark'))
    expect(marks('SHOP-41')).toEqual(['passed'])
    expect(marks('SHOP-42')).toEqual(['passed', 'failed', 'related'])
    expect(marks('REQ-9')).toEqual([])
    fireEvent.click(within(grid).getByText('Refund an order'))
    expect(screen.getByTestId('address')).toHaveTextContent(`?tab=cases&case=${cell(2, '').test_case_id}`)
  })

  it('restores and deletes a retired one', async () => {
    const retired = { id: 'q-1', key: 'OLD-1', normalized_key: 'OLD-1', title: 'Fax the receipt', status: 'retired' as const, linked_cases: 0, updated_at: '2026-12-01T10:00:00Z' }
    service.list.mockResolvedValue({ items: [retired, { ...retired, id: 'q-2', key: 'OLD-2', normalized_key: 'OLD-2', linked_cases: 2 }], total: 2, page: 1, size: 25, pages: 1 })
    service.update.mockResolvedValue(record())
    service.remove.mockRejectedValue(refusal(409, '1 test case link OLD-1.'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Retired' }))
    await screen.findByText('Fax the receipt', { exact: false, selector: '[data-retired-requirement="OLD-1"] span' })
    expect(service.list).toHaveBeenCalledWith('pr-1', { status: 'retired', page: 1, size: 25 })
    expect(screen.getAllByRole('button', { name: 'Delete' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(document.querySelector('[data-inline-confirm-action]') as HTMLElement)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('1 test case link OLD-1.'))
    fireEvent.click(screen.getAllByRole('button', { name: 'Restore' })[1])
    await waitFor(() => expect(service.update).toHaveBeenCalledWith('q-2', { status: 'active' }))
  })

  it('chooses where keys are looked up, says why the others cannot be, and waits for the first answer', async () => {
    service.setLookup.mockImplementation(() => {
      service.lookup.mockResolvedValue(lookup({ tracker: 'jira' }))
      return Promise.resolve(lookup({ tracker: 'jira' }))
    })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Look up in a tracker' }))
    expect(screen.getByLabelText(/^GitHub/)).toBeDisabled()
    expect(screen.getByText('This project has no GitHub connection that is switched on.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    fireEvent.click(screen.getByLabelText('Jira'))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.setLookup).toHaveBeenCalledWith('pr-1', 'jira'))
    expect(await screen.findByText('Looking up titles and status…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Look up now' })).toBeDisabled()
  })

  it('looks up again on request, and says why it could not', async () => {
    service.lookup.mockResolvedValue(lookup({ tracker: 'jira', checked_at: '2026-12-20T10:00:00Z', looked_up: 2 }))
    service.lookUpNow.mockRejectedValueOnce(refusal(409, 'Jira is not connected.')).mockResolvedValueOnce({ queued: true })
    show()
    expect(await screen.findByText(/^Titles and status come from Jira: 2 found, last checked/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Look up now' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Jira is not connected.'))
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      fireEvent.click(screen.getByRole('button', { name: 'Look up now' }))
      expect(await screen.findByText('Looking up titles and status…')).toBeInTheDocument()
      const before = service.matrix.mock.calls.length
      service.lookup.mockResolvedValue(lookup({ tracker: 'jira', checked_at: '2026-12-20T10:05:00Z', looked_up: 3 }))
      await act(() => vi.advanceTimersByTimeAsync(5000))
      expect(await screen.findByText(/^Titles and status come from Jira: 3 found/)).toBeInTheDocument()
      expect(service.matrix.mock.calls.length, 'the new titles are read').toBeGreaterThan(before)
    } finally {
      vi.useRealTimers()
    }
  })

  it('offers a reader nothing that changes anything', async () => {
    writer = false
    const { unmount } = show()
    await screen.findByText('Title of SHOP-41')
    await waitFor(() => expect(service.lookup).toHaveBeenCalled())
    expect(screen.queryByRole('button', { name: 'Add requirement' })).toBeNull()
    expect(document.querySelector('[data-requirement-lookup]'), 'off, there is nothing to say').toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Retired' }))
    expect(await screen.findByText(RETIRED_NONE)).toBeInTheDocument()
    unmount()
    show('pr-1', '/test-management?tab=requirements&req=SHOP-41')
    await screen.findByText('A returning customer can pay.')
    for (const name of ['Edit', 'Retire', 'Delete']) expect(screen.queryByRole('button', { name })).toBeNull()
  })

  it('invites to add the first one', async () => {
    service.matrix.mockResolvedValue(matrix([]))
    show()
    expect(await screen.findByText(REQUIREMENTS_NONE_TITLE)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add requirement' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retired' })).toBeInTheDocument()
  })
})
