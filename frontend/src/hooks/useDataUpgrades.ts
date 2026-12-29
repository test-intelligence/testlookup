import useSWR, { unstable_serialize, useSWRConfig } from 'swr'

import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { dataUpgradeService } from '@/services/dataUpgradeService'
import type { DataUpgrade } from '@/types/dataUpgrade'

/** The list's SWR key. */
export const DATA_UPGRADES_KEY = ['data-upgrades'] as const

/**
 * TM-9: the kinds of data an upgrade brings in, for the card on /settings/storage.
 *
 * Re-read every `REFRESH_INTERVALS.ACTIVE` (15 s) only while a backfill runs, or while `awaiting` says that the card
 * queued something the list does not show yet. The interval is a number computed from the cached list on every
 * render, not SWR's function form, which never re-arms after it once answered 0 (`useSuiteParity`).
 */
export function useDataUpgrades(awaiting: (list: DataUpgrade[] | undefined) => boolean) {
  const { cache } = useSWRConfig()
  const cached = cache.get(unstable_serialize(DATA_UPGRADES_KEY))?.data as DataUpgrade[] | undefined
  const busy = awaiting(cached) || (cached ?? []).some((kind) => kind.running)
  return useSWR<DataUpgrade[]>(DATA_UPGRADES_KEY, () => dataUpgradeService.list(), {
    refreshInterval: busy ? REFRESH_INTERVALS.ACTIVE : 0,
    revalidateOnFocus: false,
  })
}
