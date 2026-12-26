/** TM-5 X8: a release's test plan runs beside its verdict. They count only when the policy says so, and the panel says which. */
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReleaseManualRun, ReleaseManualRuns } from '@/types/releases'

const read = vi.hoisted(() => ({ data: undefined as ReleaseManualRuns | undefined, error: undefined as unknown, asked: [] as string[] }))
vi.mock('@/hooks/useReleaseManualRuns', () => ({ useReleaseManualRuns: (id: string) => { read.asked.push(id); return read } }))

import { RUN_ID, counts } from '@/test/planRunMocks'
import ManualRuns from './ManualRuns'
import { MANUAL_RUNS_ADVISORY, MANUAL_RUNS_BLOCKING, MANUAL_RUNS_MORE, MANUAL_RUNS_STALE, NO_MANUAL_RUNS, closedSince, manualRunText } from './manualRunsModel'

const run = (over: Partial<ReleaseManualRun> = {}): ReleaseManualRun => ({
  run_id: RUN_ID, name: 'Run 2', number: 2, state: 'closed', plan_id: 'plan-1', plan_name: 'Release regression', environment_name: 'Staging',
  closed_at: '2026-12-20T12:00:00Z', counts: counts({ not_run: 0, passed: 3 }), ...over,
})
const runs = (over: Partial<ReleaseManualRuns> = {}): ReleaseManualRuns => ({ enabled: true, blocking: false, truncated: false, runs: [run()], ...over })
const show = (decidedAt: string | null = '2026-12-19T09:00:00Z') => render(<MemoryRouter><ManualRuns releaseId="rel-1" decidedAt={decidedAt} /></MemoryRouter>)

beforeEach(() => Object.assign(read, { data: runs(), error: undefined, asked: [] }))

describe('ManualRuns', () => {
  it('names each run, links to it and says how it came out', () => {
    show()
    expect(read.asked).toContain('rel-1')
    expect(screen.getByRole('link', { name: 'Release regression, Run 2' })).toHaveAttribute('href', `/test-management?tab=plans&planRun=${RUN_ID}`)
    expect(screen.getByRole('listitem')).toHaveTextContent('Release regression, Run 2 (Staging, closed) 4 of 4 run: 3 passed, 1 failed')
    expect(screen.getByText(MANUAL_RUNS_ADVISORY)).toBeInTheDocument()
    expect(screen.queryByText(MANUAL_RUNS_STALE)).toBeNull()
    expect(screen.queryByText(MANUAL_RUNS_MORE)).toBeNull()
  })

  it('says when they count, and when one was closed after the verdict', () => {
    read.data = runs({ blocking: true, truncated: true })
    const { unmount } = show()
    expect(screen.getByText(MANUAL_RUNS_BLOCKING)).toBeInTheDocument()
    expect(screen.getByText(MANUAL_RUNS_STALE)).toBeInTheDocument()
    expect(screen.getByText(MANUAL_RUNS_MORE)).toBeInTheDocument()
    unmount()
    show('2026-12-21T09:00:00Z')
    expect(screen.queryByText(MANUAL_RUNS_STALE)).toBeNull()
  })

  it('draws nothing where test plan runs are off', () => {
    read.data = runs({ enabled: false, runs: [] })
    expect(show().container).toBeEmptyDOMElement()
  })

  it.each([
    [{ data: undefined }, 'Reading the test plan runs…'],
    [{ data: undefined, error: new Error('x') }, 'The test plan runs could not be loaded.'],
    [{ data: { enabled: true, blocking: true, truncated: false, runs: [] } }, NO_MANUAL_RUNS],
  ])('%j', (state, text) => {
    Object.assign(read, state)
    show()
    expect(screen.getByText(text)).toBeInTheDocument()
  })
})

describe('the words of a run', () => {
  it('leaves out what a run does not have', () => {
    expect(manualRunText(run({ state: 'open', environment_name: null, closed_at: null, counts: counts({ not_run: 4, passed: 0, failed: 0 }) }))).toBe('(open) 0 of 4 run')
  })

  it('only a closed run can be newer than the verdict, and only when there is one', () => {
    expect(closedSince([run()], null)).toBe(false)
    expect(closedSince([run({ closed_at: null })], '2026-12-19T09:00:00Z')).toBe(false)
    expect(closedSince([run({ closed_at: null }), run()], '2026-12-19T09:00:00Z')).toBe(true)
    // The same moment is not later.
    expect(closedSince([run()], '2026-12-20T12:00:00+00:00')).toBe(false)
  })
})
