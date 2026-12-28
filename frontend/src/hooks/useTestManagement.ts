import useSWR from 'swr'
import { testManagementService, usersService } from '@/services/testManagementService'
import type { AuditLogParams, UserSummary } from '@/services/testManagementService'
import type {
  DuplicateBand,
  DuplicateCandidateStatus,
  TestBaselineChange,
  TestBaselineItemState,
  TestBaselineSource,
  TestCaseEvidenceGapKind,
} from '@/types/test-management'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import { useActiveProjectId, useProjectScopedSWR } from './useProjectScopedSWR'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { appMutate } from '@/utils/swrCacheMutate'

/**
 * Revalidate every `tm-cases` roll, whatever its params.
 *
 * `useTestCases` is called with three different param sets on this page, and
 * three param sets are three different SWR keys. The page already knew that in
 * one place — `handleRefresh` deliberately pairs the table with the
 * library-health roll — but the Reviews tab's `mutateReviews` only refreshed
 * its own two queues, so acting on a review left the "N awaiting review"
 * headline, the verdict ribbon and the blocker line computed from a roll
 * nobody had invalidated.
 *
 * `appMutate`, not the `swr` module's mutate: this app supplies its own cache
 * provider (see `utils/swrCacheMutate`).
 */
export function refreshTestCases() {
  return appMutate((key) => Array.isArray(key) && key[0] === 'tm-cases')
}


/** `enabled` false asks nothing yet (the caller does not know its filters). */
export function useTestCases(params?: Record<string, unknown>, enabled = true) {
  return useProjectScopedSWR(
    'tm-cases',
    (projectId) => testManagementService.listCases(projectId, params),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [params],
    enabled,
  )
}

export function useTestCase(id?: string) {
  return useSWR(
    id ? ['tm-case', id] : null,
    () => testManagementService.getCase(id as string),
    { refreshInterval: 0 }
  )
}

export function useTestCaseHistory(id?: string) {
  return useSWR(
    id ? ['tm-case-history', id] : null,
    () => testManagementService.getCaseHistory(id as string),
    { refreshInterval: 0 }
  )
}

export function useTestCaseReviews(id?: string) {
  return useSWR(
    id ? ['tm-case-reviews', id] : null,
    () => testManagementService.getCaseReviews(id as string),
    { refreshInterval: REFRESH_INTERVALS.POLLING }
  )
}

export function useTestCaseComments(id?: string) {
  return useSWR(
    id ? ['tm-case-comments', id] : null,
    () => testManagementService.getCaseComments(id as string),
    { refreshInterval: REFRESH_INTERVALS.POLLING }
  )
}

export function useAllowedTestCaseTransitions(id?: string) {
  return useSWR(
    id ? ['tm-case-allowed-transitions', id] : null,
    () => testManagementService.getAllowedTransitions(id as string),
    { refreshInterval: 0, shouldRetryOnError: false },
  )
}

export function useTestCaseEvidenceGaps(kind: TestCaseEvidenceGapKind) {
  return useProjectScopedSWR(
    'tm-case-evidence-gaps',
    (projectId) => testManagementService.getEvidenceGaps(projectId, kind),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [kind],
  )
}

export function useTestPlans(params?: Record<string, unknown>) {
  return useProjectScopedSWR(
    'tm-plans',
    (projectId) => testManagementService.listPlans(projectId, params),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [params],
  )
}

export function usePlan(id?: string) {
  return useSWR(
    id ? ['tm-plan', id] : null,
    () => testManagementService.getPlan(id as string),
    { refreshInterval: 0 }
  )
}

export function usePlanItems(planId?: string) {
  return useSWR(
    planId ? ['tm-plan-items', planId] : null,
    () => testManagementService.getPlanItems(planId as string),
    { refreshInterval: REFRESH_INTERVALS.POLLING }
  )
}

/** TM-3 V1: a plan's versions, newest first; read only when the History panel is open. */
export function usePlanHistory(planId?: string) {
  return useSWR(
    planId ? ['tm-plan-history', planId] : null,
    () => testManagementService.getPlanHistory(planId as string),
    { refreshInterval: 0 }
  )
}

