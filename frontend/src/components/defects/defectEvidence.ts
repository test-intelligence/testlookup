/**
 * Where a defect's evidence lives (issue 994): the addresses of its failed
 * test, its run, the run's analysis (the cluster it was promoted from) and
 * its failure group on the Failures page.
 *
 * The Failures address is the one that page reads: the Groups tab (its
 * default) opens the rows of a failure group from
 * `rows=by~failures-groups&rows=error_signature~<signature>` (`useDrillPath`
 * and `FailureGroupsSection`'s rows owner). `defectEvidence.test.tsx` renders
 * that section at this address and fails if either side changes its part.
 * Written with `URLSearchParams` alone so the Defects page does not pull the
 * catalogue's drill module into its chunk.
 */
import type { DefectItem } from '@/types/analytics'

/** The Failures page's Groups section, as the owner of the rows panel (`rows=by~<owner>`). */
export const FAILURE_GROUPS_ROWS_OWNER = 'failures-groups'
/** The rows selector of one failure group. */
export const FAILURE_GROUP_DIMENSION = 'error_signature'

/** The Failures page, open on the failure group with this signature; null without one. */
export function failureGroupHref(signature: string | null | undefined): string | null {
  const value = signature?.trim()
  if (!value) return null
  const params = new URLSearchParams()
  params.append('rows', `by~${FAILURE_GROUPS_ROWS_OWNER}`)
  params.append('rows', `${FAILURE_GROUP_DIMENSION}~${value}`)
  return `/failures?${params.toString()}`
}

export const runHref = (runId: string | null | undefined): string | null =>
  runId ? `/runs/${encodeURIComponent(runId)}` : null

/** The run's Analysis tab, where its failure clusters are. */
export const runAnalysisHref = (runId: string | null | undefined): string | null =>
  runId ? `/runs/${encodeURIComponent(runId)}?tab=analysis` : null

export const testResultHref = (runId: string | null | undefined, testCaseId: string | null | undefined): string | null =>
  runId && testCaseId ? `/runs/${encodeURIComponent(runId)}/tests/${encodeURIComponent(testCaseId)}` : null

/** Whether the server sent the evidence keys at all (an older server, or a cached row, sends none). */
export function hasEvidenceKeys(defect: DefectItem): boolean {
  return 'run_id' in defect || 'test_case_id' in defect || 'error_signature' in defect || 'cluster_id' in defect
}
