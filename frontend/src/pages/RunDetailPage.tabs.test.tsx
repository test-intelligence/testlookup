/**
 * UX redesign P4: the Run page (`/runs/:runId`) is one page with tabs —
 * Tests (default) · Analysis · Changes · Evidence · Timing (EXEC-04) — and one
 * PageHeader whose ⋯ menu carries every action. These tests hold:
 *
 *  - the layout: the page's tab bar, then the primary content (the test
 *    table) with nothing between but the status chips, and no Disclosure
 *    above it;
 *  - `?tab=` selects each tab and renders its section — and a tab that is
 *    not open is not rendered and asks for nothing (its hooks are not called
 *    with the run);
 *  - the Tests tab: the counts as chips that filter, failures first;
 *  - the header: the overflow's actions, and no link to an old URL
 *    (`/runs/:id/intelligence`, `/deep-investigate/:id`, `/agents/run/:id`)
 *    anywhere on the page.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useEffect } from 'react'
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import RunDetailPage from './RunDetailPage'

const { mockProjectState, hooks, aiMode } = vi.hoisted(() => ({
  aiMode: {
    current: { analysis_mode: 'ml', ai_offline_mode: true, deep_investigation_enabled: true } as {
      analysis_mode: string
      ai_offline_mode: boolean
      deep_investigation_enabled?: boolean
    },
  },
  mockProjectState: {
    activeProjectId: 'proj-1',
    activeProject: { id: 'proj-1', name: 'Project One' },
  },
  hooks: {
    useRun: vi.fn(),
    useRuns: vi.fn(),
    useTestCases: vi.fn(),
    useRunAttribution: vi.fn(),
    useRunIntelligence: vi.fn(),
    useDecisionReportVersions: vi.fn(),
    useFailureClusters: vi.fn(),
    useDeepFindings: vi.fn(),
    usePipelineStatus: vi.fn(),
    usePipelines: vi.fn(),
    usePipelineStages: vi.fn(),
    usePipelineTimeline: vi.fn(),
    useRunSummary: vi.fn(),
    useSWR: vi.fn(),
  },
}))

vi.mock('@/hooks/useRuns', () => ({
  useRun: hooks.useRun,
  useRuns: hooks.useRuns,
  useTestCases: hooks.useTestCases,
  useRunAttribution: hooks.useRunAttribution,
}))
vi.mock('@/hooks/useRunIntelligence', () => ({
  useRunIntelligence: hooks.useRunIntelligence,
  useDecisionReportVersions: hooks.useDecisionReportVersions,
}))
vi.mock('@/hooks/useDeepInvestigation', () => ({
  useFailureClusters: hooks.useFailureClusters,
  useDeepFindings: hooks.useDeepFindings,
  usePipelineStatus: hooks.usePipelineStatus,
}))
vi.mock('@/hooks/useAgentRuns', () => ({
  usePipelines: hooks.usePipelines,
  usePipelineStages: hooks.usePipelineStages,
  usePipelineTimeline: hooks.usePipelineTimeline,
  useRunSummary: hooks.useRunSummary,
  useActiveLiveRuns: vi.fn(() => ({ data: [] })),
}))
// W04 AIC-01: the deep triggers follow `/settings/ai/mode` (the toggle and the
// mode). ML mode offers deep investigation and no LLM-only chrome, the state
// these tests were written against; `aiMode.current` is switched per test.
vi.mock('@/hooks/useAIConfig', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/hooks/useAIConfig')>()),
  useAIConfig: vi.fn(() => ({ data: aiMode.current })),
}))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: vi.fn(() => ({ isQaEngineer: true })),
}))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: Object.assign(
    (selector: (state: typeof mockProjectState) => unknown) => selector(mockProjectState),
    { subscribe: () => () => {} },
  ),
}))
vi.mock('@/services/runsService', () => ({
  runsService: { setRelease: vi.fn(), get: vi.fn(), list: vi.fn(), listTests: vi.fn(), getTest: vi.fn() },
}))
vi.mock('@/services/onboardingService', () => ({
  onboardingService: { completeStep: vi.fn(() => Promise.resolve()) },
}))
vi.mock('swr', () => ({ default: hooks.useSWR, mutate: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }) }))

const RUN = {
  id: 'run-1',
  build_number: '42',
  jenkins_job: 'checkout-ci',
  branch: 'main',
  created_at: '2026-03-31T10:00:00Z',
  release_name: null,
  passed_tests: 3,
  failed_tests: 2,
  broken_tests: 1,
  skipped_tests: 1,
  unknown_tests: 0,
  total_tests: 7,
  pass_rate: 50,
  status: 'FAILED',
  primary_suite_name: 'Checkout',
  suite_names: ['Checkout'],
}

const TESTS = [
  // Deliberately NOT failures-first: the page must put them first itself.
  { id: 'tc-a', test_name: 'test_a_pass', suite_name: 'Checkout', status: 'PASSED', duration_ms: 10 },
  { id: 'tc-b', test_name: 'test_b_fail', suite_name: 'Checkout', status: 'FAILED', duration_ms: 10 },
  { id: 'tc-c', test_name: 'test_c_skip', suite_name: 'Checkout', status: 'SKIPPED', duration_ms: 10 },
  { id: 'tc-d', test_name: 'test_d_broken', suite_name: 'Checkout', status: 'BROKEN', duration_ms: 10 },
  { id: 'tc-e', test_name: 'test_e_fail', suite_name: 'Checkout', status: 'FAILED', duration_ms: 10 },
]

const INTELLIGENCE = {
  intelligence_available: true,
  run: { id: 'run-1', build_number: '42', status: 'FAILED', total_tests: 7, passed_tests: 3, failed_tests: 2, broken_tests: 1, skipped_tests: 1, pass_rate: 50 },
  structured_summary: null,
  failure_clusters: [
    { id: 'row-1', cluster_id: 'cl-1', label: 'Gateway timeouts', size: 2, representative_error: 'TimeoutError', member_test_ids: ['tc-b', 'tc-e'], cohesion_score: 0.9, criticality_level: 'HIGH', dimension_scores: [] },
  ],
  category_breakdown: { PRODUCT_BUG: 2 },
  affected_suites: [{ suite: 'Checkout', failed_count: 3 }],
  top_analyses: [],
  avg_confidence: 0.8,
  release_decision: { recommendation: 'NO_GO', risk_score: 70, composite_risk: 70, reasoning: 'Checkout is broken.', blocking_issues: [], conditions_for_go: [] },
  role_actions: {},
  pipeline_stages: [],
  all_green: false,
  dimension_scores: [],
  what_changed_since_last_good_run: null,
  defect_candidates: [],
  summary_modes: null,
  provenance: null,
  partial_errors: null,
}

const DIFF = {
  baseline_available: true,
  baseline_run_id: 'run-0',
  baseline_build_number: '40',
  pass_rate_delta: -12.5,
  new_failing_tests: [{ test_name: 'test_b_fail', suite_name: 'Checkout' }],
  new_failing_count: 1,
  resolved_count: 0,
  commit_range: [{ sha: 'abc1234', message: 'Change the gateway timeout', author: 'dev', timestamp: '2026-03-31T09:00:00Z' }],
}

/** An old run's timing (EXEC-03 §1): durations only. */
const TIMING = {
  run_id: 'run-1', project_id: 'proj-1', status: 'FAILED', build_number: '42', branch: 'main', created_at: '2026-03-31T10:00:00Z',
  run: { wall_clock_ms: null, summed_ms: 70, parallelism: null, timing_source: 'derived_sum', exec_started_at: null, exec_finished_at: null, test_count: 7, timed_count: 0, duration_count: 7 },
  phases: { measured: false, reason: 'report carried no setup/teardown split', tests_with_phases: 0, setup_ms: null, call_ms: null, teardown_ms: null, setup_share: null, teardown_share: null },
  suites: { measured: false, reason: 'suite timing was not recorded for this run yet', total: 0, truncated: false, items: [] },
  slowest: { limit: 20, total: 0, measured: false, reason: 'no test in this run reported a duration', items: [] },
  workers: { measured: false, reason: 'report carried no timestamps', total: 0, truncated: false, lanes: [] },
  timeline: { measured: false, reason: 'report carried no timestamps', limit: 2000, total: 0, truncated: false, origin: null, end: null, items: [] },
  duration_findings: null,
}

