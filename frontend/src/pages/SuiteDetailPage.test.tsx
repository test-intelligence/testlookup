/**
 * The suite page's Charts tab body, `SuiteChartsPanel` (`/suites/:id?tab=charts`;
 * the old `/coverage/suite` redirects there): the run history, the per-day pass
 * rate and the Wave 3 sections.
 *
 * Regression (2026-05-19): /coverage/suite had no per-day trend chart. The
 * ``testManagementService.getSuiteTrend`` call powers a stacked chart of
 * passed/failed/skipped/broken per day, gated on "at least one day with
 * run_count > 0".
 *
 * W25c HYG-01: the unrouted `/coverage/suite` page shell and its body
 * (`SuiteDetailBody`: KPI cards, per-test table, recent runs) are deleted. The
 * chart cases that rendered the shell are retargeted at `SuiteChartsPanel`, the
 * body the routed page mounts; the cases on the shell's own code went with it
 * (its `?days=` parsing, the 2026-05-19 days-selector bug, is now
 * `SuiteCasesPage`'s `useSuiteWindow`; its header's wrap; its KPI cards' stat
 * token: the routed KPI strip is `SuiteCasesPage`'s).
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { cloneElement, isValidElement, type ReactElement } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SUITE_CHART_HEIGHT, SuiteChartsPanel } from './SuiteDetailPage'
import { useSuiteDetail } from '@/hooks/useMetrics'

const mockGetSuiteTrend = vi.fn()

vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: {
    getSuiteTrend: (...args: unknown[]) => mockGetSuiteTrend(...args),
  },
}))

// ``useSuiteDetail`` is the body's primary fetch. Stub it to a
// stable summary so the body renders past the loading branch.
vi.mock('@/hooks/useMetrics', () => ({
  useSuiteDetail: vi.fn(() => ({
    data: {
      summary: {
        unique_tests: 12, total_executions: 100,
        passed: 80, failed: 15, pass_rate: 80, avg_duration_ms: 1234,
      },
      test_cases: [
        { test_fingerprint: 'fp1', test_name: 't1', class_name: 'C', runs: 5,
          passed: 4, failed: 1, skipped: 0, pass_rate: 80,
          last_status: 'PASSED', last_duration_ms: 100, last_run_date: null },
      ],
      recent_runs: [
        { run_id: 'r1', build_number: 'b1', run_date: '2026-05-13',
          passed: 9, failed: 1, skipped: 0, pass_rate: 90 },
        { run_id: 'r2', build_number: 'b2', run_date: '2026-05-14',
          passed: 8, failed: 2, skipped: 0, pass_rate: 80 },
      ],
    },
    isLoading: false,
    error: null,
  })),
}))

// Wave 3: the body's one mount of the composite, stubbed (its sections have
// their own tests): what the body passes it, and where it mounts.
vi.mock('@/components/reports/catalogue/SuiteDetailAdvanced', () => ({
  default: ({ days, suiteName }: { days: number; suiteName: string }) => (
    <div data-testid="suite-advanced" data-days={days} data-suite={suiteName} />
  ),
}))

vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: vi.fn((selector: (s: {
    activeProjectId: string; activeProject: null | { name: string }
  }) => unknown) => selector({ activeProjectId: 'proj-1', activeProject: { name: 'P' } })),
}))

// The charts are the kit's (VIZ-104), drawn by real Recharts. jsdom lays
// nothing out, so the ResponsiveContainer hands its chart a fixed size and
// the stacked columns and the time series really draw.
vi.mock('recharts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('recharts')>()
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactNode }) =>
      isValidElement(children)
        ? cloneElement(children as ReactElement<{ width?: number; height?: number }>, { width: 640, height: 220 })
        : null,
  }
})

/** The Charts tab body for the suite "Auth", a window and the suite's project (the routed page passes all three). */
function renderPanel(days = 30, projectId?: string) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <SuiteChartsPanel suiteName="Auth" days={days} projectId={projectId} />
      </MemoryRouter>
    </SWRConfig>,
  )
}

/** Three zero-filled days: one with no run, one ordinary, one with only skipped executions. */
const WEEK = [
  { date: '2026-05-12', run_count: 0, total_tests: 0,
    passed_count: 0, failed_count: 0, skipped_count: 0, broken_count: 0 },
  { date: '2026-05-13', run_count: 1, total_tests: 10,
    passed_count: 7, failed_count: 1, skipped_count: 1, broken_count: 1 },
  { date: '2026-05-14', run_count: 1, total_tests: 4,
    passed_count: 0, failed_count: 0, skipped_count: 4, broken_count: 0 },
]

