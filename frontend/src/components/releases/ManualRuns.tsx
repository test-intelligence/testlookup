/**
 * The release's test plan runs, beside its verdict (TM-5 X8): per plan and
 * environment the newest run and how it came out. They are for information
 * unless the project's gate policy makes them count, and the panel says which.
 * Nothing is drawn where test plan runs are off.
 */
import { Link } from 'react-router-dom'
import { useReleaseManualRuns } from '@/hooks/useReleaseManualRuns'
import { MANUAL_RUNS_ADVISORY, MANUAL_RUNS_BLOCKING, MANUAL_RUNS_MORE, MANUAL_RUNS_STALE, NO_MANUAL_RUNS, closedSince, manualRunText } from './manualRunsModel'

export default function ManualRuns({ releaseId, decidedAt }: { releaseId: string; decidedAt: string | null }) {
  const { data, error } = useReleaseManualRuns(releaseId)
  if (data && !data.enabled) return null
  return (
    <div data-gate-manual-runs="">
      <h4 className="text-xs font-semibold text-[var(--color-text)] mb-1">Test plan runs</h4>
      <div className="space-y-1 text-xs text-[var(--color-text-secondary)]">
        {error ? <p>The test plan runs could not be loaded.</p>
          : !data ? <p>Reading the test plan runs…</p>
            : data.runs.length === 0 ? <p>{NO_MANUAL_RUNS}</p>
              : (
                <>
                  <p className="text-[var(--color-text-muted)]" data-manual-runs-blocking={data.blocking}>
                    {data.blocking ? MANUAL_RUNS_BLOCKING : MANUAL_RUNS_ADVISORY}
                  </p>
                  <ul aria-label="Test plan runs" className="max-h-64 space-y-0.5 overflow-y-auto">
                    {data.runs.map((run) => (
                      <li key={run.run_id} className="[overflow-wrap:anywhere]">
                        <Link className="font-medium text-[var(--color-text)] hover:underline" to={`/test-management?tab=plans&planRun=${run.run_id}`}>
                          {run.plan_name}, {run.name}
                        </Link>
                        {' '}{manualRunText(run)}
                      </li>
                    ))}
                  </ul>
                  {data.truncated && <p className="text-[var(--color-text-muted)]">{MANUAL_RUNS_MORE}</p>}
                  {data.blocking && closedSince(data.runs, decidedAt) && <p data-manual-runs-stale="">{MANUAL_RUNS_STALE}</p>}
                </>
              )}
      </div>
    </div>
  )
}
