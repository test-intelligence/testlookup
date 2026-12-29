/** TM-9: answers of `GET /admin/maintenance/data-upgrades`, shared by the vitests and the browser specs. */
import type { DataBackfill, DataUpgrade, DataUpgradeName } from '@/types/dataUpgrade'

const NAMES: DataUpgradeName[] = ['test_plan_runs', 'test_plan_history', 'test_strategy_history', 'requirements']

/** One finished run that started and ended at `at`. */
export function backfillRun(id: string, name: string, at: string, report: Record<string, unknown>, more: Partial<DataBackfill> = {}): DataBackfill {
  return { id, name, state: 'finished', cursor: null, report, error: null, started_at: at, updated_at: at, finished_at: at, ...more }
}

/** Right after an upgrade from 0.1.1: nothing was brought in, nothing was compared. */
export function upgradeWaiting(): DataUpgrade[] {
  const counts: Record<DataUpgradeName, [number, number]> = {
    test_plan_runs: [30, 24], test_plan_history: [30, 30], test_strategy_history: [6, 6], requirements: [226, 226],
  }
  return NAMES.map((name) => ({
    name, total: counts[name][0], waiting: counts[name][1], running: false, stopped: false, last_copy: null, last_check: null,
  }))
}

/** Everything was brought in at `at`, and compared then without a difference. */
export function upgradeDone(at: string): DataUpgrade[] {
  const reports: Record<DataUpgradeName, Record<string, unknown>> = {
    test_plan_runs: { plans: 24, results: 1044, latest_only: 80, waiting: 0 },
    test_plan_history: { written: 30, batches: 1, waiting: 0 },
    test_strategy_history: { written: 6, batches: 1, waiting: 0 },
    requirements: { written: 226, requirements: 22, batches: 1, waiting: 0 },
  }
  const checked: Record<DataUpgradeName, number> = {
    test_plan_runs: 24, test_plan_history: 30, test_strategy_history: 6, requirements: 226,
  }
  return upgradeWaiting().map((kind) => ({
    ...kind,
    waiting: 0,
    last_copy: backfillRun(`copy-${kind.name}`, kind.name, at, reports[kind.name]),
    last_check: backfillRun(`check-${kind.name}`, `${kind.name}_parity`, at, { checked: checked[kind.name], drift: 0, waiting: 0, sample: [] }),
  }))
}

/** As `upgradeDone`, but every kind differs somewhere, and the plans' backfill was cut off. */
export function upgradeWithDifferences(at: string): DataUpgrade[] {
  const found: Record<DataUpgradeName, { drift: number; sample: Record<string, unknown>[] }> = {
    test_plan_runs: {
      drift: 3,
      sample: [
        { plan_id: 'p1', plan_item_id: 'i1', test_case: 'Pay with a saved card', plan_shows: 'passed', run_holds: 'failed' },
        { plan_id: 'p1', plan_item_id: 'i2', test_case: null, plan_shows: 'blocked', run_holds: 'not_run' },
      ],
    },
    test_plan_history: { drift: 1, sample: [{ id: 'p1', name: 'Checkout release plan' }] },
    test_strategy_history: { drift: 0, sample: [] },
    requirements: { drift: 1, sample: [{ id: 'l1', name: 'Pay with a saved card', key: 'PAY-1', record_key: 'PAY-2' }] },
  }
  return upgradeDone(at).map((kind) => ({
    ...kind,
    ...(kind.name === 'test_plan_runs'
      ? { waiting: 2, stopped: true, last_copy: backfillRun('copy-stopped', kind.name, at, { plans: 22, results: 960 }, { state: 'running', finished_at: null }) }
      : {}),
    last_check: backfillRun(`check-${kind.name}`, `${kind.name}_parity`, at, { ...kind.last_check?.report, ...found[kind.name] }),
  }))
}