const PIPELINE = {
  id: 'pipe-1', test_run_id: 'run-1', workflow_type: 'offline', status: 'completed',
  started_at: '2026-03-31T10:00:00Z', completed_at: '2026-03-31T10:01:00Z', error: null,
  created_at: '2026-03-31T10:00:00Z', execution_metadata: null, provenance_metadata: null,
}

beforeEach(() => {
  for (const fn of Object.values(hooks)) fn.mockReset()
  aiMode.current = { analysis_mode: 'ml', ai_offline_mode: true, deep_investigation_enabled: true }
  hooks.useRun.mockReturnValue({ data: RUN })
  hooks.useRuns.mockReturnValue({ data: { items: [] }, isLoading: false })
  hooks.useTestCases.mockReturnValue({ data: { items: TESTS, pages: 1, total: TESTS.length }, isLoading: false, error: undefined })
  hooks.useRunAttribution.mockReturnValue({ data: { items: [], total: 0 } })
  hooks.useRunIntelligence.mockReturnValue({ intelligence: INTELLIGENCE, isLoading: false, isError: false, refresh: vi.fn() })
  hooks.useDecisionReportVersions.mockReturnValue({ versions: [], isLoading: false, isError: false })
  hooks.useFailureClusters.mockReturnValue({ data: [] })
  hooks.useDeepFindings.mockReturnValue({ data: [] })
  hooks.usePipelineStatus.mockReturnValue({ data: null, mutate: vi.fn() })
  hooks.usePipelines.mockReturnValue({ data: [PIPELINE], isLoading: false })
  hooks.usePipelineStages.mockReturnValue({ data: [], isLoading: false })
  hooks.usePipelineTimeline.mockReturnValue({ data: undefined })
  hooks.useRunSummary.mockReturnValue({
    data: { test_run_id: 'run-1', executive_summary: 'Two checkout tests fail after the timeout change.', markdown_report: '', executive_panel: null },
    isLoading: false,
    error: undefined,
  })
  hooks.useSWR.mockImplementation((key: unknown) => ({
    data: key === 'regression-diff-run-1' ? DIFF : undefined,
    isLoading: false,
    error: undefined,
  }))
})