/** The kit frame around a chart heading. */
const frameOf = (heading: HTMLElement) => heading.closest('[data-chart-frame]') as HTMLElement

/** The frame's table view, opened. */
function tableOf(frame: HTMLElement) {
  fireEvent.click(within(frame).getByRole('button', { name: 'View as table' }))
  const table = within(frame).getByRole('table', { name: /data table/i })
  const headers = within(table).getAllByRole('columnheader').map((th) => th.textContent ?? '')
  const row = (label: string) =>
    Array.from((within(table).getByRole('rowheader', { name: label }).parentElement as HTMLElement).querySelectorAll('td'), (td) => td.textContent)
  return { headers, row }
}

describe('SuiteChartsPanel — the run history and the per-day pass rate (regression)', () => {
  beforeEach(() => {
    mockGetSuiteTrend.mockReset()
  })

  it('renders the run-history bar chart when trend has runs', async () => {
    mockGetSuiteTrend.mockResolvedValue({
      suite_name: 'Auth', days: 30,
      points: [
        { date: '2026-05-13', run_count: 1, total_tests: 10,
          passed_count: 9, failed_count: 1, skipped_count: 0, broken_count: 0 },
        { date: '2026-05-14', run_count: 2, total_tests: 20,
          passed_count: 18, failed_count: 2, skipped_count: 0, broken_count: 0 },
      ],
    })

    renderPanel()

    await waitFor(() => expect(mockGetSuiteTrend).toHaveBeenCalled())
    expect(await screen.findByText(/Run history/)).toBeInTheDocument()
    // The summary line in the card header reports total runs +
    // executions across the window.
    expect(screen.getByText(/3 runs/i)).toBeInTheDocument()
  })

  it('hides the trend card when every day has run_count = 0', async () => {
    mockGetSuiteTrend.mockResolvedValue({
      suite_name: 'Auth', days: 30,
      points: [
        { date: '2026-05-13', run_count: 0, total_tests: 0,
          passed_count: 0, failed_count: 0, skipped_count: 0, broken_count: 0 },
      ],
    })

    renderPanel()

    await waitFor(() => expect(mockGetSuiteTrend).toHaveBeenCalled())
    expect(screen.queryByText(/Run history/)).not.toBeInTheDocument()
  })

  it('draws the run history as four statuses — Skipped and Broken no longer share a colour', async () => {
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: WEEK })
    renderPanel()
    const frame = frameOf(await screen.findByRole('heading', { level: 3, name: 'Run history — last 30 days' }))
    const legend = Array.from(frame.querySelectorAll('[data-chart-legend] li'), (li) => li.textContent)
    expect(legend).toEqual(['Passed', 'Failed', 'Broken', 'Skipped'])
    const fillOf = (status: string) =>
      frame.querySelector(`[data-legend-status="${status}"] [data-legend-swatch]`)?.getAttribute('fill')
    const patternColour = (status: string) =>
      frame.querySelector(`pattern[id="${(fillOf(status) ?? '').slice(5, -1)}"] rect`)?.getAttribute('fill')
    expect(patternColour('skipped')).toBe('var(--status-skipped)')
    expect(patternColour('broken')).toBe('var(--status-broken)')
    // A day without a run is a MEASURED zero: in the table, 0 — not a gap.
    const { row } = tableOf(frame)
    expect(row('May 12')).toEqual(['0', '0', '0', '0', '0'])
    expect(row('May 13')).toEqual(['7', '1', '1', '1', '10'])
  })

  it('draws the pass rate PER DAY over the same window, a day with nothing evaluated as a gap', async () => {
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: WEEK })
    renderPanel()
    const frame = frameOf(await screen.findByRole('heading', { level: 3, name: 'Pass rate trend — last 30 days' }))
    // Per day, not per run: the old heading counted runs.
    expect(screen.queryByText(/Last \d+ Runs/i)).toBeNull()
    const { headers, row } = tableOf(frame)
    expect(headers[0]).toBe('Day (UTC)')
    // 7 passed of 9 evaluated (skipped is outside the rate).
    expect(row('2026-05-13')[0]).toBe('77.78')
    // No run that day: no pass rate — "—", never 0 %.
    expect(row('2026-05-12')[0]).toBe('—')
    // Only skipped that day: nothing evaluated, so no pass rate either.
    expect(row('2026-05-14')[0]).toBe('—')
    expect(frame.querySelector('[data-chart-gap-note]')?.textContent).toMatch(/^2 days have no pass rate/)
  })

  // R2 F7: a suite that runs every other day has no two adjacent days with a
  // rate, so the chart is a row of dots under a legend that shows a line. The
  // dots are not joined across a day without runs (that would draw a trend
  // through days nobody measured, as Trends does not either), so the card says
  // what each dot is, in words a sighted reader sees.
  it('says each point is a day with runs, and a day without runs a gap', async () => {
    const alternate = Array.from({ length: 6 }, (_, i) => ({
      date: `2026-05-1${i}`,
      run_count: i % 2 === 0 ? 1 : 0,
      total_tests: i % 2 === 0 ? 10 : 0,
      passed_count: i % 2 === 0 ? 9 : 0,
      failed_count: i % 2 === 0 ? 1 : 0,
      skipped_count: 0,
      broken_count: 0,
    }))
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: alternate })
    renderPanel()
    const frame = frameOf(await screen.findByRole('heading', { level: 3, name: 'Pass rate trend — last 30 days' }))
    expect(within(frame).getByText('One point per day with runs · a day without runs is a gap, never 0%')).toBeVisible()
  })

  it('draws no chart tooltip in a fixed dark slate: the page carries no colour literal', async () => {
    const { default: source } = await import('./SuiteDetailPage.tsx?raw')
    expect(source).not.toMatch(/#[0-9a-f]{6}\b|#[0-9a-f]{3}\b/i)
    expect(source).not.toMatch(/from 'recharts'/)
  })

})

