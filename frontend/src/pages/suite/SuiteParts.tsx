/**
 * The cells and the runs table the suite page's tabs share with the former
 * `/coverage/suite` body (`SuiteDetailPage`), moved here in UX redesign P4 so
 * the suite page can draw them without importing the chart page.
 */
import { Link } from 'react-router-dom'
import { AlertTriangle, Calendar } from 'lucide-react'
import { clsx } from 'clsx'
import type { SuiteDetailRun } from '@/types/analytics'
import type { SuiteHistoryPoint } from '@/types/executionMetrics'
import { formatDuration } from '@/utils/formatters'
import { formatSuiteDate } from './format'

/** A pass rate as a bar and a number, its hue by band (>= 90 passed, >= 70 broken, else failed). */
export function PassRateBar({ rate }: { rate: number }) {
  const fill = rate >= 90 ? 'var(--status-passed)' : rate >= 70 ? 'var(--status-broken)' : 'var(--status-failed)'
  const ink = rate >= 90 ? 'var(--status-passed-ink)' : rate >= 70 ? 'var(--status-broken-ink)' : 'var(--status-failed-ink)'
  return (
    <div className="flex items-center gap-2">
      <div className="flex-1 h-1.5 bg-[var(--color-bg-hover)] rounded-full overflow-hidden">
        <div
          className="h-full rounded-full transition-all"
          style={{ width: `${Math.min(rate, 100)}%`, backgroundColor: fill }}
        />
      </div>
      <span className="text-xs font-mono font-semibold w-12 text-right" style={{ color: ink }}>
        {Number(rate).toFixed(1)}%
      </span>
    </div>
  )
}

/** A test's latest result (PASSED / FAILED / BROKEN / SKIPPED), the word in its status hue. */
export function LastStatusBadge({ status }: { status: string }) {
  const s = (status || '').toUpperCase()
  const cls =
    s === 'PASSED'  ? 'bg-[var(--status-passed-bg)] text-[var(--status-passed-ink)] ring-[var(--status-passed-bd)]' :
    s === 'FAILED'  ? 'bg-[var(--status-failed-bg)] text-[var(--status-failed-ink)] ring-[var(--status-failed-bd)]' :
    s === 'BROKEN'  ? 'bg-[var(--status-broken-bg)] text-[var(--status-broken-ink)] ring-[var(--status-broken-bd)]' :
    s === 'SKIPPED' ? 'bg-[var(--status-skipped-bg)] text-[var(--status-skipped-ink)] ring-[var(--status-skipped-bd)]' :
                      'bg-[var(--color-bg-card)]/10 text-[var(--color-text-muted)] ring-[var(--color-border)]/20'
  return (
    <span className={clsx('inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ring-1 ring-inset', cls)}>
      {s}
    </span>
  )
}

/** The "Flaky" pill beside a test name (the analytics' own flag: 3+ runs, 5-95 % failing). */
export function FlakyPill() {
  return (
    <span className="flex-shrink-0 inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-xs font-medium bg-[var(--status-flaky-bg)] text-[var(--status-flaky-ink)] ring-1 ring-inset ring-[var(--status-flaky-bd)]">
      <AlertTriangle aria-hidden="true" className="h-3 w-3" />
      Flaky
    </span>
  )
}

/**
 * EXEC-04b: each run's execution of THIS suite (`/analytics/execution/suite-history`),
 * by run id, for the Wall-clock column. `loading` / `failed` say why a run has
 * no entry yet, so a missing figure is never shown as a measured one.
 */
export interface RunWallClocks {
  byRun: ReadonlyMap<string, SuiteHistoryPoint>
  loading: boolean
  failed: boolean
}

/** The words of a Wall-clock cell the report did not carry (never the summed time, never 0). */
export const WALL_NOT_REPORTED = 'not reported'

