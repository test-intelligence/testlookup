import type { DataUpgrade, DataUpgradeName, DataUpgradeQueued } from '@/types/dataUpgrade'
import { getData, postData } from './http'

/** The card shows a refusal as the server's sentence, so the shared toast stays away. */
const QUIET = { suppressToast: true } as const

/**
 * TM-9: what an upgrade left to bring into the newer tables (instance ADMIN only).
 *
 * Every request path is written out in full (the SPA wire contract reads the quoted literals). Without
 * `dry_run=false` the backfills only count.
 */
export const dataUpgradeService = {
  list: () => getData<DataUpgrade[]>('/api/v1/admin/maintenance/data-upgrades'),

  /** Queue the comparison of old and new that otherwise runs every night. */
  compare: () => postData<DataUpgradeQueued>('/api/v1/admin/maintenance/data-upgrades/check', {}, QUIET),

  /** Queue one backfill. It goes on where an earlier one stopped, and writes nothing twice. */
  bringIn: (name: DataUpgradeName) => BRING_IN[name](),
}

const BRING_IN: Record<DataUpgradeName, () => Promise<DataUpgradeQueued>> = {
  test_plan_runs: () =>
    postData<DataUpgradeQueued>('/api/v1/admin/maintenance/backfill-test-plan-runs?dry_run=false', {}, QUIET),
  test_plan_history: () =>
    postData<DataUpgradeQueued>('/api/v1/admin/maintenance/backfill-test-plan-baselines?dry_run=false', {}, QUIET),
  test_strategy_history: () =>
    postData<DataUpgradeQueued>('/api/v1/admin/maintenance/backfill-test-strategy-baselines?dry_run=false', {}, QUIET),
  requirements: () =>
    postData<DataUpgradeQueued>('/api/v1/admin/maintenance/backfill-requirements?dry_run=false', {}, QUIET),
}