// ── VIZ-106 / VIZ-408 (Wave 2.6) ────────────────────────────────────────────
//
// Both frames rise to the 240 px floor. The pass-rate frame carries the trend
// overlays and the zoom — and only that frame. Since Phase D (S3) the page
// asks no flag: there is no flag-off frame and no pending placeholder.

describe('SuiteChartsPanel — Wave 2.6', () => {
  const bodyHeight = (frame: HTMLElement) =>
    (frame.querySelector('[data-chart-body]') as HTMLElement).style.minHeight

  beforeEach(() => {
    mockGetSuiteTrend.mockReset()
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: WEEK })
  })

  async function frames() {
    const history = frameOf(await screen.findByRole('heading', { level: 3, name: 'Run history — last 30 days' }))
    const passRate = frameOf(await screen.findByRole('heading', { level: 3, name: 'Pass rate trend — last 30 days' }))
    return { history, passRate }
  }

  it('both frames are 240 px tall', async () => {
    renderPanel()
    const { history, passRate } = await frames()
    expect(SUITE_CHART_HEIGHT).toBe(240)
    expect(bodyHeight(history)).toBe('240px')
    expect(bodyHeight(passRate)).toBe('240px')
  })

  it('the pass-rate frame has the overlays and the zoom, inside its catalogue section; the run history does not', async () => {
    renderPanel()
    const { history, passRate } = await frames()
    const section = document.querySelector('[data-catalogue-section="suite-pass-rate"]') as HTMLElement
    expect(section).toContainElement(passRate)
    expect(document.querySelectorAll('[data-catalogue-section]')).toHaveLength(1)
    expect(passRate.querySelector('[data-trend-controls]')).toBeTruthy()
    expect(passRate.querySelector('[data-chart-brush]')).toBeTruthy()
    // No "apply as window" on the suite's pass rate.
    expect(within(passRate).queryByRole('button', { name: /apply/i })).toBeNull()
    expect(history.querySelector('[data-trend-controls]')).toBeNull()
    expect(history.querySelector('[data-chart-brush]')).toBeNull()
  })
})

// ── Wave 3 (VIZ-501 test x run, VIZ-506 scatter) ───────────────────────────
//
// ONE mount of the lazy composite, unconditional since Phase D (S3); the
// composite reads the advanced flag itself.

