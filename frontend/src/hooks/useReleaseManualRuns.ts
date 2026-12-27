/**
 * A release's test plan runs as its gate reads them (TM-5 X8), evaluated or
 * not. In its own module, so the factories that mock `useReleaseGate` keep
 * working. Read on demand, like the gate; a run changes on another page.
 */
import useSWR from 'swr'
import { releasesService } from '@/services/releasesService'

export function useReleaseManualRuns(releaseId: string) {
  return useSWR(['release-manual-runs', releaseId], () => releasesService.getManualRuns(releaseId), {
    revalidateOnFocus: false, shouldRetryOnError: false,
  })
}