let location = ''
function LocationProbe() {
  const { pathname, search } = useLocation()
  useEffect(() => {
    location = `${pathname}${search}`
  })
  return null
}

function renderAt(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/runs/:runId" element={<><RunDetailPage /><LocationProbe /></>} />
      </Routes>
    </MemoryRouter>,
  )
}

// Issue 995: the header's two named menus (one ⋯ menu, "More actions", until then).
const openMenu = (name: 'Analyse' | 'Export') => fireEvent.click(screen.getByRole('button', { name }))
/** The items of a named menu, opened if it is not open yet. */
const itemsOf = (name: 'Analyse' | 'Export') => {
  if (!screen.queryByRole('menu', { name })) openMenu(name)
  return within(screen.getByRole('menu', { name })).getAllByRole('menuitem').map((item) => item.textContent)
}
/** What the ⋯ menu held for a QA engineer on a loaded run, before issue 995 (Ask AI is its own test). */
const FORMER_MENU = [
  'Trigger pipeline', 'Deep investigation', 'Refresh analysis', 'Export PDF', 'Download evidence bundle',
  'Export analysis history', 'Compare to previous run', 'Release gate',
]

/** Was the hook ever called for this run (i.e. would it have fetched)? */
const askedFor = (fn: ReturnType<typeof vi.fn>, arg: unknown) => fn.mock.calls.some((call) => call[0] === arg)
const pageTabs = () => screen.getByRole('tablist', { name: 'Run sections' })
const follows = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
/** W39 STRAT-07: was the run's observability evidence (the Timing tab's card) ever keyed for this run? */
const askedForEvidenceTimeline = () =>
  hooks.useSWR.mock.calls.some((c) => Array.isArray(c[0]) && c[0][0] === 'run-observability-timeline' && c[0][1] === 'run-1')

