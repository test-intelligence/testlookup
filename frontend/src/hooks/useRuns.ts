import { useCallback } from 'react'
import useSWR from 'swr'
import { runsService } from '@/services/runsService'
import { useActiveProjectId, useProjectScopedSWR } from './useProjectScopedSWR'
import { useReleaseScope } from './useReleaseScope'
import { keyPart, scopeArg } from '@/lib/scopeParams'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { runPollInterval, type PolledRun } from '@/utils/runPollInterval'

interface UseRunsOptions {
  /**
   * Ask about the PROJECT, not the current view.
   *
   * The global release filter is right for anything the reader is looking at,
   * and wrong for a question like "has this project ever had a run?" —
   * `OverviewPage` asks exactly that to decide whether to show the first-run
   * setup wizard. While it inherited the filter, `?release=unattributed` on a
   * project with runs but none in that bucket returned zero rows, and a
   * populated project was told "No test runs here yet" with setup instructions.
   *
   * Note the shape of that bug: the same call must also opt out of the `days`
   * window, to tell "no runs in the last 7 days" from "no runs at all". It
   * does so by passing `days: 0` (`ALL_TIME_PROBE`, `hooks/runProbes.ts`): an OMITTED `days` is the
   * server's 30-day default, not all time (D-0001). The release axis is the
   * same confusion through a different door, which is why it is a named
   * option rather than another quietly-omitted parameter.
   */
  ignoreGlobalRelease?: boolean
  /**
   * The runs of THIS project, whatever the top bar shows, and so without its
   * release filter (a release's page may be about another project).
   */
  projectId?: string
  /**
   * false → issue no request at all (and so no 15 s poll). For a probe whose
   * answer another fetch already gives in the common case (OverviewPage, M22).
   */
  enabled?: boolean
  /**
   * The caller shows a failure itself (or does not need to): no global error
   * toast for this read. The sections' existence probe (`useEverHadRun`) — a
   * probe that fails falls back to "nothing matches", and a toast for it put a
   * page-wide "Network Error" on Suite detail, Coverage and Failures (B0,
   * Wave 3). PART of the cache key (R1B-7): one SWR entry has one fetcher,
   * the first to fire, so a quiet and a loud caller of the same read (Overview's
   * first-run probe beside the catalogue's) would let whichever mounted first
   * decide whether the other's failure toasts. A quiet read is its own entry;
   * every other caller's key is exactly what it was.
   */
  quiet?: boolean
}

/** The key part a quiet read adds (`UseRunsOptions.quiet`). */
const QUIET_KEY = 'quiet'

export function useRuns(
  params?: Record<string, unknown>,
  opts?: UseRunsOptions,
) {
  // `/runs` takes a repeatable `release_id` and `suite_name` (VIZ-303 / E3):
  // none → no parameter, one → the legacy scalar, several → a repeated key.
  const globalRelease = scopeArg(useReleaseScope())
  const release = opts?.ignoreGlobalRelease || opts?.projectId ? null : globalRelease
  // A page's `suite_name` (VIZ-303 hands pages a list) is normalised the same
  // way: a scalar or absent `suite_name` leaves `params` untouched (same
  // object, same key), so every flag-off caller is unaffected.
  const effectiveParams = normalizedSuiteParams(params)
  return useProjectScopedSWR(
    'runs',
    (activeProjectId) => {
      const projectId = opts?.projectId ?? activeProjectId
      // Global filter first, caller's params second, so an EXPLICIT
      // `release_id` from a page that is already about one release wins
      // over the header picker rather than being silently overridden by it.
      const query = { ...(release !== null ? { release_id: release } : {}), ...effectiveParams }
      // A quiet read adds its option; every other call is exactly what it was.
      return opts?.quiet ? runsService.list(projectId, query, { suppressToast: true }) : runsService.list(projectId, query)
    },
    { refreshInterval: REFRESH_INTERVALS.ACTIVE },
    // The EFFECTIVE release, in the deps and not just the params: without it,
    // switching releases would reuse the previous release's cached run list
    // under the new release's name — and an opted-out query would share a
    // cache entry with the filtered one and get whichever landed first. A
    // list reaches the key as its sorted, joined string (`keyPart`), never an
    // array rebuilt per render.
    [keyedParams(effectiveParams), keyPart(release), ...(opts?.quiet ? [QUIET_KEY] : []), ...(opts?.projectId ? [opts.projectId] : [])],
    opts?.enabled ?? true,
  )
}

/** A list `suite_name` → `scopeArg` (scalar for one, sorted for several, gone for none). */
function normalizedSuiteParams(
  params: Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  if (!params || !Array.isArray(params.suite_name)) return params
  const { suite_name: suites, ...rest } = params
  const arg = scopeArg(suites as string[])
  return arg === null ? rest : { ...rest, suite_name: arg }
}

/** `params` for the SWR key: a list `suite_name` as its joined string. */
function keyedParams(params: Record<string, unknown> | undefined): Record<string, unknown> | undefined {
  if (!params || !Array.isArray(params.suite_name)) return params
  return { ...params, suite_name: keyPart(params.suite_name as string[]) }
}

