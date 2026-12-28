/** TM-6 L2 — one project's shared steps, one of them with its test cases, and its versions. */
import useSWR from 'swr'
import { sharedStepsService } from '@/services/sharedStepsService'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import type { SharedStepsDetail, SharedStepsList, SharedStepsVersion } from '@/types/test-library'
import { appMutate } from '@/utils/swrCacheMutate'

const LIST = 'tm-shared-steps'
const ONE = 'tm-shared-steps-one'
const VERSIONS = 'tm-shared-steps-versions'
const OPTIONS = { revalidateOnFocus: false } as const

/** Asks nothing for All Projects (shared steps are per project) and while `enabled` is false. */
export function useSharedStepsList(projectId: string | null | undefined, enabled = true) {
  return useSWR<SharedStepsList>(
    enabled && projectId && projectId !== ALL_PROJECTS_ID ? [LIST, projectId] : null,
    ([, id]: [string, string]) => sharedStepsService.list(id),
    OPTIONS,
  )
}

export function useSharedStepsDetail(id: string | null) {
  return useSWR<SharedStepsDetail>(id ? [ONE, id] : null, ([, one]: [string, string]) => sharedStepsService.get(one), OPTIONS)
}

export function useSharedStepsVersions(id: string | null) {
  return useSWR<SharedStepsVersion[]>(id ? [VERSIONS, id] : null, ([, one]: [string, string]) => sharedStepsService.versions(one), OPTIONS)
}

/** Read the shared steps on the page again. `gone`: the ones that were deleted, which nothing may ask for. */
export function refreshSharedSteps(gone?: string) {
  return appMutate((key) => Array.isArray(key) && (key[0] === LIST || ((key[0] === ONE || key[0] === VERSIONS) && key[1] !== gone)))
}
