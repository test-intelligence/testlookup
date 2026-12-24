/**
 * Run page › Tests when there is nothing to list: what the tab says for each
 * reason, and "Recover from buffer" for a live run whose rows never landed.
 * The real hooks run, so recovered rows appear only if the list is read again.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { api } from '@/services/api'
import { runsService } from '@/services/runsService'
import type { TestRun } from '@/types/runs'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import RunTestsTab from './RunTestsTab'

vi.mock('@/services/runsService', () => ({ runsService: { listTests: vi.fn(), attribution: vi.fn() } }))
vi.mock('@/services/api', () => ({ api: { post: vi.fn() } }))
vi.mock('@/pages/testCase/TestCaseBody', () => ({ default: ({ testId }: { testId: string }) => <p>{`body of ${testId}`}</p> }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const listTests = vi.mocked(runsService.listTests)
const ROWS = [{ id: 't1', test_name: 'pays by card', status: 'FAILED' }, { id: 't2', test_name: 'refunds', status: 'FAILED' }]
const LIVE = { id: 'r1', trigger_source: 'live_stream', total_tests: 6, passed_tests: 2, failed_tests: 1, skipped_tests: 1, broken_tests: 1, unknown_tests: 1 }
/** The rows the server has written for the run. */
let written: typeof ROWS

beforeEach(() => {
  vi.resetAllMocks()
  written = []
  listTests.mockImplementation(async () => ({ items: written, total: written.length, pages: 1 }) as never)
  vi.mocked(runsService.attribution).mockResolvedValue({ items: [], total: 0 } as never)
})
afterEach(() => {
  vi.useRealTimers()
  resetAppMutate()
})

/** The tab with the filter state its page keeps. */
function Host({ run }: { run: Partial<TestRun> }) {
  const [status, setStatus] = useState('')
  return (
    <RunTestsTab runId="r1" run={run as TestRun} statusFilter={status} suiteFilter="" page={1} onStatusFilter={setStatus} onSuiteFilter={vi.fn()} onPage={vi.fn()} />
  )
}
const show = (run: Partial<TestRun>) => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
    <SwrMutateBridge />
    <MemoryRouter initialEntries={['/runs/r1']}><Host run={run} /></MemoryRouter>
  </SWRConfig>,
)
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

describe('an empty list says why', () => {
  it.each([
    ['a live run counted but not written', LIVE,
      'This live run reported 6 tests (2 passed, 1 failed, 1 skipped, 1 broken, 1 unrecognised status), but per-test details aren\'t loaded yet.'],
    ['one test, only passes', { trigger_source: 'live_stream', total_tests: 1, passed_tests: 1, failed_tests: 0 },
      'This live run reported 1 test (1 passed, 0 failed), but per-test details aren\'t loaded yet.'],
    ['a live run just closed', { trigger_source: 'live_stream', total_tests: 0 },
      'Live test results are still being processed. This usually takes a few seconds after the session closes.'],
    ['an uploaded run', { trigger_source: 'upload', total_tests: 3 }, 'No test cases found for this run.'],
  ])('%s', async (_label, run, sentence) => {
    show(run)
    expect(await screen.findByText((_t, el) => el?.tagName === 'P' && el.textContent === sentence)).toBeInTheDocument()
    // Only the first kind has something to replay.
    expect(screen.queryAllByRole('button', { name: 'Recover from buffer' })).toHaveLength(run.trigger_source === 'live_stream' && run.total_tests ? 1 : 0)
  })

  it('a status chip with no rows names the filter; All brings the rows back', async () => {
    listTests.mockImplementation(async (_id, params) => ({ items: params?.status ? [] : ROWS, total: 2, pages: 1 }) as never)
    show(LIVE)
    await screen.findByText('pays by card')
    click('1 broken')
    expect(await screen.findByText('No test cases match the current filters (status: BROKEN).')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Recover from buffer' })).toBeNull()
    click('All 6')
    expect(await screen.findByText('pays by card')).toBeInTheDocument()
  })
})

describe('Recover from buffer', () => {
  it('replays this run’s events, says how many, and the rows appear without a reload', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.mocked(api.post).mockImplementation(async () => { written = ROWS; return { data: { queued: true, buffered_events: 12 } } })
    show(LIVE)
    await screen.findByRole('button', { name: 'Recover from buffer' })
    click('Recover from buffer')
    // One replay at a time.
    expect(screen.getByRole('button', { name: 'Replaying…' })).toBeDisabled()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Replaying 12 buffered events. Refreshing shortly…', expect.anything()))
    expect(vi.mocked(api.post).mock.calls).toEqual([['/api/v1/runs/r1/recover-live']])
    // The worker writes them after the answer; the list is read again 2.5 s later, before its own 5 s poll.
    expect(screen.queryByText('pays by card')).toBeNull()
    await act(async () => { await vi.advanceTimersByTimeAsync(2500) })
    expect(screen.getByText('pays by card')).toBeInTheDocument()
  })

  it.each([
    ['the server’s reason', Object.assign(new Error('422'), { response: { data: { detail: 'Run already has 3 test case rows — nothing to recover.' } } }), 'Run already has 3 test case rows — nothing to recover.'],
    ['the error’s own words', new Error('Network Error'), 'Network Error'],
  ])('a refusal says %s and can be tried again', async (_label, error, message) => {
    vi.mocked(api.post).mockRejectedValue(error)
    show(LIVE)
    await screen.findByRole('button', { name: 'Recover from buffer' })
    click('Recover from buffer')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
    expect(await screen.findByRole('button', { name: 'Recover from buffer' })).toBeEnabled()
    expect(toast.success).not.toHaveBeenCalled()
  })
})

it('an expanded test takes the row; after closing it the next one opens beside the list again', async () => {
  written = ROWS
  show(LIVE)
  const list = (await screen.findByText('pays by card')).closest('section')
  fireEvent.click(screen.getByText('pays by card'))
  click('Expand to full width')
  expect(list).not.toBeVisible()
  expect(screen.getByText('body of t1')).toBeVisible()
  click('Close panel')
  await waitFor(() => expect(list).toBeVisible())
  fireEvent.click(screen.getByText('refunds'))
  expect(await screen.findByText('body of t2')).toBeVisible()
  expect(list).toBeVisible()
})