export function useRun(runId?: string) {
  // Every 5s while the run is live or has just ended, so status and totals
  // tick in real time; once a minute after that (issue 1015).
  return useSWR(
    runId ? ['run', runId] : null,
    () => runsService.get(runId as string),
    { refreshInterval: runPollInterval },
  )
}

export function useTestCases(runId?: string, params?: Record<string, unknown>, run?: PolledRun) {
  // The answer does not say whether the run is over, so the caller passes the run.
  const pollInterval = useCallback(() => runPollInterval(run), [run])
  // Same polling as the run itself, so per-test rows surface as the Phase 4.5 drain
  // persists them mid-session. Without this, the user has to manually
  // refresh to see new cases land — and the page commonly shows an
  // empty table for the first ~30s of a live run.
  return useSWR(
    runId ? ['test-cases', runId, params] : null,
    () => runsService.listTests(runId as string, params),
    { refreshInterval: pollInterval },
  )
}

export function useTestCase(runId?: string, testId?: string) {
  return useSWR(
    runId && testId ? ['test-case', runId, testId] : null,
    async () => {
      try {
        return await runsService.getEnrichedTest(runId as string, testId as string)
      } catch (error) {
        // Older deployments do not expose the additive endpoint yet. Only
        // fall back for endpoint absence; a real authorization/server error
        // must remain visible to the caller.
        const status = (error as { response?: { status?: unknown } })?.response?.status
        if (status === 404 || status === 405) return runsService.getTest(runId as string, testId as string)
        throw error
      }
    },
  )
}

/**
 * Granular step/attachment tree for a test. Lazy — fetched separately from the
 * test-case detail so the detail view renders immediately and the (potentially
 * larger) step snapshot streams in. Latest-run-only snapshot per logical test.
 */
export function useTestSteps(runId?: string, testId?: string) {
  return useSWR(
    runId && testId ? ['test-steps', runId, testId] : null,
    () => runsService.getTestSteps(runId as string, testId as string)
  )
}

/**
 * Cross-run pass/fail history + flakiness + metadata for a logical test. Lazy —
 * fetched separately from the test-case detail so the detail renders immediately
 * and the (project-scoped) history timeline streams in. Read-only.
 */
export function useTestCaseHistory(runId?: string, testId?: string) {
  return useSWR(
    runId && testId ? ['test-case-history', runId, testId] : null,
    () => runsService.getTestHistory(runId as string, testId as string)
  )
}

/**
 * Cross-run step-flip report for a logical test (FLK-P6). Surfaces which step
 * oscillated PASSED↔FAILED across runs — step-level flakiness rather than a
 * whole-test verdict. Lazy — fetched separately from the test-case detail so the
 * detail renders immediately. Read-only, project-scoped server-side.
 */
export function useTestStepFlips(runId?: string, testId?: string) {
  return useSWR(
    runId && testId ? ['test-step-flips', runId, testId] : null,
    () => runsService.getTestStepFlips(runId as string, testId as string)
  )
}

/**
 * Run-level roll-up of cross-run step-flip (FLK-P6). Surfaces which TESTS in the
 * run have a flickering step — step-level flakiness across the whole run rather
 * than per-test. Lazy — fetched separately from the run-intelligence payload so
 * the page renders immediately. Read-only, project-scoped server-side.
 */
export function useRunStepFlips(runId?: string) {
  return useSWR(
    runId ? ['run-step-flips', runId] : null,
    () => runsService.getRunStepFlips(runId as string)
  )
}


/**
 * Per-failure attribution verdicts for a run (roadmap Phase 4).
 *
 * Deliberately NOT polled. A verdict is composed from a nightly score, a
 * nightly cluster and the run's own commit range — none of which move while
 * someone reads the page — so re-fetching would cost queries and change
 * nothing. The one exception is a run whose pipeline is still writing
 * categories: the Run page's Tests tab calls ``mutate`` when a test on screen
 * gets a new category (D-72, ``RunTestsTab.tsx``).
 */
export function useRunAttribution(runId?: string) {
  return useSWR(
    runId ? ['run-attribution', runId] : null,
    ([, id]: readonly [string, string]) => runsService.attribution(id),
    { revalidateOnFocus: false },
  )
}

/**
 * The single most recent run regardless of the selected window.
 *
 * Only fetched when ``enabled`` — a page asks for this to explain an EMPTY
 * window ("your most recent run was 10 days ago"), so on the normal path it
 * must cost nothing. ``useProjectScopedSWR`` has no enabled gate, hence the
 * explicit null key here.
 */
export function useMostRecentRun(enabled: boolean) {
  const projectId = useActiveProjectId()
  const fetcherProjectId = projectId === ALL_PROJECTS_ID ? null : projectId
  return useSWR(
    enabled && projectId !== null ? ['runs-most-recent', projectId] : null,
    () => runsService.list(fetcherProjectId, { page: 1, size: 1, days: 365 }),
    { revalidateOnFocus: false },
  )
}