describe('SuiteChartsPanel — Wave 3 advanced sections', () => {
  beforeEach(() => {
    mockGetSuiteTrend.mockReset()
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: WEEK })
  })

  it('mounted once, with the window and its one suite, after the charts', async () => {
    renderPanel(14)
    const advanced = await screen.findByTestId('suite-advanced')
    expect(screen.getAllByTestId('suite-advanced')).toHaveLength(1)
    expect(advanced).toHaveAttribute('data-days', '14')
    expect(advanced).toHaveAttribute('data-suite', 'Auth')
    const passRate = await screen.findByRole('heading', { level: 3, name: 'Pass rate trend — last 14 days' })
    expect(passRate.compareDocumentPosition(advanced) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('waits for the trend read too: the sections first mount below both charts, never straight under the header', async () => {
    // The detail read has answered and the trend has not. Mounted now, the sections would sit where the charts are
    // about to go: the heatmap's lazy box inside the near margin mounts and asks at once, then the charts push it down.
    let answer: (value: unknown) => void = () => undefined
    mockGetSuiteTrend.mockReturnValue(new Promise((resolve) => { answer = resolve }))
    renderPanel(14)
    expect(screen.queryByTestId('suite-advanced')).toBeNull()
    expect(screen.queryByText('No data for this suite')).toBeNull()
    answer({ suite_name: 'Auth', days: 14, points: WEEK })
    const advanced = await screen.findByTestId('suite-advanced')
    const passRate = screen.getByRole('heading', { level: 3, name: 'Pass rate trend — last 14 days' })
    expect(passRate.compareDocumentPosition(advanced) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('a failed trend read still mounts the sections, without the two charts', async () => {
    mockGetSuiteTrend.mockRejectedValue(new Error('trend down'))
    renderPanel()
    expect(await screen.findByTestId('suite-advanced')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 3, name: /^Run history/ })).toBeNull()
  })
})

// ── UX redesign P4: the body, extracted ─────────────────────────────────────
//
// `/coverage/suite` redirects to the suite page's Charts tab, which renders
// `SuiteChartsPanel`: the charts and the Wave 3 sections, and none of what the
// suite page shows elsewhere (its KPI strip, its Tests tab's per-test rows, its
// Runs tab's recent runs).

describe('SuiteChartsPanel — the suite page Charts tab', () => {
  beforeEach(() => {
    mockGetSuiteTrend.mockReset()
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: WEEK })
  })

  it('the run history (the primary content), the per-day pass rate and the Wave 3 sections, for its suite and window', async () => {
    renderPanel(14)
    const history = frameOf(await screen.findByRole('heading', { level: 3, name: 'Run history — last 14 days' }))
    expect(await screen.findByRole('heading', { level: 3, name: 'Pass rate trend — last 14 days' })).toBeInTheDocument()
    const primaries = document.querySelectorAll('[data-primary]')
    expect(primaries).toHaveLength(1)
    expect(primaries[0]).toContainElement(history)
    const advanced = screen.getByTestId('suite-advanced')
    expect(advanced).toHaveAttribute('data-days', '14')
    expect(advanced).toHaveAttribute('data-suite', 'Auth')
    expect(mockGetSuiteTrend).toHaveBeenCalledWith('Auth', expect.anything(), 14)
  })

  it("reads the runs and the pass rate in the suite's own project, not in the selected one", async () => {
    renderPanel(14, 'proj-9')
    await screen.findByRole('heading', { level: 3, name: /^Run history/ })
    expect(useSuiteDetail).toHaveBeenLastCalledWith('Auth', 14, { projectId: 'proj-9' })
    expect(mockGetSuiteTrend.mock.calls).toEqual([['Auth', 'proj-9', 14]])
  })

  it('none of the body the suite page shows in its other places: no KPI cards, per-test table or recent runs', async () => {
    renderPanel()
    await screen.findByRole('heading', { level: 3, name: /^Run history/ })
    expect(screen.queryByText('Unique Tests')).toBeNull()
    expect(screen.queryByRole('heading', { name: /^Test Cases/ })).toBeNull()
    expect(screen.queryByRole('heading', { name: /^Recent Runs/ })).toBeNull()
    // No page chrome: the suite page has the one header.
    expect(document.querySelector('[data-page-header]')).toBeNull()
    expect(screen.queryByRole('button', { name: '7d' })).toBeNull()
  })

  it('a window with nothing in it: the empty state, no chart', async () => {
    mockGetSuiteTrend.mockResolvedValue({ suite_name: 'Auth', days: 30, points: [] })
    const original = vi.mocked(useSuiteDetail).getMockImplementation()
    vi.mocked(useSuiteDetail).mockReturnValue({
      data: { summary: { unique_tests: 0, total_executions: 0, passed: 0, failed: 0, pass_rate: 0, avg_duration_ms: null }, test_cases: [], recent_runs: [] },
      isLoading: false,
      error: null,
    } as unknown as ReturnType<typeof useSuiteDetail>)
    try {
      renderPanel()
      expect(await screen.findByText('No data for this suite')).toBeInTheDocument()
      expect(screen.queryByTestId('suite-advanced')).toBeNull()
      expect(document.querySelector('[data-primary]')).toBeNull()
    } finally {
      if (original) vi.mocked(useSuiteDetail).mockImplementation(original)
    }
  })
})
