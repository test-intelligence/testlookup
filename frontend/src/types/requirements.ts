/** TM-7 — requirement records, the coverage matrix and the look-up in the project's tracker. */

export type RequirementTrackerName = 'jira' | 'github' | 'gitlab'
/** What the links alone say. */
export type RequirementCoverage = 'no_link' | 'related_only' | 'partly_verified' | 'verified'
/** What closed test plan runs say. */
export type RequirementResult = 'failed' | 'blocked' | 'not_covered' | 'not_run' | 'partly_verified' | 'verified'
export type RequirementCaseResult = 'passed' | 'failed' | 'blocked'

/** What the last look-up in the project's tracker answered. */
export interface RequirementTrackerAnswer {
  tracker: RequirementTrackerName
  title?: string | null
  status?: string | null
  url?: string | null
  checked_at: string
  /** Why the last look-up found nothing. */
  error?: string | null
}

export interface Requirement {
  id: string
  project_id: string
  key: string
  normalized_key: string
  title?: string | null
  description?: string | null
  status: 'active' | 'retired'
  /** `manual` | `test_case` | `generation_batch` | `knowledge_source` */
  source: string
  external_url?: string | null
  tracker?: RequirementTrackerAnswer | null
  created_by_name?: string | null
  created_at: string
  updated_at: string
}

export interface RequirementListRow {
  id: string
  key: string
  normalized_key: string
  title?: string | null
  status: 'active' | 'retired'
  external_url?: string | null
  /** Every test case that links it, retired ones included. */
  linked_cases: number
  updated_at: string
}

export interface RequirementList {
  items: RequirementListRow[]
  total: number
  page: number
  size: number
  pages: number
}

/** The test plan run a result was recorded in. */
export interface RequirementCellRun {
  id: string
  plan_id: string
  name: string
  number: number
  environment?: string | null
  release_name?: string | null
  executed_at?: string | null
  /** How many environments have a result for the case. */
  environments: number
}

export interface RequirementCell {
  test_case_id: string
  title: string
  status?: string | null
  /** With a baseline, the frozen version. */
  version?: number | null
  link_type: string
  /** Null: no result in a closed run. */
  result?: RequirementCaseResult | null
  run?: RequirementCellRun | null
}

export interface RequirementMatrixItem {
  /** Null: a key the project knows and has no record of. */
  requirement_id?: string | null
  key: string
  normalized_key: string
  title?: string | null
  source?: string | null
  sources: string[]
  external_url?: string | null
  tracker?: RequirementTrackerAnswer | null
  coverage: RequirementCoverage
  linked_cases: number
  /** Linked as verifies or partly verifies. */
  covering_cases: number
  /** Null: results are not counted. */
  result?: RequirementResult | null
  result_counts?: Record<string, number> | null
  /** At most 50; `linked_cases` counts all. */
  cases: RequirementCell[]
}

export interface RequirementMatrix {
  project_id: string
  release?: { id: string; name: string } | null
  baseline?: { id: string; name: string } | null
  results: { measured: boolean; reason?: string | null; closed_runs?: number | null }
  /** Test cases of the baseline that were frozen before versions kept their requirements. */
  cases_without_recorded_links: number
  /** Every requirement, whatever the filters. */
  summary: {
    requirements: number
    coverage: Record<RequirementCoverage, number>
    result?: Record<RequirementResult, number> | null
  }
  truncated: boolean
  reason?: string | null
  items: RequirementMatrixItem[]
  total: number
  page: number
  size: number
  pages: number
}

/** Which requirements, and whose results. */
export interface RequirementMatrixParams {
  release_id?: string
  baseline_id?: string
  /** One requirement, by its key. */
  key?: string
  q?: string
  coverage?: RequirementCoverage
  result?: RequirementResult
  page?: number
  size?: number
}

export interface RequirementLookup {
  project_id: string
  /** Null: keys are looked up nowhere. */
  tracker?: RequirementTrackerName | null
  checked_at?: string | null
  /** What stopped the last look-up. */
  error?: string | null
  looked_up: number
  not_found: number
  trackers: { tracker: RequirementTrackerName; name: string; available: boolean; reason?: string | null }[]
}

export interface RequirementCreateBody {
  project_id: string
  key: string
  title?: string | null
  description?: string | null
  external_url?: string | null
}

export interface RequirementUpdateBody {
  title?: string | null
  description?: string | null
  external_url?: string | null
  status?: 'active' | 'retired'
}
