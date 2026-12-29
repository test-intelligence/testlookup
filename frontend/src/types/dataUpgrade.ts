/** TM-9: the data an upgrade brings into newer tables (`GET /api/v1/admin/maintenance/data-upgrades`). */

export type DataUpgradeName = 'test_plan_runs' | 'test_plan_history' | 'test_strategy_history' | 'requirements'

/** One run of a backfill or of a comparison, with its report. */
export interface DataBackfill {
  id: string
  name: string
  state: 'running' | 'finished' | 'failed'
  cursor: string | null
  report: Record<string, unknown>
  error: string | null
  started_at: string
  updated_at: string
  finished_at: string | null
}

export interface DataUpgrade {
  name: DataUpgradeName
  /** Plans, strategies or requirement links. */
  total: number
  /** How many of them the backfill has not reached. */
  waiting: number
  /** A backfill is at work now. */
  running: boolean
  /** One was cut off; starting it again goes on where it was. */
  stopped: boolean
  last_copy: DataBackfill | null
  /** The newest comparison of old and new. */
  last_check: DataBackfill | null
}

export interface DataUpgradeQueued {
  queued: boolean
  task_id: string
  task_name: string
}