export function useStrategies() {
  return useProjectScopedSWR(
    'tm-strategies',
    (projectId) => testManagementService.listStrategies(projectId),
    { refreshInterval: REFRESH_INTERVALS.POLLING }
  )
}

/** TM-3 V2: a strategy's versions, newest first; read only when its History is open. */
export function useStrategyHistory(strategyId?: string) {
  return useSWR(
    strategyId ? ['tm-strategy-history', strategyId] : null,
    () => testManagementService.getStrategyHistory(strategyId as string),
    { refreshInterval: 0 }
  )
}

export function useStrategy(id?: string) {
  return useSWR(
    id ? ['tm-strategy', id] : null,
    () => testManagementService.getStrategy(id as string),
    { refreshInterval: 0 }
  )
}

export function useUsers() {
  return useSWR<UserSummary[]>('users', () => usersService.listUsers(), {
    refreshInterval: 0,
    revalidateOnFocus: false,
  })
}

/**
 * Duplicate-candidate review queue for one project (Phase 4).
 *
 * Lazy: pass ``undefined`` (e.g. All-Projects mode or no selection) and the
 * hook short-circuits — no request fires until a concrete project id is given.
 * Reads only; mutations (detect/dismiss/merge) go through the service and the
 * caller revalidates via the returned ``mutate``.
 */
export function useDuplicateCandidates(
  projectId?: string,
  params?: { band?: DuplicateBand; status?: DuplicateCandidateStatus; page?: number; size?: number },
) {
  return useSWR(
    projectId ? ['tm-duplicates', projectId, params] : null,
    () => testManagementService.getDuplicateCandidates(projectId as string, params),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
  )
}

export function useAuditLog(params?: AuditLogParams) {
  const projectId = useActiveProjectId()
  const fetchProjectId = projectId === ALL_PROJECTS_ID ? null : projectId
  return useSWR(
    projectId !== null ? ['tm-audit', projectId, params] : null,
    () => testManagementService.getAuditLog(fetchProjectId, params),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND }
  )
}

// ── Baselines (TM-3 V3) ────────────────────────────────────────────────────
// What a baseline froze never changes; what became of its cases does, so an open one is read again on focus.

/** Every read a new or deleted baseline changes. */
export function refreshBaselines() {
  return appMutate((key) => Array.isArray(key) && typeof key[0] === 'string' && key[0].startsWith('tm-baseline'))
}

/** After a delete: the lists alone, so nothing asks for the baseline that is gone. */
export function refreshBaselineLists() {
  return appMutate((key) => Array.isArray(key) && key[0] === 'tm-baselines')
}

export function useBaselines(projectId: string | null, page = 1, size = 20) {
  return useSWR(
    projectId ? ['tm-baselines', projectId, page, size] : null,
    () => testManagementService.listBaselines(projectId as string, { page, size }),
    { keepPreviousData: true },
  )
}

export function useBaseline(id: string | null) {
  return useSWR(
    id ? ['tm-baseline', id] : null,
    () => testManagementService.getBaseline(id as string),
    { shouldRetryOnError: false },
  )
}

export function useBaselineItems(id: string, params: { page: number; size: number; search?: string; state?: TestBaselineItemState }) {
  return useSWR(
    ['tm-baseline-items', id, params],
    () => testManagementService.listBaselineItems(id, params),
    { keepPreviousData: true },
  )
}

export function useBaselineComparison(
  from: string | null, to: string | null, params: { page: number; size: number; change?: TestBaselineChange },
) {
  return useSWR(
    from && to && from !== to ? ['tm-baseline-compare', from, to, params] : null,
    () => testManagementService.compareBaselines(from as string, to as string, params),
    { keepPreviousData: true, shouldRetryOnError: false },
  )
}

/** How many cases the source selects now; null source (a suite or plan not chosen yet) asks nothing. */
export function useBaselinePreview(projectId: string, source: TestBaselineSource | null) {
  return useSWR(
    source ? ['tm-baseline-preview', projectId, source] : null,
    () => testManagementService.previewBaseline(projectId, source as TestBaselineSource),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  )
}

/** Two saved versions never change, so their difference is read once. */
export function useCaseVersionDiff(caseId: string, from: number, to: number) {
  return useSWR(
    ['tm-case-version-diff', caseId, from, to],
    () => testManagementService.getCaseVersionDiff(caseId, from, to),
    { revalidateOnFocus: false, revalidateIfStale: false, shouldRetryOnError: false },
  )
}

