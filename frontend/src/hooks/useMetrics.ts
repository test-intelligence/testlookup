// Fallback windows default to 30 to agree with
// ``DEFAULT_TIME_WINDOW_DAYS``. Every page passes an explicit value from
// the store, so these only apply to a caller that omits it — but a
// fallback that disagrees with the store is a trap for the next one.
import useSWR from 'swr'
import { appMutate } from '@/utils/swrCacheMutate'
import { metricsService } from '@/services/metricsService'
import { analyticsService } from '@/services/analyticsService'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import { useActiveProjectId, useProjectScopedSWR } from './useProjectScopedSWR'
import { useReleaseScope } from './useReleaseScope'
import { keyPart, scopeArg, scopeParam, type ScopeValue } from '@/lib/scopeParams'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import type { DefectScopeQuery } from '@/types/analytics'

export function refreshDefects() {
  return appMutate((key: unknown) => Array.isArray(key) && key[0] === 'analytics-defects')
}

export function useDashboardSummary(days = 30, suiteName?: ScopeValue) {
  const releaseId = scopeArg(useReleaseScope())
  return useProjectScopedSWR(
    'metrics-summary',
    (projectId) => metricsService.getSummary(projectId, days, suiteName, releaseId),
    { refreshInterval: REFRESH_INTERVALS.POLLING },
    [days, keyPart(suiteName), keyPart(releaseId)],
  )
}

export function useTrendData(days = 30, suiteName?: ScopeValue) {
  const releaseId = scopeArg(useReleaseScope())
  return useProjectScopedSWR(
    'metrics-trends',
    (projectId) => metricsService.getTrends(projectId, days, suiteName, releaseId),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [days, keyPart(suiteName), keyPart(releaseId)],
  )
}

export function useFlakyTests(days = 30, suiteName?: ScopeValue) {
  const releaseId = scopeArg(useReleaseScope())
  return useProjectScopedSWR(
    'analytics-flaky',
    (projectId) => analyticsService.getFlakyTests(projectId, days, suiteName, releaseId),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    // `releaseId` belongs in the deps, which become the SWR key. In the params
    // alone it would change the request without changing the cache entry, so
    // switching releases would render the previous one's numbers under the new
    // one's name.
    [days, keyPart(suiteName), keyPart(releaseId)],
  )
}

export function useFailureCategories(days = 30, suiteName?: ScopeValue) {
  const releaseId = scopeArg(useReleaseScope())
  return useProjectScopedSWR(
    'analytics-categories',
    (projectId) => analyticsService.getFailureCategories(projectId, days, suiteName, releaseId),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [days, keyPart(suiteName), keyPart(releaseId)],
  )
}

export function useTopFailing(days = 30, suiteName?: ScopeValue) {
  const releaseId = scopeArg(useReleaseScope())
  return useProjectScopedSWR(
    'analytics-top-failing',
    (projectId) => analyticsService.getTopFailing(projectId, days, suiteName, releaseId),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [days, keyPart(suiteName), keyPart(releaseId)],
  )
}

export function useCoverage(days = 30, suiteName?: ScopeValue) {
  const releaseId = scopeArg(useReleaseScope())
  return useProjectScopedSWR(
    'analytics-coverage',
    (projectId) => analyticsService.getCoverage(projectId, days, suiteName, releaseId),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [days, keyPart(suiteName), keyPart(releaseId)],
  )
}

/** The most defects the Defects page loads; past it, it says so. */
export const DEFECTS_CAP = 1000
const DEFECTS_PAGE_SIZE = 100 // the API's maximum

/**
 * Every defect in scope, not one page of it. The Defects page derives all of
 * its counts from the rows (open, P0/P1, the oldest P0, the status tabs), and
 * with one 20-row page it read "Open defects 20" on a project with 80 (the UX
 * redesign's browser E2E pass, 2026-10-08). Pages of 100, newest first, up to
 * `DEFECTS_CAP`; `total` stays the whole count, so `items.length < total`
 * says the cap was hit.
 *
 * W06 DEF-05: `scope` narrows the list (the page's "Only this release" toggle
 * and its suite). Each param is sent ONLY when set, so an unscoped call makes
 * exactly the request it made before; `releaseMatch` goes out only with a
 * release. The scope's parts enter the SWR key only when set, for the same
 * reason (the unscoped key is unchanged). `days` is not a list filter.
 */