/**
 * One run's Wall-clock cell: the suite's wall clock in that run; "not
 * reported" when the run's report carried no timestamps (its summed time, which
 * is known, is in the tooltip — it is not a wall clock); "—" while the
 * history loads, when it could not be read, or for a run it does not cover.
 */
export function WallClockCell({ runId, wallClocks }: { runId: string; wallClocks: RunWallClocks }) {
  const point = wallClocks.byRun.get(runId)
  if (!point) {
    const why = wallClocks.loading
      ? 'Loading the suite execution times'
      : wallClocks.failed
        ? 'The suite execution times could not be loaded'
        : 'No execution record of this suite for this run yet'
    return (
      <td data-wall-clock="" className="td text-right text-xs text-[var(--color-text-muted)]" title={why}>
        —
      </td>
    )
  }
  if (point.wall_ms === null) {
    const summed = point.summed_ms === null ? '' : ` Test time (summed): ${formatDuration(point.summed_ms)}.`
    return (
      <td
        data-wall-clock="not-reported"
        className="td text-right text-xs text-[var(--color-text-muted)]"
        title={`This run's report carried no timestamps, so the suite's wall clock is not known.${summed}`}
      >
        {WALL_NOT_REPORTED}
      </td>
    )
  }
  return (
    <td
      data-wall-clock="measured"
      className="td text-right tabular-nums text-xs text-[var(--color-text-secondary)]"
      title={point.summed_ms === null ? undefined : `Test time (summed): ${formatDuration(point.summed_ms)}`}
    >
      {formatDuration(point.wall_ms)}
    </td>
  )
}

/**
 * The suite's most recent runs in the window, with this suite's counts in each
 * (a run can hold several suites). The server returns the newest few, not
 * every run, so the heading counts the rows shown. With `wallClocks`
 * (EXEC-04b) a Wall-clock column says how long this suite took in each run.
 */
export function RecentRunsTable({
  runs,
  primary = false,
  wallClocks,
}: {
  runs: readonly SuiteDetailRun[]
  primary?: boolean
  wallClocks?: RunWallClocks
}) {
  return (
    <div className="card" data-primary={primary ? '' : undefined} data-suite-recent-runs="">
      <div className="flex items-center gap-2 mb-4">
        <Calendar aria-hidden="true" className="h-4 w-4 text-[var(--color-text-muted)]" />
        <h3 className="text-sm font-semibold text-[var(--color-text)]">
          Recent Runs ({runs.length})
        </h3>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr>
              <th className="th text-left">Build</th>
              <th className="th text-right">Date</th>
              <th className="th text-right text-[var(--status-passed-ink)]">Passed</th>
              <th className="th text-right text-[var(--status-failed-ink)]">Failed</th>
              <th className="th text-right text-[var(--status-skipped-ink)]">Skipped</th>
              <th className="th min-w-[160px]">Pass Rate</th>
              {wallClocks ? (
                <th className="th text-right" title="How long this suite took on the clock in the run (not the summed test time)">
                  Wall clock
                </th>
              ) : null}
              <th className="th text-left">Run</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.test_run_id} className="table-row">
                <td className="td font-mono text-[var(--color-text-secondary)] text-xs">{r.build_number ?? '—'}</td>
                <td className="td text-right text-xs text-[var(--color-text-muted)]">{formatSuiteDate(r.run_date)}</td>
                <td className="td text-right tabular-nums text-[var(--status-passed-ink)]">{r.passed}</td>
                <td className="td text-right tabular-nums text-[var(--status-failed-ink)]">{r.failed}</td>
                <td className="td text-right tabular-nums text-[var(--status-skipped-ink)]">{r.skipped}</td>
                <td className="td w-44">
                  <PassRateBar rate={Number(r.pass_rate ?? 0)} />
                </td>
                {wallClocks ? <WallClockCell runId={r.test_run_id} wallClocks={wallClocks} /> : null}
                <td className="td">
                  <Link
                    to={`/runs/${r.test_run_id}`}
                    className="text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] transition-colors"
                  >
                    View run →
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