// ── Test plan runs (TM-5) ───────────────────────────────────────────────────

/** Every read a run or a result changes: the plans and their counts, a plan's items and runs, one run and its cases. */
export function refreshPlanRuns() {
  return appMutate((key) => Array.isArray(key) && typeof key[0] === 'string' && key[0].startsWith('tm-plan'))
}

/** After a refused write: the run's header only, so what was typed for a test case stays on the screen. */
export function refreshPlanRunHeader(runId: string) {
  return appMutate((key) => Array.isArray(key) && key[0] === 'tm-plan-run' && key[1] === runId)
}

/** After a plan is deleted: the plan lists and what other plans show, but nothing about the plan that is gone. */
export function refreshAfterPlanDelete(planId: string) {
  return appMutate((key) => Array.isArray(key) && typeof key[0] === 'string' && key[0].startsWith('tm-plan') && !key.includes(planId))
}

/** After a delete: everything but the run that is gone, so nothing asks for it. */
export function refreshAfterPlanRunDelete(runId: string) {
  return appMutate((key) => Array.isArray(key) && typeof key[0] === 'string' && key[0].startsWith('tm-plan') && key[1] !== runId)
}

export function usePlanRuns(planId: string | null, page = 1, size = 20) {
  return useSWR(
    planId ? ['tm-plan-runs', planId, page, size] : null,
    () => testManagementService.listPlanRuns(planId as string, { page, size }),
    { keepPreviousData: true, shouldRetryOnError: false },
  )
}

/** One run. Several people record results in it at once, so it is read again while it is open on the screen. */
export function usePlanRun(runId: string | null) {
  return useSWR(
    runId ? ['tm-plan-run', runId] : null,
    () => testManagementService.getPlanRun(runId as string),
    { refreshInterval: REFRESH_INTERVALS.POLLING, shouldRetryOnError: false },
  )
}

export function usePlanRunItems(
  runId: string, params: { page: number; size: number; status?: string; search?: string; assigned_to?: string },
) {
  return useSWR(
    ['tm-plan-run-items', runId, params],
    () => testManagementService.listPlanRunItems(runId, params),
    { refreshInterval: REFRESH_INTERVALS.POLLING, keepPreviousData: true, shouldRetryOnError: false },
  )
}

export function usePlanRunItem(runId: string, itemId: string) {
  return useSWR(
    ['tm-plan-run-item', runId, itemId],
    () => testManagementService.getPlanRunItem(runId, itemId),
    { shouldRetryOnError: false },
  )
}

/** What the defect form starts with. Read once: what is typed is not replaced. */
export function usePlanRunDefectDraft(runId: string, resultId: string) {
  return useSWR(
    ['tm-run-defect-draft', runId, resultId],
    () => testManagementService.getPlanRunDefectDraft(runId, resultId),
    { revalidateOnFocus: false, revalidateOnReconnect: false, dedupingInterval: 0, shouldRetryOnError: false },
  )
}

export function useLinkableDefects(runId: string, resultId: string, search: string) {
  return useSWR(
    ['tm-run-linkable-defects', runId, resultId, search],
    () => testManagementService.listLinkableDefects(runId, resultId, search),
    { keepPreviousData: true, revalidateOnFocus: false, shouldRetryOnError: false },
  )
}

/** Who a run's test cases can be assigned to. Asked for while a QA lead is assigning (null: ask nothing). */
export function usePlanRunAssignOptions(runId: string | null) {
  return useSWR(
    runId ? ['tm-plan-run-assign-options', runId] : null,
    () => testManagementService.getPlanRunAssignOptions(runId as string),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  )
}

export function usePlanRunReport(runId: string) {
  return useSWR(
    ['tm-plan-run-report', runId],
    () => testManagementService.getPlanRunReport(runId),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND, shouldRetryOnError: false },
  )
}

/** The project's test environments, each with how many runs name it. */
export function useTestEnvironments(projectId: string | null) {
  return useSWR(
    projectId ? ['tm-plan-environments', projectId] : null,
    () => testManagementService.listTestEnvironments(projectId as string),
    { shouldRetryOnError: false },
  )
}
