import useSWR from 'swr'
import { testManagementService } from '@/services/testManagementService'
import { useProjectStore } from '@/store/projectStore'
import type { SignedKind } from '@/types/test-management'

/** The project's own setting (Projects > Edit). Off for a project this page has not read. */
export function useSignaturesRequired(projectId: string | null | undefined): boolean {
  return useProjectStore((s) => (s.projects ?? []).find((project) => project.id === projectId)?.require_electronic_signatures === true)
}

/** The electronic signatures on one item, newest first. `revision` changes with the item, so its signatures are read again. */
export function useSignatures(kind: SignedKind, id: string, revision: string | number) {
  return useSWR(
    ['tm-signatures', kind, id, revision],
    () => testManagementService.listSignatures(kind, id),
    { keepPreviousData: true, shouldRetryOnError: false },
  )
}

/** What closing the run now would sign. Read when the form opens, and never from an earlier read. */
export function usePlanRunSignOff(runId: string, enabled: boolean) {
  return useSWR(
    enabled ? ['tm-run-sign-off', runId] : null,
    () => testManagementService.getPlanRunSignOff(runId),
    { revalidateOnFocus: false, shouldRetryOnError: false, dedupingInterval: 0 },
  )
}
