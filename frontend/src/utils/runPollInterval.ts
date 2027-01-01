import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { isRunInProgress } from './runPassRate'

export interface PolledRun {
  status?: string | null
  end_time?: string | null
  created_at?: string | null
}

/** How long after a run ends its totals, categories and analysis may still be written. */
const RUN_SETTLES_WITHIN = 5 * 60_000

/**
 * How often an open run page reads its run again: often while results or analysis still arrive, then once a
 * minute (issue 1015: a run finished long ago was read every 5 seconds for as long as its page was open).
 */
export function runPollInterval(run?: PolledRun | null): number {
  if (!run || isRunInProgress(run.status)) return REFRESH_INTERVALS.REALTIME
  const changedAt = Math.max(...[run.end_time, run.created_at].map((at) => Date.parse(at ?? '') || 0))
  return Date.now() - changedAt < RUN_SETTLES_WITHIN ? REFRESH_INTERVALS.REALTIME : REFRESH_INTERVALS.BACKGROUND
}