export function useDefects(resolutionStatus?: string, scope?: DefectScopeQuery) {
  const releaseIds = scope?.releaseIds && scope.releaseIds.length > 0 ? scope.releaseIds : null
  const releaseMatch = releaseIds ? scope?.releaseMatch : undefined
  const suiteName = scope?.suiteName || null
  const releaseKey = keyPart(releaseIds)
  const scopeDeps = releaseIds || suiteName ? [releaseKey, releaseMatch ?? null, suiteName] : []
  return useProjectScopedSWR(
    'analytics-defects',
    async (projectId) => {
      const params = {
        size: DEFECTS_PAGE_SIZE,
        resolution_status: resolutionStatus,
        ...scopeParam('release_id', releaseIds),
        ...(releaseMatch ? { release_match: releaseMatch } : {}),
        ...scopeParam('suite_name', suiteName),
      }
      const first = await analyticsService.getDefects(projectId, { ...params, page: 1 })
      const items = [...first.items]
      const pages = Math.min(first.pages, Math.ceil(DEFECTS_CAP / DEFECTS_PAGE_SIZE))
      for (let page = 2; page <= pages; page++) {
        items.push(...(await analyticsService.getDefects(projectId, { ...params, page })).items)
      }
      return { ...first, items, page: 1, pages: 1, size: items.length }
    },
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [resolutionStatus, ...scopeDeps],
  )
}

/**
 * Run-level aggregates for one suite.
 *
 * `releaseScoped: false` opts a caller out of the global release filter, for
 * questions that are not release-shaped. The motivating case is a data-INTEGRITY
 * diagnostic: `SuiteCasesPage` compares these run-level totals against an
 * unscoped list of test cases to tell "this suite never ingested anything" from
 * "runs landed but per-test rows were dropped". Scoping one side of that
 * comparison and not the other lets a release selection zero the totals and
 * silently retract the warning — the filter would be hiding an ingestion bug
 * rather than narrowing a result. A comparison must have both halves on the
 * same scope.
 *
 * `projectId`: the suite's own project, for a page about one suite. Other
 * projects can have a suite of the same name, and the selected release is
 * sent only when it is that project's.
 */
export function useSuiteDetail(
  suiteName: string | null,
  days = 30,
  options?: { releaseScoped?: boolean; projectId?: string | null },
) {
  const activeProjectId = useActiveProjectId()
  const projectId = options?.projectId ?? activeProjectId
  const scopedReleaseId = scopeArg(useReleaseScope())
  const releaseId = options?.releaseScoped === false || projectId !== activeProjectId ? null : scopedReleaseId
  const fetchProjectId = projectId === ALL_PROJECTS_ID ? null : projectId
  return useSWR(
    // This hook builds its key by hand rather than through
    // `useProjectScopedSWR`, so the release has to be added in BOTH places
    // explicitly — the key here and the argument below. `keyPart`: several
    // releases (VIZ-303) enter the key as ONE sorted joined string, never an
    // array, and a single release stays exactly the legacy scalar.
    projectId && suiteName
      ? ['analytics-suite-detail', projectId, suiteName, days, keyPart(releaseId)]
      : null,
    () => analyticsService.getSuiteDetail(fetchProjectId, suiteName as string, days, releaseId),
    { revalidateOnFocus: false },
  )
}

export function useAiSummary(days = 30) {
  return useProjectScopedSWR(
    'analytics-ai-summary',
    (projectId) => analyticsService.getAiSummary(projectId, days),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND },
    [days],
  )
}

/**
 * Evidence checklist behind an AI-classified failure kind (AI-4).
 * Fetches lazily — pass `enabled=false` until the popover opens.
 * Fingerprint lookups need a concrete project (fingerprints are only
 * unique per tenant); test_case_id lookups work in any project mode.
 */
export function useKindEvidence(
  lookup: { testFingerprint?: string | null; testCaseId?: string | null },
  enabled: boolean,
) {
  const projectId = useActiveProjectId()
  const concreteProjectId = projectId && projectId !== ALL_PROJECTS_ID ? projectId : null
  const canFetch = enabled && (
    lookup.testCaseId
      ? true
      : Boolean(lookup.testFingerprint && concreteProjectId)
  )
  return useSWR(
    canFetch
      ? ['analytics-kind-evidence', concreteProjectId, lookup.testCaseId ?? '', lookup.testFingerprint ?? '']
      : null,
    () => analyticsService.getKindEvidence({
      projectId: concreteProjectId,
      testFingerprint: lookup.testFingerprint,
      testCaseId: lookup.testCaseId,
    }),
    { revalidateOnFocus: false },
  )
}
