/**
 * E7.5: every /agents pipeline card shows one of exactly four statuses.
 *
 * The API returns six internal states (pending, running, retry_wait,
 * completed, passed, failed). Before E7.5 the card printed
 * `pipeline.status.toUpperCase()`, so users saw RETRY_WAIT and PENDING. The
 * chip now renders the public projection, prefers the server's
 * `public_status`, and falls back to projecting `status` for a payload that
 * predates it (a cached SWR response is exactly that).
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AgentStatusPage from './AgentStatusPage'
import { expectNoStoredValues } from '@/test/storedValues'

const { mockProjectState } = vi.hoisted(() => ({
  mockProjectState: {
    activeProjectId: 'proj-1',
    activeProject: { id: 'proj-1', name: 'Project One' },
  },
}))

vi.mock('@/hooks/useAgentRuns', () => ({
  usePipelines: vi.fn(),
  usePipelineStages: vi.fn(),
  usePipelineTimeline: vi.fn(),
  useRunSummary: vi.fn(),
  useActiveLiveRuns: vi.fn(),
}))
vi.mock('@/hooks/useAIConfig', () => ({
  useAIConfig: vi.fn(() => ({ data: { analysis_mode: 'auto', deep_investigation_enabled: true } })),
}))
vi.mock('@/hooks/useRuns', () => ({
  useRuns: vi.fn(() => ({ data: { items: [] }, isLoading: false })),
}))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: vi.fn(() => ({ isQaEngineer: false })),
}))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: Object.assign(
    (selector: (state: typeof mockProjectState) => unknown) => selector(mockProjectState),
    { subscribe: () => () => {} },
  ),
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

// Issue 998: the four public statuses in words (`content/labels.ts`), never the stored spelling.
const LABELS = ['In progress', 'Done, needs review', 'Failed', 'Done']

function pipeline(i: number, fields: Record<string, unknown>) {
  return {
    id: `pipe-${i}`,
    test_run_id: `run-${i}`,
    workflow_type: 'offline',
    started_at: '2026-09-12T10:00:00Z',
    completed_at: null,
    error: null,
    created_at: `2026-09-12T10:0${i}:00Z`,
    execution_metadata: {},
    provenance_metadata: null,
    build_number: `b-${i}`,
    run_seq: i + 1,
    suite_name: null,
    ...fields,
  }
}

async function renderWith(pipelines: unknown[]) {
  const { useActiveLiveRuns, usePipelineStages, usePipelineTimeline, usePipelines, useRunSummary } =
    await import('@/hooks/useAgentRuns')
  ;(useActiveLiveRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: [] })
  ;(usePipelines as ReturnType<typeof vi.fn>).mockReturnValue({ data: pipelines, isLoading: false })
  ;(usePipelineStages as ReturnType<typeof vi.fn>).mockReturnValue({ data: [], isLoading: false })
  ;(usePipelineTimeline as ReturnType<typeof vi.fn>).mockReturnValue({ data: undefined, isLoading: false })
  ;(useRunSummary as ReturnType<typeof vi.fn>).mockReturnValue({ data: undefined, isLoading: false, error: undefined })
  render(
    <MemoryRouter initialEntries={['/agents']}>
      <Routes>
        <Route path="/agents" element={<AgentStatusPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('AgentStatusPage — four-value status chips (E7.5)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('never shows an internal status, with or without public_status on the payload', async () => {
    const internal = ['pending', 'running', 'retry_wait', 'completed', 'passed', 'failed']
    await renderWith([
      // server-projected
      ...internal.map((status, i) => pipeline(i, { status, public_status: {
        pending: 'in_progress', running: 'in_progress', retry_wait: 'in_progress',
        completed: 'completed', passed: 'passed', failed: 'failed',
      }[status] })),
      // legacy payloads with no public_status: the client must project them
      ...internal.map((status, i) => pipeline(i + 6, { status })),
    ])

    const chips = await screen.findAllByTestId('pipeline-status-chip')
    expect(chips).toHaveLength(12)
    for (const chip of chips) {
      expect(LABELS, `chip text "${chip.textContent}"`).toContain(chip.textContent)
    }
    const texts = chips.map(c => c.textContent)
    expect(texts.filter(t => t === 'In progress')).toHaveLength(6)
    for (const stored of ['RETRY_WAIT', 'PENDING', 'RUNNING', 'COMPLETED', 'PASSED', 'IN PROGRESS', 'retry_wait', 'in_progress']) {
      expect(texts).not.toContain(stored)
    }
  })

  // Issue 998's acceptance check on this page: every internal status, each workflow, a run with gaps and a
  // failed one, and no stored value in the rows.
  it('prints no stored value in the list of runs', async () => {
    const internal = ['pending', 'running', 'retry_wait', 'completed', 'passed', 'failed']
    await renderWith([
      ...internal.map((status, i) => pipeline(i, { status, workflow_type: ['offline', 'deep', 'live'][i % 3] })),
      pipeline(6, {
        status: 'completed', public_status: 'completed', execution_metadata: { stage_quality: 'degraded' },
        stage_quality_detail: { stages_run: 4, issues: [{ stage_name: 'root_cause_analysis', status: 'failed', fallback_reason: null, error_category: 'rate_limited' }] },
      }),
      pipeline(7, { status: 'failed', public_status: 'failed', error: 'The model did not answer in time.' }),
      pipeline(8, { status: 'retry_wait', public_status: 'in_progress', attempt_count: 2, max_attempts: 3 }),
    ])
    const rows = await screen.findAllByTestId('pipeline-row')
    expect(rows).toHaveLength(9)
    expect(screen.getAllByTestId('pipeline-status-chip').map((chip) => chip.textContent).sort()).toEqual([
      'Done', 'Done with gaps', 'Done, needs review', 'Failed', 'Failed',
      'In progress', 'In progress', 'In progress', 'In progress',
    ])
    expect(screen.getByTestId('pipeline-quality-tag')).toHaveTextContent('root cause analysis failed')
    for (const row of rows) expectNoStoredValues(row, { minText: 10 })
  })

  it('shows the attempt count on a run waiting to retry', async () => {
    await renderWith([pipeline(0, { status: 'retry_wait', attempt: 2, max_attempts: 5 })])
    expect(await screen.findByTestId('pipeline-retry-detail')).toHaveTextContent('retrying · 2/5')
    expect(screen.getByTestId('pipeline-status-chip')).toHaveTextContent('In progress')
  })

  it('marks a running run that was asked to stop, and not a finished one', async () => {
    await renderWith([
      pipeline(0, { status: 'running', cancel_requested: true }),
      pipeline(1, { status: 'failed', cancel_requested: true }),
    ])
    expect(await screen.findAllByTestId('pipeline-stopping')).toHaveLength(1)
  })

  // Issue 998 (changed on purpose): "DEGRADED" beside "COMPLETED" became the pill "Done with gaps" on the
  // broken tint, with the reason beside it; the run still says it needs review.
  it('a finished run with gaps: the pill says so, the reason is a separate tag, and it still needs review', async () => {
    await renderWith([
      pipeline(0, {
        status: 'completed', public_status: 'completed', execution_metadata: { stage_quality: 'degraded' },
        stage_quality_detail: {
          stages_run: 4,
          issues: [
            { stage_name: 'root_cause_analysis', status: 'failed', fallback_reason: null, error_category: 'timeout' },
            { stage_name: 'summary', status: 'completed', fallback_reason: 'model unavailable', error_category: null },
          ],
        },
      }),
    ])
    expect(await screen.findByTestId('pipeline-quality-tag')).toHaveTextContent('(root cause analysis failed: timed out, and 1 more)')
    const pill = screen.getByTestId('pipeline-status-chip')
    expect(pill).toHaveTextContent('Done with gaps')
    expect(pill).toHaveAttribute('data-status', 'broken')
    expect(screen.getByTestId('pipeline-awaiting-review')).toHaveTextContent('needs review')
    expect(screen.getByTestId('pipeline-row')).not.toHaveTextContent(/DEGRADED|COMPLETED|root_cause_analysis/)
  })

  it('a run with gaps and no detail from the server still says why in words', async () => {
    await renderWith([
      pipeline(0, { status: 'completed', public_status: 'completed', execution_metadata: { stage_quality: 'degraded' } }),
      // An accepted report (`passed`) is never "with gaps": `isDegradedPipeline` reads `completed` only.
      pipeline(1, { status: 'passed', public_status: 'passed', execution_metadata: { stage_quality: 'degraded' } }),
    ])
    expect(await screen.findByTestId('pipeline-quality-tag')).toHaveTextContent('(some steps did not finish cleanly)')
    expect(screen.getAllByTestId('pipeline-status-chip').map((chip) => chip.textContent).sort()).toEqual(['Done', 'Done with gaps'])
    expect(screen.getAllByTestId('pipeline-quality-tag')).toHaveLength(1)
  })

  it('only a finished run whose report is not accepted yet says it needs review (E8.5)', async () => {
    // A finished report pipeline rests at `completed` until a person accepts its
    // report; accepting moves it to `passed`. Issue 998: the pill itself says it ("Done, needs review");
    // the old separate "awaiting review" tag is gone for a clean run.
    await renderWith([
      pipeline(0, { status: 'completed', public_status: 'completed' }),
      pipeline(1, { status: 'passed', public_status: 'passed' }),
      pipeline(2, { status: 'running', public_status: 'in_progress' }),
      pipeline(3, { status: 'failed', public_status: 'failed' }),
    ])
    const texts = (await screen.findAllByTestId('pipeline-status-chip')).map((chip) => chip.textContent)
    expect(texts.filter((t) => /needs review/.test(t ?? ''))).toEqual(['Done, needs review'])
    expect([...texts].sort()).toEqual(['Done', 'Done, needs review', 'Failed', 'In progress'])
    expect(screen.queryByTestId('pipeline-awaiting-review')).toBeNull()
  })

  it('shows when an accepted report was reviewed without changing the four-value pill', async () => {
    await renderWith([
      pipeline(0, {
        status: 'passed',
        public_status: 'passed',
        completed_at: '2026-09-12T10:01:00Z',
        review_summary: {
          state: 'accepted',
          settled_at: '2026-09-12T11:15:00Z',
        },
      }),
      pipeline(1, {
        status: 'passed',
        public_status: 'passed',
        review_summary: null,
      }),
      pipeline(2, {
        status: 'failed',
        public_status: 'failed',
        review_summary: {
          state: 'rejected',
          settled_at: '2026-09-12T11:30:00Z',
        },
      }),
    ])

    expect(await screen.findAllByTestId('pipeline-reviewed-at')).toHaveLength(1)
    // W29a UIX-10: the table stamp in the fixed en-US format (formatCompactDateTime),
    // never the browser locale's "9/12/2026, 6:15:00 AM". Local time: vitest pins
    // America/Chicago (vitest.config.ts), so 11:15Z reads 06:15.
    expect(screen.getByTestId('pipeline-reviewed-at')).toHaveTextContent('· reviewed Sep 12, 06:15')
    const chips = screen.getAllByTestId('pipeline-status-chip')
    const passedChips = chips.filter((chip) => chip.textContent === 'Done')
    expect(passedChips).toHaveLength(2)
    for (const chip of passedChips) expect(chip).not.toHaveTextContent('reviewed')
  })
})
