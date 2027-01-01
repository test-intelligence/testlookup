/**
 * W03 AIH-03/04 on `/runs/compare?mode=manual&left=..&right=..`: the "AI analysis" section is mounted right after
 * the AI Comparison Report, asks the TARGET run for a compare against the LEFT run, and is told whether the two runs
 * share a project; the report lists the v2 `ai_changes` under "AI analysis changes" when it has any.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import RunComparePage from './RunComparePage'
import { runCompareService, type RunCompareResponse } from '@/services/runCompareService'

const state = vi.hoisted(() => ({
  compare: undefined as unknown,
  useServerResponse: false,
  sectionProps: [] as unknown[],
  canGenerateReport: true,
  refreshCompare: vi.fn(),
}))

vi.mock('@/hooks/useRunCompare', async (importOriginal) => {
  const hooks = await importOriginal<typeof import('@/hooks/useRunCompare')>()
  return {
    ...hooks,
    useRunCompare: (...args: Parameters<typeof hooks.useRunCompare>) =>
      state.useServerResponse ? hooks.useRunCompare(...args) : {
        compare: state.compare, isLoading: false, isError: false, error: undefined, refreshCompare: state.refreshCompare,
      },
    useLatestSuiteCompare: () => ({ compare: undefined, isLoading: false, isError: false, error: undefined, refreshCompare: state.refreshCompare }),
  }
})
vi.mock('@/hooks/useMyPermissions', () => ({
  useMyPermissions: () => ({ can: (permission: string) => permission === 'analysis.trigger' && state.canGenerateReport }),
}))
vi.mock('@/hooks/useRuns', () => ({ useRuns: () => ({ data: { items: [] }, isLoading: false }) }))
// FAIL-06: the run pickers' reads (the deep link's two labels, the suite summary).
vi.mock('@/hooks/useRunSearch', () => ({
  RUN_SEARCH_PAGE_SIZE: 20,
  useRunSearch: () => ({ data: undefined, isLoading: false }),
  useRunSummary: () => ({ data: undefined }),
}))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: (selector: (s: unknown) => unknown) => selector({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'Checkout' } }),
}))
vi.mock('@/components/ai/AIAnalysisCompareSection', () => ({
  default: (props: Record<string, unknown>) => {
    state.sectionProps.push(props)
    return <section data-ai-compare-section="" />
  },
}))

function side(id: string, project: string, build: string) {
  return {
    id, project_id: project, build_number: build, branch: 'main', commit_hash: null, status: 'FAILED',
    total_tests: 10, passed_tests: 8, failed_tests: 2, broken_tests: 0, skipped_tests: 0, pass_rate: 80,
    duration_ms: 1000, start_time: null, end_time: null, primary_suite_name: 'Auth', suite_names: ['Auth'],
  }
}

function compare(overrides: Partial<RunCompareResponse> = {}): RunCompareResponse {
  return {
    left: side('left-run', 'p1', '238'),
    right: side('right-run', 'p1', '240'),
    transitions: [],
    scope: 'suite',
    suite_name: 'Auth',
    selection: null,
    ai_report: {
      status: 'ready', executive_summary: 'Two runs compared.', markdown_report: '', risk_level: 'HIGH',
      key_differences: [], new_risks: [], resolved_risks: [], duration_concerns: [], recommended_actions: [],
      confidence: 70, confidence_reason: '', fallback_used: true,
      ai_changes: ['Verdict GO -> NO_GO (risk 35 -> 72)', 'New root cause: Timeout in checkout (4 tests)'],
    },
    delta_total: 0, delta_passed: 0, delta_failed: 0, delta_broken: 0, delta_skipped: 0, delta_pass_rate: 0, delta_duration_ms: 0,
    new_failures: 0, fixed: 0, still_failing: 0, regressed: 0, improved: 0, new_tests: 0, removed_tests: 0, duration_spikes: 0, renamed: 0,
    test_deltas: [], truncated: false,
    ...overrides,
  }
}

beforeEach(() => {
  state.compare = compare()
  state.useServerResponse = false
  state.sectionProps = []
  state.canGenerateReport = true
  state.refreshCompare.mockReset()
  state.refreshCompare.mockResolvedValue(undefined)
  vi.restoreAllMocks()
})

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={['/runs/compare?mode=manual&left=left-run&right=right-run&suite=Auth']}>
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <RunComparePage />
      </SWRConfig>
    </MemoryRouter>,
  )

describe('RunComparePage — AI analysis (W03)', () => {
  it('mounts the section after the AI report, the left run as the baseline', () => {
    const { container } = renderPage()
    const section = container.querySelector('[data-ai-compare-section]') as HTMLElement
    const report = screen.getByText('Comparison Report').closest('section') as HTMLElement
    expect(Boolean(report.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
    expect(state.sectionProps[state.sectionProps.length - 1]).toMatchObject({
      leftRunId: 'left-run', rightRunId: 'right-run', suiteName: 'Auth', sameProject: true,
      leftLabel: 'Build #238', rightLabel: 'Build #240',
    })
  })

  it('tells the section when the two runs belong to different projects', () => {
    state.compare = compare({ right: side('right-run', 'p2', '240') })
    renderPage()
    expect(state.sectionProps[state.sectionProps.length - 1]).toMatchObject({ sameProject: false })
  })

  // Issue 1075: a report stored with the values as the database holds them reads in the labels on screen.
  it('issue 1075: a stored report summary and its changes read in the labels, not as stored', () => {
    const base = compare()
    state.compare = compare({ ai_report: base.ai_report ? {
      ...base.ai_report,
      executive_summary: 'The AI verdict went from GO to NO_GO: one test changed category.',
      ai_changes: [
        'Baseline analysed by rules; current by llm. Category changes may reflect the engine, not the product.',
        'checkout total includes tax: INFRASTRUCTURE -> PRODUCT_BUG (confidence 60 -> 85)',
      ],
    } : null })
    const { container } = renderPage()
    expect(screen.getByText('The AI verdict went from Go to No-Go: one test changed category.')).toBeInTheDocument()
    const changes = container.querySelector('[data-ai-report-changes]') as HTMLElement
    expect(within(changes).getByText('Baseline analysed by Rules-Based; current by LLM (AI Agent). Category changes may reflect the engine, not the product.')).toBeInTheDocument()
    expect(within(changes).getByText('checkout total includes tax: Infrastructure -> Product bug (confidence 60 -> 85)')).toBeInTheDocument()
  })

  it('lists the report\'s AI analysis changes, and none when the report has none (a v1 report)', () => {
    const { container, unmount } = renderPage()
    const changes = container.querySelector('[data-ai-report-changes]') as HTMLElement
    expect(within(changes).getByText('Analysis changes')).toBeInTheDocument()
    expect(within(changes).getByText('Verdict Go -> No-Go (risk 35 -> 72)')).toBeInTheDocument()
    expect(within(changes).getByText('New root cause: Timeout in checkout (4 tests)')).toBeInTheDocument()
    unmount()
    const base = compare()
    state.compare = compare({ ai_report: base.ai_report ? { ...base.ai_report, ai_changes: undefined } : null })
    const v1 = renderPage()
    expect(v1.container.querySelector('[data-ai-report-changes]')).toBeNull()
  })
})

describe('RunComparePage — no AI report for a Viewer (D-0003)', () => {
  it('tells a Viewer or Tester that no report exists yet, instead of a report', () => {
    state.canGenerateReport = false
    state.compare = compare({ ai_report: null })
    const { container } = renderPage()
    const note = container.querySelector('[data-ai-report-not-generated]') as HTMLElement
    expect(note).not.toBeNull()
    expect(note.textContent).toContain('No comparison report exists for these runs yet')
    expect(note.textContent).toContain('analysis permission in this project')
    expect(screen.queryByRole('button', { name: 'Generate comparison report' })).toBeNull()
    expect(screen.queryByText('Comparison Report')).toBeNull()
  })

  it('shows a Viewer an existing report and no note', () => {
    state.canGenerateReport = false
    const { container } = renderPage()
    expect(screen.getByText('Comparison Report')).toBeInTheDocument()
    expect(container.querySelector('[data-ai-report-not-generated]')).toBeNull()
  })

  it('does not request generation on open and requires an explicit action', async () => {
    state.compare = compare({ ai_report: null })
    const generated = compare({ ai_report: {
      status: 'queued', executive_summary: '', markdown_report: '', risk_level: 'LOW',
      key_differences: [], new_risks: [], resolved_risks: [], duration_concerns: [], recommended_actions: [],
      confidence: 0, confidence_reason: '', fallback_used: false,
    } })
    const request = vi.spyOn(runCompareService, 'generateReport').mockResolvedValue(generated)

    renderPage()
    expect(request).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Generate comparison report' }))

    await waitFor(() => expect(request).toHaveBeenCalledWith('left-run', 'right-run', 'Auth'))
    expect(state.refreshCompare).toHaveBeenCalledOnce()
  })
})

describe('RunComparePage — no pass rate without evidence (D-0005)', () => {
  it('a side whose every result was skipped shows no pass rate, not 0.0%', () => {
    state.compare = compare({
      right: { ...side('right-run', 'p1', '240'), status: 'STOPPED', passed_tests: 0, failed_tests: 0, broken_tests: 0, skipped_tests: 3, total_tests: 3, pass_rate: 0 },
    })
    renderPage()
    expect(screen.getByTitle('No pass rate: no test was executed (every result was skipped)')).toHaveTextContent('—')
    // The other side keeps its measured rate.
    expect(screen.getByText('80.0%')).toBeInTheDocument()
  })
})

describe('RunComparePage comparison evidence', () => {
  it('retains comparable rollups, withholds an old report, and reloads detail after recovery', async () => {
    state.useServerResponse = true
    const incomplete = compare({
      data_gap: true,
      detail_availability: { left: 'unavailable', right: 'complete' },
      rollup_available: { left: true, right: true },
      right: { ...side('right-run', 'p1', '240'), passed_tests: 5, failed_tests: 5, pass_rate: 50 },
      delta_failed: 3, delta_pass_rate: -30,
    })
    const recovered = compare({
      data_gap: false, detail_availability: { left: 'complete', right: 'complete' }, coverage_changes: 2,
      new_failures: 1, fixed: 1, new_tests: 1, removed_tests: 1,
      test_deltas: ([
        { classification: 'coverage_change', test_name: 'Login skipped', left_status: 'PASSED', right_status: 'SKIPPED' },
        { classification: 'coverage_change', test_name: 'Unknown checkout outcome', left_status: 'FAILED', right_status: 'UNKNOWN' },
        { classification: 'fixed', test_name: 'Refund fixed', left_status: 'FAILED', right_status: 'PASSED' },
        { classification: 'new_failure', test_name: 'Payment failed', left_status: 'PASSED', right_status: 'FAILED' },
        { classification: 'new_test', test_name: 'Receipt added', left_status: null, right_status: 'PASSED' },
        { classification: 'removed_test', test_name: 'Legacy form removed', left_status: 'PASSED', right_status: null },
      ] as const).map((row) => ({
        ...row,
        test_fingerprint: row.test_name, suite_name: 'Auth', left_duration_ms: null, right_duration_ms: null, delta_duration_ms: null,
      })),
    })
    const read = vi.spyOn(runCompareService, 'compare').mockResolvedValueOnce(incomplete).mockResolvedValue(recovered)
    const generation = vi.spyOn(runCompareService, 'generateReport')
    const view = renderPage()
    const notice = await screen.findByRole('region', { name: 'Incomplete comparison' })
    expect(notice).toHaveTextContent('Baseline detail is unavailable. Target detail is complete.')
    expect(screen.getByText('+3')).toBeInTheDocument()
    expect(screen.queryByText('Comparison Report')).toBeNull()
    expect(screen.queryByText('New failures')).toBeNull()
    expect(screen.queryByText('No matching deltas')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Generate comparison report' })).toBeNull()

    fireEvent.click(within(notice).getByRole('button', { name: 'Refresh comparison' }))
    const coverage = await screen.findByRole('button', { name: 'Coverage changes (2)' })
    expect(read).toHaveBeenLastCalledWith('left-run', 'right-run', 'Auth')
    expect(screen.getByRole('button', { name: 'New failures (1)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Fixed (1)' })).toBeInTheDocument()
    expect(screen.getByText('Receipt added')).toBeInTheDocument()
    expect(screen.getByText('Legacy form removed')).toBeInTheDocument()
    fireEvent.click(coverage)
    expect(screen.getByText('Login skipped')).toBeInTheDocument()
    expect(screen.getByText('Unknown checkout outcome')).toBeInTheDocument()
    expect(screen.queryByText('Payment failed')).toBeNull()
    expect(screen.queryByText('Refund fixed')).toBeNull()

    view.unmount()
    renderPage()
    expect(await screen.findByText('Payment failed')).toBeInTheDocument()
    expect(screen.getByText('Refund fixed')).toBeInTheDocument()
    expect(read).toHaveBeenCalledTimes(3)
    expect(generation).not.toHaveBeenCalled()
  })

  it('omits a missing suite rollup and the corresponding deltas', () => {
    state.compare = compare({
      data_gap: true, detail_availability: { left: 'empty', right: 'partial' },
      rollup_available: { left: true, right: false }, ai_report: null,
      left: { ...side('left-run', 'p1', '238'), total_tests: 0, passed_tests: 0, failed_tests: 0, pass_rate: null },
    })
    renderPage()
    expect(screen.getByRole('region', { name: 'Incomplete comparison' })).toHaveTextContent('Baseline detail is confirmed empty. Target detail is partial.')
    expect(screen.getByText('No test cases in this scope')).toBeInTheDocument()
    expect(screen.getByText('Totals unavailable for this scope')).toBeInTheDocument()
    expect(screen.queryByText('Failed tests')).toBeNull()
    expect(screen.queryByText('80.0%')).toBeNull()
    expect(screen.queryByRole('button', { name: 'New failures (0)' })).toBeNull()
  })
})
