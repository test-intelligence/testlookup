/** TM-7 reads: the coverage matrix, one requirement, the retired ones, and where keys are looked up. */
import useSWR from 'swr'
import { requirementsService } from '@/services/requirementsService'
import type { RequirementLookup, RequirementMatrixParams } from '@/types/requirements'
import { appMutate } from '@/utils/swrCacheMutate'

const OPTS = { revalidateOnFocus: false } as const

/** While the filters change, the page before stays on the screen. */
export function useRequirementMatrix(projectId: string | null, params: RequirementMatrixParams) {
  return useSWR(
    projectId ? ['tm-requirement-matrix', projectId, params] : null,
    () => requirementsService.matrix(projectId as string, params),
    { ...OPTS, keepPreviousData: true },
  )
}

/** One requirement by its key, with its test cases; no data stays from the one opened before. */
export function useRequirementItem(projectId: string, key: string, scope: Pick<RequirementMatrixParams, 'release_id' | 'baseline_id'>) {
  return useSWR(
    ['tm-requirement-matrix', projectId, 'one', key, scope],
    () => requirementsService.matrix(projectId, { ...scope, key, size: 1 }),
    OPTS,
  )
}

export function useRequirement(id: string | null | undefined) {
  return useSWR(id ? ['tm-requirement', id] : null, () => requirementsService.get(id as string), OPTS)
}

export function useRetiredRequirements(projectId: string, page: number, size: number) {
  return useSWR(
    ['tm-requirements-retired', projectId, page, size],
    () => requirementsService.list(projectId, { status: 'retired', page, size }),
    { ...OPTS, keepPreviousData: true },
  )
}

/** `everySeconds` while a look-up is awaited, so its answer is seen without a reload; `onAnswer` gets each one read. */
export function useRequirementLookup(projectId: string, everySeconds = 0, onAnswer?: (lookup: RequirementLookup) => void) {
  return useSWR<RequirementLookup>(
    ['tm-requirement-lookup', projectId],
    () => requirementsService.lookup(projectId),
    { ...OPTS, refreshInterval: everySeconds * 1000, onSuccess: onAnswer },
  )
}

const KEYS = [
  'tm-requirement-matrix', 'tm-requirement', 'tm-requirements-retired', 'tm-requirement-lookup',
  'tm-case-requirements', 'tm-traceability-gaps', 'tm-library-health',
]

/** Read again whatever shows a requirement (after a write, or a look-up that finished). */
export function refreshRequirements() {
  return appMutate((key) => Array.isArray(key) && KEYS.includes(String(key[0])))
}