describe('Run page — tabs', () => {
  it('opens on Tests: the tab bar, then the test table as the one primary content, no Disclosure above it', () => {
    const { container } = renderAt('/runs/run-1')
    expect(within(pageTabs()).getByRole('tab', { name: /Tests/ })).toHaveAttribute('aria-selected', 'true')
    expect(within(pageTabs()).getAllByRole('tab').map((t) => t.getAttribute('data-tab'))).toEqual(['tests', 'analysis', 'changes', 'evidence', 'timing'])
    // The Tests tab counts the run's tests.
    expect(within(within(pageTabs()).getByRole('tab', { name: /Tests/ })).getByText('7')).toBeInTheDocument()
    const primaries = container.querySelectorAll('[data-primary]')
    expect(primaries).toHaveLength(1)
    const primary = primaries[0] as HTMLElement
    expect(primary).toHaveAttribute('aria-label', 'Tests')
    expect(within(primary).getByRole('table')).toBeInTheDocument()
    expect(follows(pageTabs(), primary)).toBe(true)
    // Only the page's own tab bar: nothing tabbed sits between it and the table.
    expect(container.querySelectorAll('[role="tablist"]')).toHaveLength(1)
    for (const d of Array.from(container.querySelectorAll('[data-disclosure]'))) expect(follows(primary, d)).toBe(true)
    // A closed tab asks for nothing.
    expect(askedFor(hooks.useRunIntelligence, 'run-1')).toBe(false)
    expect(askedFor(hooks.useFailureClusters, 'run-1')).toBe(false)
    expect(askedFor(hooks.usePipelines, 'run-1')).toBe(false)
    expect(hooks.useSWR.mock.calls.some((c) => c[0] === 'regression-diff-run-1')).toBe(false)
    expect(hooks.useSWR.mock.calls.some((c) => Array.isArray(c[0]) && c[0][0] === 'run-timing')).toBe(false)
    expect(askedForEvidenceTimeline()).toBe(false)
  })

  it('lists failed and broken tests first, keeping the order within each group', () => {
    renderAt('/runs/run-1')
    const names = within(screen.getByRole('region', { name: 'Tests' }))
      .getAllByRole('row')
      .slice(1)
      .map((row) => row.querySelector('td p')?.textContent)
    expect(names).toEqual(['test_b_fail', 'test_d_broken', 'test_e_fail', 'test_a_pass', 'test_c_skip'])
  })

  it('shows the counts as status chips that filter the table, failures first', () => {
    renderAt('/runs/run-1')
    const chips = within(screen.getByRole('group', { name: 'Filter by status' })).getAllByRole('button')
    expect(chips.map((c) => c.textContent)).toEqual(['All 7', '2 failed', '1 broken', '3 passed', '1 skipped'])
    fireEvent.click(chips[1])
    expect(chips[1]).toHaveAttribute('aria-pressed', 'true')
    const lastCall = hooks.useTestCases.mock.calls[hooks.useTestCases.mock.calls.length - 1]
    expect(lastCall[1]).toMatchObject({ status: 'FAILED', page: 1 })
    expect(new URLSearchParams(location.split('?')[1]).get('status')).toBe('FAILED')
    // Clicking the active chip again clears the filter.
    fireEvent.click(chips[1])
    expect(new URLSearchParams(location.split('?')[1] ?? '').get('status')).toBeNull()
  })

  it('?tab=analysis renders the verdict, What failed and Deep Investigation\'s clusters with "Analyze failures" — and no test table', () => {
    const { container } = renderAt('/runs/run-1?tab=analysis')
    expect(within(pageTabs()).getByRole('tab', { name: 'Analysis' })).toHaveAttribute('aria-selected', 'true')
    expect(container.querySelector('[data-status-banner]')).toHaveAttribute('data-status-banner', 'no_go')
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(primary).toHaveAttribute('aria-label', 'What failed')
    expect(within(primary).getByText('Gateway timeouts')).toBeInTheDocument()
    const deep = screen.getByRole('region', { name: 'Deep investigation' })
    expect(within(deep).getByRole('heading', { name: /Proposed clusters/ })).toBeInTheDocument()
    expect(within(deep).getByRole('button', { name: 'Deep analyse' })).toBeEnabled()
    expect(follows(primary, deep)).toBe(true)
    expect(screen.queryByRole('region', { name: 'Tests' })).toBeNull()
    expect(askedFor(hooks.useTestCases, 'run-1')).toBe(false)
    expect(askedFor(hooks.useRunIntelligence, 'run-1')).toBe(true)
    expect(askedFor(hooks.useFailureClusters, 'run-1')).toBe(true)
  })

  it('a broken hosted section fails alone: the verdict, What failed and the tabs stay', () => {
    // Found by the journey spine: a clusters answer that is not a list threw
    // inside Deep Investigation's section and took the whole page down.
    hooks.useFailureClusters.mockReturnValue({ data: {} })
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    renderAt('/runs/run-1?tab=analysis')
    expect(screen.getByText('The deep investigation failed to load')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'What failed' })).getByText('Gateway timeouts')).toBeInTheDocument()
    expect(pageTabs()).toBeInTheDocument()
    quiet.mockRestore()
  })

  it('names no CI it does not know: a run without a Jenkins job is not labelled "Jenkins"', () => {
    hooks.useRun.mockReturnValue({ data: { ...RUN, jenkins_job: null } })
    renderAt('/runs/run-1')
    expect(screen.queryByText(/Jenkins/)).toBeNull()
  })

  it('?tab=changes renders the regression diff and the way into Compare', () => {
    const { container } = renderAt('/runs/run-1?tab=changes')
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(within(primary).getByRole('heading', { name: 'What changed since the last good run' })).toBeInTheDocument()
    expect(within(primary).getByText('-12.5%')).toBeInTheDocument()
    expect(within(primary).getByText('Change the gateway timeout')).toBeInTheDocument()
    const compare = screen.getByRole('region', { name: 'Compare' })
    // D-16: the diff is whole-run, so its baseline compare is too (no suite); "previous run" keeps the suite.
    expect(within(compare).getByRole('link', { name: /Compare with build #40/ }).getAttribute('href'))
      .toBe('/runs/compare?mode=manual&left=run-0&right=run-1')
    expect(within(compare).getByRole('link', { name: 'Open Compare' }).getAttribute('href')).toBe('/runs/compare?left=run-1')
    expect(askedFor(hooks.useTestCases, 'run-1')).toBe(false)
  })

  it('?tab=evidence renders the AI report of the run\'s newest pipeline (what /agents/run/:id showed), stages collapsed', () => {
    renderAt('/runs/run-1?tab=evidence')
    const report = screen.getByRole('region', { name: 'Run report' })
    expect(within(report).getByText('Two checkout tests fail after the timeout change.')).toBeInTheDocument()
    // The stages are the "Agent stages" Disclosure since P5 (was a Show/Hide stages button).
    expect(within(report).getByRole('button', { name: 'Agent stages' })).toHaveAttribute('aria-expanded', 'false')
    expect(within(report).queryByText('Raw stage cards')).toBeNull()
    expect(askedFor(hooks.usePipelines, 'run-1')).toBe(true)
    expect(askedFor(hooks.usePipelineStages, 'pipe-1')).toBe(true)
    expect(askedFor(hooks.useRunSummary, 'run-1')).toBe(true)
    expect(askedFor(hooks.useTestCases, 'run-1')).toBe(false)
  })

  it('?tab=timing renders the run\'s timing (EXEC-04) and reads it only when open', () => {
    hooks.useSWR.mockImplementation((key: unknown) => ({
      data: Array.isArray(key) && key[0] === 'run-timing' ? TIMING : undefined,
      isLoading: false,
      error: undefined,
    }))
    const { container } = renderAt('/runs/run-1?tab=timing')
    expect(within(pageTabs()).getByRole('tab', { name: 'Timing' })).toHaveAttribute('aria-selected', 'true')
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(primary).toHaveAttribute('aria-label', 'Execution time')
    expect(primary.querySelector('[data-timing-kpi="wall"]')).toHaveTextContent('Wall clocknot reported')
    expect(container.querySelector('[data-timing-unmeasured="timeline"]')?.textContent).toMatch(/^Report carried no timestamps\./)
    expect(hooks.useSWR.mock.calls.some((c) => Array.isArray(c[0]) && c[0][0] === 'run-timing' && c[0][1] === 'run-1')).toBe(true)
    expect(askedFor(hooks.useTestCases, 'run-1')).toBe(false)
    expect(askedFor(hooks.useRunIntelligence, 'run-1')).toBe(false)
    // W39 STRAT-07: the Observability evidence card is the tab's last card, and its read belongs to this tab.
    expect(screen.getByRole('region', { name: 'Observability evidence' })).toHaveAttribute('data-observability-evidence', '')
    expect(askedForEvidenceTimeline()).toBe(true)
  })

  it.each(['tests', 'analysis', 'changes', 'evidence'])('the %s tab never asks for the observability evidence (W39: Timing only)', (tab) => {
    renderAt(tab === 'tests' ? '/runs/run-1' : `/runs/run-1?tab=${tab}`)
    expect(screen.queryByRole('region', { name: 'Observability evidence' })).toBeNull()
    expect(askedForEvidenceTimeline()).toBe(false)
  })

  it('says so when no agent pipeline has analysed the run', () => {
    hooks.usePipelines.mockReturnValue({ data: [], isLoading: false })
    renderAt('/runs/run-1?tab=evidence')
    expect(screen.getByText('No agent pipeline has analysed this run yet.')).toBeInTheDocument()
  })

  // D-0020 (GPT-6): a failed read is not "never analysed".
  it('a pipeline list that fails to load says so, not that the run was never analysed', () => {
    hooks.usePipelines.mockReturnValue({ data: undefined, error: new Error('boom'), isLoading: false })
    renderAt('/runs/run-1?tab=evidence')
    expect(screen.getByText("Could not load this run's pipelines.")).toBeInTheDocument()
    expect(screen.queryByText('No agent pipeline has analysed this run yet.')).toBeNull()
  })

  it('switching tabs writes ?tab= and keeps the Tests filters; Tests is the clean URL', () => {
    renderAt('/runs/run-1?status=FAILED')
    fireEvent.click(within(pageTabs()).getByRole('tab', { name: 'Analysis' }))
    let params = new URLSearchParams(location.split('?')[1])
    expect(params.get('tab')).toBe('analysis')
    expect(params.get('status')).toBe('FAILED')
    fireEvent.click(within(pageTabs()).getByRole('tab', { name: /Tests/ }))
    params = new URLSearchParams(location.split('?')[1])
    expect(params.get('tab')).toBeNull()
    expect(params.get('status')).toBe('FAILED')
  })

  it('arriving on ?tab= keeps it (the filter sync no longer rewrites the whole query)', () => {
    renderAt('/runs/run-1?tab=evidence&report_version=2')
    const params = new URLSearchParams(location.split('?')[1])
    expect(params.get('tab')).toBe('evidence')
    expect(params.get('report_version')).toBe('2')
  })

  it('a link into the page applies its filters (the Analysis tab\'s "Open the failed tests"; browser E2E pass)', () => {
    render(
      <MemoryRouter initialEntries={['/runs/run-1?tab=analysis']}>
        <Routes>
          <Route
            path="/runs/:runId"
            element={<><RunDetailPage /><Link to="/runs/run-1?tab=tests&status=FAILED">to the failed tests</Link><LocationProbe /></>}
          />
        </Routes>
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('link', { name: 'to the failed tests' }))
    // The page stayed mounted; its filter read the URL only on mount and kept
    // listing every test.
    const chips = within(screen.getByRole('group', { name: 'Filter by status' })).getAllByRole('button')
    expect(chips[1]).toHaveTextContent('2 failed')
    expect(chips[1]).toHaveAttribute('aria-pressed', 'true')
    const lastCall = hooks.useTestCases.mock.calls[hooks.useTestCases.mock.calls.length - 1]
    expect(lastCall[1]).toMatchObject({ status: 'FAILED' })
    expect(new URLSearchParams(location.split('?')[1]).get('status')).toBe('FAILED')
  })

  it('an unknown ?tab= falls back to Tests', () => {
    renderAt('/runs/run-1?tab=intelligence')
    expect(within(pageTabs()).getByRole('tab', { name: /Tests/ })).toHaveAttribute('aria-selected', 'true')
  })
})

describe('Run page — one header', () => {
  // Issue 995: this test pinned ONE ⋯ menu ("More actions") with the eight items in one list. They are
  // two named menus now; the same eight items are asserted, each in its menu.
  it('has one PageHeader whose Analyse and Export menus carry the run\'s actions', () => {
    const { container } = renderAt('/runs/run-1')
    expect(container.querySelectorAll('[data-page-header]')).toHaveLength(1)
    // D-67: the build label, never `Run #<build_number>` (the Runs list's "Run #N" is a different number).
    expect(screen.getByRole('heading', { level: 1, name: 'Build 42' })).toBeInTheDocument()
    // Job · branch · date, one line.
    expect(screen.getByText(/^checkout-ci · main · \S/)).toBeInTheDocument()
    // The status pill, suite and release chips sit in the header; the counts are the Tests tab's chips.
    const header = container.querySelector('[data-page-header]') as HTMLElement
    expect(within(header).getByText('Unattributed')).toBeInTheDocument()
    expect(within(header).queryByText(/^\d+ failed$/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'More actions' })).toBeNull()
    expect(itemsOf('Analyse')).toEqual([
      'Trigger pipeline',
      'Deep investigation',
      'Refresh analysis',
      'Compare to previous run',
      'Release gate',
    ])
    expect(itemsOf('Export')).toEqual([
      'Export PDF',
      'Download evidence bundle',
      'Export analysis history',
    ])
    // Every item of the former ⋯ menu is in one of the two, once.
    expect([...itemsOf('Analyse'), ...itemsOf('Export')].sort()).toEqual([...FORMER_MENU].sort())
    expect(screen.getByRole('menuitem', { name: 'Release gate' })).toHaveAttribute('href', '/release-gate/run-1')
    // The old "Run Intelligence" button is the Analysis tab now.
    expect(screen.queryByRole('link', { name: /Run Intelligence/ })).toBeNull()
  })

  // D-0023 (GPT-6): a run the user cannot open (another project's, or none: the server's one 404) offered enabled
  // AI actions under "Could not load Run Intelligence". An action needs a loaded run; a settled 404 is Run not found.
  it('a run that answers 404 shows Run not found, with no tabs and no actions (D-0023)', () => {
    hooks.useRun.mockReturnValue({ data: undefined, error: Object.assign(new Error('Not Found'), { response: { status: 404 } }) })
    renderAt('/runs/run-1?tab=analysis')
    expect(screen.getByText('Run not found')).toBeInTheDocument()
    expect(screen.getByText('It may have been deleted, or it belongs to a project you are not a member of.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Run' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'More actions' })).toBeNull()
    for (const name of ['Analyse', 'Export', 'Analyse failures']) expect(screen.queryByRole('button', { name })).toBeNull()
    expect(screen.queryByRole('link', { name: 'Open release gate' })).toBeNull()
    expect(screen.queryByRole('tablist', { name: 'Run sections' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Deep investigation' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Deep analyse' })).toBeNull()
    expect(askedFor(hooks.useRunIntelligence, 'run-1')).toBe(false)
  })

  // D-86 (2026-11-21): a link naming the test runner's own id (`/runs/ci-build-42`, which the Live page linked to
  // while a run streamed) answers 400 "Invalid run ID"; it opened as an empty run page.
  it('a run id the server refuses (400) shows Run not found and says the link names no saved run (D-86)', () => {
    hooks.useRun.mockReturnValue({ data: undefined, error: Object.assign(new Error('Bad Request'), { response: { status: 400 } }) })
    renderAt('/runs/ci-build-42')
    expect(screen.getByText('Run not found')).toBeInTheDocument()
    expect(screen.getByText('This link does not name a saved run. Open the run from Runs or Live instead.')).toBeInTheDocument()
    expect(screen.queryByRole('tablist', { name: 'Run sections' })).toBeNull()
  })

  it('while the run is loading, the run\'s actions are disabled (D-0023)', () => {
    hooks.useRun.mockReturnValue({ data: undefined, error: undefined, isLoading: true })
    renderAt('/runs/run-1')
    openMenu('Analyse')
    openMenu('Export')
    for (const name of ['Trigger pipeline', 'Deep investigation', 'Refresh analysis', 'Export PDF', 'Download evidence bundle', 'Export analysis history']) {
      expect(screen.getByRole('menuitem', { name })).toBeDisabled()
    }
    expect(screen.queryByRole('menuitem', { name: 'Release gate' })).toBeNull()
    // No primary button until the run is known: its state decides which one it is.
    expect(document.querySelector('[data-run-primary]')).toBeNull()
  })

  it('a run read that fails another way keeps the page, its actions waiting for the run (D-0023)', () => {
    hooks.useRun.mockReturnValue({ data: undefined, error: Object.assign(new Error('Server Error'), { response: { status: 500 } }) })
    renderAt('/runs/run-1')
    expect(screen.queryByText('Run not found')).toBeNull()
    expect(screen.getByRole('tablist', { name: 'Run sections' })).toBeInTheDocument()
    openMenu('Analyse')
    expect(screen.getByRole('menuitem', { name: 'Trigger pipeline' })).toBeDisabled()
  })

  it('"Deep investigation" queues the investigation and opens the Analysis tab (not /deep-investigate/:id)', async () => {
    const agentService = (await import('@/services/agentService')).default
    const trigger = vi.spyOn(agentService, 'triggerDeepPipeline').mockResolvedValue({ task_id: 't', pipeline_run_id: 'p', message: 'ok', run_id: 'run-1' })
    renderAt('/runs/run-1')
    openMenu('Analyse')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Deep investigation' }))
    await screen.findByRole('region', { name: 'Deep investigation' })
    expect(trigger).toHaveBeenCalledWith('run-1')
    // The probe records the URL in a passive effect, which can run after the
    // region is in the DOM: under a loaded full suite the bare read saw the old URL.
    await waitFor(() => expect(location).toBe('/runs/run-1?tab=analysis'))
    trigger.mockRestore()
  })

  it.each([
    ['deep investigation is off in Settings › AI', { analysis_mode: 'auto', ai_offline_mode: false, deep_investigation_enabled: false }, 'Deep investigation is turned off in Settings › AI.'],
    // D-03 (owner decision 2026-11-21): a Rules-mode row with "needs LLM or Auto mode" used to sit here;
    // Rules mode now keeps the item (next test).
  ])('W04 AIC-01: when %s, the ⋯ menu has no "Deep investigation" and the Analysis tab shows why instead of "Analyze failures"', (_why, mode, note) => {
    aiMode.current = mode
    renderAt('/runs/run-1?tab=analysis')
    const items = itemsOf('Analyse')
    expect(items).not.toContain('Deep investigation')
    // Only that item goes: the standard pipeline trigger stays.
    expect(items).toContain('Trigger pipeline')
    const deep = screen.getByRole('region', { name: 'Deep investigation' })
    expect(within(deep).queryByRole('button', { name: 'Deep analyse' })).toBeNull()
    expect(within(deep).getByTestId('deep-disabled-note')).toHaveTextContent(note)
  })

  it('D-03: in Rules mode with the toggle on, the ⋯ menu offers "Deep investigation" and the Analysis tab keeps "Analyze failures"', () => {
    aiMode.current = { analysis_mode: 'rules', ai_offline_mode: true, deep_investigation_enabled: true }
    renderAt('/runs/run-1?tab=analysis')
    expect(itemsOf('Analyse')).toContain('Deep investigation')
    const deep = screen.getByRole('region', { name: 'Deep investigation' })
    expect(within(deep).getByRole('button', { name: 'Deep analyse' })).toBeInTheDocument()
    expect(within(deep).queryByTestId('deep-disabled-note')).toBeNull()
  })

  it('W04 AIC-01: while the AI mode is loading the deep item is offered, as before', () => {
    aiMode.current = undefined as unknown as typeof aiMode.current
    renderAt('/runs/run-1')
    expect(itemsOf('Analyse')).toContain('Deep investigation')
  })

  it('"Export analysis history" downloads through the authed service with the run\'s build (W03 AIH-06)', async () => {
    const { aiHistoryService } = await import('@/services/aiHistoryService')
    const download = vi.spyOn(aiHistoryService, 'downloadExport').mockResolvedValue(true)
    renderAt('/runs/run-1')
    openMenu('Export')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export analysis history' }))
    await waitFor(() => expect(download).toHaveBeenCalledWith('run-1', '42'))
    download.mockRestore()
  })

  it('"Compare to previous run" opens the SERVER\'s previous run (D42), not a pick from a page of runs', async () => {
    hooks.useSWR.mockImplementation((key: unknown) => ({
      data: Array.isArray(key) && key[0] === 'run-previous' && key[1] === 'run-1'
        ? {
            run_id: 'run-1',
            rule: { scope: 'project+primary_suite+branch', suite_name: 'Checkout', branch: 'main', candidate_status: '', order: '' },
            current: { run_id: 'run-1', build_number: '42', run_seq: 7, branch: 'main', primary_suite_name: 'Checkout', status: 'FAILED', created_at: null, finished_at: null },
            baseline: { run_id: 'run-0', build_number: '41', run_seq: 6, branch: 'main', primary_suite_name: 'Checkout', status: 'PASSED', created_at: null, finished_at: null },
            reason: null,
            message: null,
          }
        : undefined,
      isLoading: false,
      error: undefined,
    }))
    renderAt('/runs/run-1')
    openMenu('Analyse')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Compare to previous run' }))
    await waitFor(() => expect(location).toBe('/runs/compare?mode=manual&left=run-0&right=run-1&suite=Checkout'))
    // The server was asked (the SWR key), and the old 50-run client pool is gone.
    expect(hooks.useSWR.mock.calls.some((c) => Array.isArray(c[0]) && c[0][0] === 'run-previous' && c[0][1] === 'run-1')).toBe(true)
    expect(hooks.useRuns.mock.calls.some((c) => (c[0] as { size?: number } | undefined)?.size === 50)).toBe(false)
  })

  it('"Compare to previous run" says why when the server has no previous run on this branch', async () => {
    const toast = (await import('react-hot-toast')).default
    const message = 'No earlier completed run of "Checkout" on branch "main" found.'
    hooks.useSWR.mockImplementation((key: unknown) => ({
      data: Array.isArray(key) && key[0] === 'run-previous'
        ? { run_id: 'run-1', rule: null, current: null, baseline: null, reason: 'no_previous_run', message }
        : undefined,
      isLoading: false,
      error: undefined,
    }))
    renderAt('/runs/run-1')
    openMenu('Analyse')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Compare to previous run' }))
    await waitFor(() => expect(toast).toHaveBeenCalledWith(message, expect.anything()))
    expect(location).toBe('/runs/run-1')
  })

  // ── Issue 995: one primary button by the run's state ──────────────────────
  const primaries = () => Array.from(document.querySelectorAll('[data-run-primary]'))

  it('a run with failures and no verdict yet: the one primary button is "Analyse failures", which opens the workflow picker', () => {
    renderAt('/runs/run-1')
    expect(primaries().map((el) => el.getAttribute('data-run-primary'))).toEqual(['analyse'])
    const analyse = screen.getByRole('button', { name: 'Analyse failures' })
    expect(analyse).toBeEnabled()
    expect(analyse).toHaveClass('btn-primary')
    expect(screen.queryByRole('link', { name: 'Open release gate' })).toBeNull()
    // It is in the page header, after the two menus.
    const header = document.querySelector('[data-page-header]') as HTMLElement
    expect(header.contains(analyse)).toBe(true)
    expect(follows(screen.getByRole('button', { name: 'Export' }), analyse)).toBe(true)
    expect(document.querySelector('[data-workflow-picker]')).toBeNull()
    fireEvent.click(analyse)
    expect(document.querySelector('[data-workflow-picker]')).not.toBeNull()
    // The release gate is still one click away, in Analyse.
    expect(itemsOf('Analyse')).toContain('Release gate')
  })

  it.each(['GO', 'CONDITIONAL_GO', 'NO_GO'])('an analysed run (verdict %s): the one primary button is "Open release gate"', (verdict) => {
    hooks.useRun.mockReturnValue({ data: { ...RUN, ai_recommendation: verdict } })
    renderAt('/runs/run-1')
    expect(primaries().map((el) => el.getAttribute('data-run-primary'))).toEqual(['release-gate'])
    const gate = screen.getByRole('link', { name: 'Open release gate' })
    expect(gate).toHaveAttribute('href', '/release-gate/run-1')
    expect(gate).toHaveClass('btn-primary')
    expect(screen.queryByRole('button', { name: 'Analyse failures' })).toBeNull()
    // Analysing again is still there, in Analyse.
    expect(itemsOf('Analyse')).toEqual(expect.arrayContaining(['Trigger pipeline', 'Deep investigation', 'Refresh analysis']))
  })

  it('a run with nothing failed has nothing to analyse: its primary button is "Open release gate"', () => {
    hooks.useRun.mockReturnValue({ data: { ...RUN, status: 'PASSED', failed_tests: 0, broken_tests: 0, passed_tests: 6 } })
    renderAt('/runs/run-1')
    expect(primaries().map((el) => el.getAttribute('data-run-primary'))).toEqual(['release-gate'])
  })

  it('broken tests count as failures to analyse', () => {
    hooks.useRun.mockReturnValue({ data: { ...RUN, failed_tests: 0, broken_tests: 1 } })
    renderAt('/runs/run-1')
    expect(primaries().map((el) => el.getAttribute('data-run-primary'))).toEqual(['analyse'])
  })

  it('below QA engineer "Analyse failures" is shown disabled with the reason, and the menus keep what that role could do', async () => {
    const { usePermissions } = await import('@/hooks/usePermissions')
    vi.mocked(usePermissions).mockReturnValue({ isQaEngineer: false } as never)
    try {
      renderAt('/runs/run-1')
      const analyse = screen.getByRole('button', { name: 'Analyse failures' })
      expect(analyse).toBeDisabled()
      expect(analyse).toHaveAttribute('title', 'QA Engineer role required')
      fireEvent.click(analyse)
      expect(document.querySelector('[data-workflow-picker]')).toBeNull()
      // As in the former ⋯ menu for that role: no trigger items, the rest stay.
      expect(itemsOf('Analyse')).toEqual(['Refresh analysis', 'Compare to previous run', 'Release gate'])
      expect(itemsOf('Export')).toEqual(['Export PDF', 'Download evidence bundle', 'Export analysis history'])
    } finally {
      vi.mocked(usePermissions).mockReturnValue({ isQaEngineer: true } as never)
    }
  })

  it('"Ask AI about this run" is the last item of Analyse when Ask AI is available, with the question written', () => {
    aiMode.current = { analysis_mode: 'auto', ai_offline_mode: false, deep_investigation_enabled: true }
    hooks.useSWR.mockImplementation((key: unknown) => ({
      data: Array.isArray(key) && key[0] === 'feature-flag-status' && key[1] === 'ask_ai_chat' ? { enabled: true } : undefined,
      isLoading: false,
      error: undefined,
    }))
    renderAt('/runs/run-1')
    const items = itemsOf('Analyse')
    expect(items[items.length - 1]).toBe('Ask AI about this run')
    expect(screen.getByRole('menuitem', { name: 'Ask AI about this run' }).getAttribute('href')).toMatch(/^\/chat\?prompt=/)
    expect(itemsOf('Export')).not.toContain('Ask AI about this run')
  })

  it('without Ask AI the item is not offered (as before)', () => {
    renderAt('/runs/run-1')
    expect(itemsOf('Analyse')).not.toContain('Ask AI about this run')
  })

  it.each(['tests', 'analysis', 'changes', 'evidence', 'timing'])('links nowhere old on the %s tab', (tab) => {
    const { container } = renderAt(`/runs/run-1?tab=${tab}`)
    for (const link of Array.from(container.querySelectorAll('a[href]'))) {
      expect(link.getAttribute('href')).not.toMatch(/^\/runs\/[^/?]+\/intelligence|^\/deep-investigate\/|^\/agents\/run\//)
    }
  })
})
