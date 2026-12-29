/**
 * TM-9 — the "Data from earlier versions" card through the REAL service, hook and SWR: only `services/http` is mocked,
 * so every request is asserted on its FULL path. What each row says before, during and after a backfill; "Bring in"
 * and "Compare now" post once and re-read until the worker's part shows, and no longer; a refusal is the server's
 * sentence; differences open in the row. REFRESH_INTERVALS.ACTIVE is 30 ms here.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { backfillRun, upgradeDone, upgradeWaiting, upgradeWithDifferences } from '@/test/dataUpgradeMocks'
import type { DataUpgrade, DataUpgradeName } from '@/types/dataUpgrade'

const http = vi.hoisted(() => ({ getData: vi.fn(), postData: vi.fn() }))
vi.mock('@/services/http', () => ({ getData: http.getData, postData: http.postData }))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: toast }))
vi.mock('@/config/refreshIntervals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/config/refreshIntervals')>()
  return { ...actual, REFRESH_INTERVALS: { ...actual.REFRESH_INTERVALS, ACTIVE: 30 } }
})

import DataUpgradeCard from './DataUpgradeCard'
import { UPGRADE_TEXT } from './dataUpgradeModel'

const LIST = '/api/v1/admin/maintenance/data-upgrades'
const QUIET = { suppressToast: true }
const AT = '2026-09-18T10:12:00Z'
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/** What the server answers from now on. */
let now: DataUpgrade[] = []

const reads = () => http.getData.mock.calls.length
const renderCard = () =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <DataUpgradeCard />
    </SWRConfig>,
  )
const row = (name: DataUpgradeName) => document.querySelector<HTMLElement>(`[data-upgrade-kind="${name}"]`) as HTMLElement
const change = (name: DataUpgradeName, more: Partial<DataUpgrade>) => {
  now = now.map((kind) => (kind.name === name ? { ...kind, ...more } : kind))
}
const refusal = (status: number, detail: unknown) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { isAxiosError: true, response: { status, data: { detail } } })

beforeEach(() => {
  now = upgradeWaiting()
  http.getData.mockReset().mockImplementation((url: string) =>
    url === LIST ? Promise.resolve(now) : Promise.reject(new Error(`unexpected GET ${url}`)))
  http.postData.mockReset().mockResolvedValue({ queued: true, task_id: 't1', task_name: 'x' })
  toast.success.mockReset()
  toast.error.mockReset()
})
afterEach(() => vi.useRealTimers())

describe('what it shows', () => {
  it('says for each kind what is left, right after an upgrade', async () => {
    renderCard()
    await screen.findByText('24 of 30 plans to bring in.')
    expect(row('test_plan_history')).toHaveTextContent('30 of 30 plans to bring in.')
    expect(row('test_strategy_history')).toHaveTextContent('6 of 6 strategies to bring in.')
    expect(row('requirements')).toHaveTextContent('226 of 226 links to bring in.')
    expect(screen.getAllByText('Not compared yet. The comparison runs every night.')).toHaveLength(4)
    expect(screen.getAllByRole('button', { name: /^Bring in: / })).toHaveLength(4)
  })

  it('says what was brought in and that nothing differs, and offers no more buttons', async () => {
    now = upgradeDone(AT)
    renderCard()
    await waitFor(() => expect(screen.getAllByText('Nothing left to bring in.')).toHaveLength(4))
    expect(row('test_plan_runs')).toHaveTextContent(/Brought in Sep 18, \d\d:12: 1,044 results, for 80 only the latest result is known\./)
    expect(row('test_strategy_history')).toHaveTextContent(/: 6 versions\./)
    expect(row('requirements')).toHaveTextContent(/Compared Sep 18, \d\d:12: no differences in 226 links\./)
    expect(screen.queryByRole('button', { name: /^Bring in/ })).toBeNull()
  })

  it('counts one of something in the singular', async () => {
    change('test_strategy_history', { total: 1, waiting: 1 })
    change('requirements', { waiting: 0, last_copy: backfillRun('c', 'requirements', AT, { written: 1 }) })
    renderCard()
    await screen.findByText('1 of 1 strategy to bring in.')
    expect(row('requirements')).toHaveTextContent(/: 1 link\./)
  })

  it('lists what a comparison found in the row, and hides it again', async () => {
    now = upgradeWithDifferences(AT)
    renderCard()
    const plans = await waitFor(() => { const found = row('test_plan_runs'); expect(found).toBeTruthy(); return found })
    expect(plans).toHaveTextContent(/: 3 differences\./)
    fireEvent.click(within(plans).getByRole('button', { name: 'Show differences' }))
    expect(within(plans).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Pay with a saved card: the plan shows passed, its run holds failed',
      'Without a name: the plan shows blocked, its run holds not run',
      '… and 1 more difference.',
    ])
    fireEvent.click(within(row('requirements')).getByRole('button', { name: 'Show differences' }))
    expect(row('requirements')).toHaveTextContent('Pay with a saved card: linked to PAY-1, recorded as PAY-2')
    expect(within(plans).queryByRole('listitem')).toBeNull()
    expect(within(row('test_strategy_history')).queryByRole('button')).toBeNull()
  })

  it('says that a backfill was cut off, and why one failed', async () => {
    change('test_plan_runs', { stopped: true })
    change('requirements', { last_copy: backfillRun('c', 'requirements', AT, { written: 0 }, { state: 'failed', error: 'Stopped by an error (TimeoutError). Run it again to go on.' }) })
    renderCard()
    await screen.findByText('Stopped before it was done. Bring in again to go on where it stopped.')
    expect(row('requirements')).toHaveTextContent('Stopped by an error (TimeoutError). Run it again to go on.')
    expect(within(row('requirements')).getByRole('button', { name: 'Bring in: Requirements' })).toBeEnabled()
  })

  it('says so when the list cannot be read', async () => {
    http.getData.mockRejectedValue(refusal(500, 'x'))
    renderCard()
    await screen.findByText(UPGRADE_TEXT.loadError)
    expect(screen.getByRole('button', { name: 'Compare now' })).toBeDisabled()
  })
})

