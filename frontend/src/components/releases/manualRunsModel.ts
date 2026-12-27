/** The words about a release's test plan runs (TM-5 X8). Pure. */
import { progressText } from '@/pages/test-management/planRunsModel'
import type { ReleaseManualRun } from '@/types/releases'

export const MANUAL_RUNS_ADVISORY = 'For information: the gate policy does not count them.'
export const MANUAL_RUNS_BLOCKING =
  'The gate policy counts them: a failed or blocked test case blocks the release, and a run that is open or not finished leaves it not evaluated.'
export const NO_MANUAL_RUNS = 'No test plan run names this release.'
export const MANUAL_RUNS_MORE = 'This release has more test plan runs than are listed here.'
export const MANUAL_RUNS_STALE = 'A run was closed after this verdict. Evaluate the gate again to count it.'

/** `(Staging, closed) 4 of 4 run: 3 passed, 1 failed`, as the gate's reasons name a run. */
export function manualRunText(run: ReleaseManualRun): string {
  return `(${run.environment_name ? `${run.environment_name}, ` : ''}${run.state}) ${progressText(run.counts)}`
}

/** Whether a run was closed after the recorded verdict, which then did not see its results. */
export function closedSince(runs: ReleaseManualRun[], decidedAt: string | null): boolean {
  if (!decidedAt) return false
  const decided = new Date(decidedAt).getTime()
  return runs.some((run) => run.closed_at !== null && new Date(run.closed_at).getTime() > decided)
}