describe('bring in', () => {
  it.each([
    ['test_plan_runs', 'Test plan results', 'backfill-test-plan-runs'],
    ['test_plan_history', 'Test plan history', 'backfill-test-plan-baselines'],
    ['test_strategy_history', 'Test strategy history', 'backfill-test-strategy-baselines'],
    ['requirements', 'Requirements', 'backfill-requirements'],
  ] as const)('%s: posts once, for real', async (_, title, path) => {
    renderCard()
    fireEvent.click(await screen.findByRole('button', { name: `Bring in: ${title}` }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Started.'))
    expect(http.postData.mock.calls).toEqual([[`/api/v1/admin/maintenance/${path}?dry_run=false`, {}, QUIET]])
  })

  it('reads again until the worker is done, then stops', async () => {
    renderCard()
    const button = await screen.findByRole('button', { name: 'Bring in: Requirements' })
    fireEvent.click(button)
    await waitFor(() => expect(button).toHaveTextContent('Working…'))
    expect(button).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Bring in: Test plan history' })).toBeDisabled()

    act(() => change('requirements', { running: true, last_copy: backfillRun('c', 'requirements', AT, {}, { state: 'running', finished_at: null }) }))
    await waitFor(() => expect(row('requirements')).toHaveTextContent('Working now.'))
    act(() => change('requirements', { running: false, waiting: 0, last_copy: backfillRun('c', 'requirements', AT, { written: 226 }) }))
    await waitFor(() => expect(row('requirements')).toHaveTextContent('Nothing left to bring in.'))

    await pause(60)
    const settled = reads()
    await pause(120)
    expect(reads()).toBe(settled)
  })

  it('shows the server’s sentence when the queue is down, and lets you try again', async () => {
    http.postData.mockRejectedValue(refusal(503, 'The task queue is unavailable, so the task was not queued.'))
    renderCard()
    const button = await screen.findByRole('button', { name: 'Bring in: Requirements' })
    fireEvent.click(button)
    await screen.findByText('The task queue is unavailable, so the task was not queued.')
    expect(screen.queryByText(/status code/)).toBeNull()
    expect(toast.error).not.toHaveBeenCalled()
    await waitFor(() => expect(button).toBeEnabled())
  })

  it('says so when the worker never starts', async () => {
    renderCard()
    const button = await screen.findByRole('button', { name: 'Bring in: Requirements' })
    vi.useFakeTimers({ shouldAdvanceTime: true })
    fireEvent.click(button)
    await waitFor(() => expect(button).toHaveTextContent('Working…'))
    await act(async () => { await vi.advanceTimersByTimeAsync(121_000) })
    expect(screen.getByText(UPGRADE_TEXT.notStarted)).toBeInTheDocument()
    expect(button).toBeEnabled()
  })
})

describe('compare now', () => {
  it('waits for all four answers', async () => {
    now = upgradeDone('2026-09-17T04:40:00Z')
    renderCard()
    const button = await screen.findByRole('button', { name: 'Compare now' })
    await waitFor(() => expect(button).toBeEnabled())
    fireEvent.click(button)
    await waitFor(() => expect(button).toHaveTextContent('Comparing…'))
    expect(http.postData.mock.calls).toEqual([[`${LIST}/check`, {}, QUIET]])

    const checked = (name: DataUpgradeName) => ({ last_check: backfillRun(`new-${name}`, name, AT, { checked: 5, drift: 0, sample: [] }) })
    act(() => change('test_plan_runs', checked('test_plan_runs')))
    await waitFor(() => expect(row('test_plan_runs')).toHaveTextContent('no differences in 5 plans.'))
    expect(button).toBeDisabled()                                       // three are still to come
    act(() => { for (const name of ['test_plan_history', 'test_strategy_history', 'requirements'] as const) change(name, checked(name)) })
    await waitFor(() => expect(button).toHaveTextContent('Compare now'))
    expect(button).toBeEnabled()
  })
})
