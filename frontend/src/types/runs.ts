import type { PaginatedResponse } from './common'

export interface TestRun {
  id: string
  project_id?: string
  project_name?: string
  build_number: number | string
  jenkins_job?: string
  branch?: string
  status: string
  passed_tests: number
  failed_tests: number
  /** Opposite results seen earlier in this run, counted across all test pages. */
  passed_after_failure_tests?: number
  failed_after_pass_tests?: number
  skipped_tests: number
  broken_tests?: number
  /** Results whose reported status was outside PASSED/FAILED/SKIPPED/BROKEN. */
  unknown_tests?: number
  total_tests: number
  /** Runner estimate while a live run is in progress. */
  planned_tests?: number | null
  /** Use `measuredRunPassRate` to exclude partial rates from completed-run comparisons. */
  pass_rate: number | null
  /**
   * TEST TIME (SUMMED): every test's duration added up, ms. NOT how long the
   * run took — tests that ran in parallel are each counted in full. The UI
   * labels it "Test time (summed)" (EXEC-02).
   */
  duration_ms?: number
  /**
   * WALL CLOCK (EXEC-02): how long the run took on the clock, ms. `null` = not
   * reported (the report carried no timestamps, or the run is not timed yet) —
   * never the summed time standing in for it. Optional for older API responses.
   */
  wall_clock_ms?: number | null
  /** When the run's first test started / its last test finished (UTC instants), as reported or derived. */
  exec_started_at?: string | null
  exec_finished_at?: string | null
  /**
   * Where the run's timing came from: `report` (the report's own run span),
   * `derived` (from its tests' start and finish times), `derived_sum` (no
   * timestamps: only the summed test time is known). `null` = not timed yet.
   */
  timing_source?: 'report' | 'derived' | 'derived_sum' | null
  /** Run start timestamp (TestRun.start_time). Set by ingestion / live close. */
  start_time?: string | null
  /** Run completion timestamp (TestRun.end_time). May be null while a live run is still in flight. */
  end_time?: string | null
  created_at: string
  ocp_pod_name?: string
  release_name?: string
  release_id?: string
  trigger_source?: string
  /** How the run entered TestLookup: 'live' | 'sdk' | 'upload' | 'file' | 'unknown'.
   *  Drives the "Uploaded" badge. Optional for older API responses. */
  ingestion_source?: string | null
  primary_suite_name?: string | null
  suite_names?: string[] | null
  /** Human-readable, per-(project, primary_suite_name) run number, 1-based.
   *  Computed server-side via ROW_NUMBER() so it's stable across pages.
   *  Optional for backward-compat with older API responses. */
  run_seq?: number | null
  /**
   * FAIL-05 (migration 0214): the AI verdict column's recommendation, the
   * projection of the run's servable intelligence snapshot (`GO` /
   * `CONDITIONAL_GO` / `NO_GO`), `null` when it has none. Written and cleared
   * by the snapshot's own writers; `GET /runs?recommendation=` filters on it.
   * Optional for older API responses.
   */
  ai_recommendation?: string | null
}

export type TestRunListResponse = PaginatedResponse<TestRun>

/**
 * FAIL-04: one run of `GET /api/v1/runs/ai-verdicts`. The batch reads STORED
 * state only: `snapshot` false = no servable snapshot (then `stale`,
 * `generated_at`, `verdict_inputs` and `review` are null); `analysed` says
 * whether a finished pipeline exists (the "not summarised" reason).
 */
export interface RunVerdictItem {
  run_id: string
  snapshot: boolean
  stale: boolean | null
  generated_at: string | null
  analysed: boolean
  /** The slim run-intelligence payload `aiVerdictOf` reads (contract §1.2);
   *  cast to `Partial<RunIntelligence>` only inside `aiVerdict.ts`. */
  verdict_inputs: Record<string, unknown> | null
  review: { state: string } | null
}

/** `unavailable` = unknown OR not accessible ids: one list, no distinction. */
export interface RunVerdictBatch {
  items: RunVerdictItem[]
  unavailable: string[]
  max_ids: number
}

/** FAIL-03: one failure signature of a run (text from CI files: render as text). */
export interface RunSignatureEntry {
  /** The normalised signature; `__NO_MESSAGE__` for a blank message. */
  signature: string
  /** The group's most common raw first line, <= 160 chars; "" for no message. */
  label: string
  count: number
  test_count: number
  /** <= 3 test names, sorted. */
  tests: string[]
}

export interface RunSignatureItem {
  run_id: string
  /** Every FAILED / BROKEN row of the run. */
  failing_tests: number
  /** Rows grouped (<= the per-run cap). */
  read: number
  capped: boolean
  /** `signatures[0].signature`; null when the run has no failing row. */
  dominant: string | null
  /** <= 3, count desc. */
  signatures: RunSignatureEntry[]
}

export interface RunSignatureBatch {
  items: RunSignatureItem[]
  unavailable: string[]
  max_ids: number
  rows_per_run_cap: number
}

/** FAIL-05: one branch of `GET /api/v1/runs/branches`. */
export interface RunBranchItem {
  branch: string
  runs: number
  last_run_at: string | null
}

export interface RunBranchList {
  /** Newest `last_run_at` first, <= 100. */
  items: RunBranchItem[]
  /** Distinct branches in the window (a COUNT, not `items.length`). */
  total: number
  truncated: boolean
  /** null = all time. */
  window_days: number | null
}

/** FAIL-05: the URL-synced Runs toolbar (`?q=&branch=&verdict=`). */
export interface RunListFilters {
  q?: string
  branch?: string
  verdict?: string
}

export interface RunTestCase {
  id: string
  test_name: string
  full_name?: string
  class_name?: string
  suite_name?: string
  status: string
  previous_status?: string | null
  retry_count?: number | null
  is_flaky_run?: boolean | null
  duration_ms?: number
  failure_category?: string
  severity?: string
  feature?: string
  owner?: string
  created_at: string
  tags?: string[]
  error_message?: string
  has_attachments?: boolean
  ocp_pod_name?: string
  /**
   * User this failure was auto-assigned to at ingest time (migration 0080).
   * NULL when the test passed, when the project has no resolvable owner,
   * or when the row pre-dates the auto-assignment feature. Resolution at
   * assignment time: TestSuiteOwner → default QA lead → manager → NULL.
   */
  assigned_to_user_id?: string | null
}

export type RunTestCaseListResponse = PaginatedResponse<RunTestCase>

/**
 * Index-only attachment reference captured alongside a granular step snapshot
 * (Phase 1: metadata only — ``source_ref`` is a reference, bytes are not
 * proxied). ``test_step_id`` is null for test-level (non-step) attachments.
 */
export interface TestAttachment {
  id: string
  test_step_id: string | null
  name: string
  source_ref: string | null
  media_type: string | null
  created_at: string
}

/**
 * One node in the granular step tree for a logical test. The snapshot is
 * latest-run-only per (project, fingerprint), so the steps reflect whichever
 * run most recently ingested this test — which may be newer than the run being
 * viewed. ``parameters`` is whatever the parser stored (Allure emits a list of
 * ``{name, value}``); the endpoint has no response_model so it is untyped JSON.
 */
export interface TestStep {
  id: string
  parent_step_id: string | null
  ordinal: number
  depth: number
  name: string
  keyword?: string | null
  status: string
  duration_ms?: number | null
  start_ms?: number | null
  assertion_message?: string | null
  assertion_trace?: string | null
  expected_value?: string | null
  actual_value?: string | null
  parameters?: unknown
  created_at: string
  steps: TestStep[]
  attachments: TestAttachment[]
}

/** One run in the cross-run pass/fail timeline (most-recent-first, capped 50). */
export interface TestCaseHistoryPoint {
  run_id: string | null
  run_label: string
  build_number: string | null
  run_seq: number | null
  status: string
  previous_status?: string | null
  retry_count?: number | null
  is_flaky_run?: boolean | null
  duration_ms: number | null
  created_at: string | null
}

/** Flakiness signal — reuses analytics_service thresholds + test_health_coach impact/classification. */
export interface TestCaseFlakiness {
  is_flaky: boolean
  failure_rate: number
  failure_rate_pct: number
  impact_score: number
  classification: string
  window_days: number
  total_runs: number
  passed: number
  failed: number
}

/** Test-case metadata block (owner, suite, first/last seen, timestamps). */
export interface TestCaseMetadata {
  owner: string | null
  assigned_to_user_id: string | null
  suite: string | null
  severity: string | null
  feature: string | null
  first_seen_run_id: string | null
  first_seen_run_label: string | null
  first_seen_at: string | null
  last_seen_run_id: string | null
  last_seen_run_label: string | null
  last_seen_at: string | null
  created_at: string | null
  updated_at: string | null
}

/** Response of ``GET /api/v1/runs/{run_id}/tests/{test_id}/history``. */
export interface TestCaseHistory {
  run_id: string
  test_id: string
  test_fingerprint: string | null
  test_name: string
  history: TestCaseHistoryPoint[]
  flakiness: TestCaseFlakiness
  metadata: TestCaseMetadata
}

/** One adjacent-run transition of a single step between PASSED and FAILED. */
export interface StepFlip {
  ordinal: number
  step_name: string
  from_run_id: string
  to_run_id: string
  from_status: string
  to_status: string
  /** "regression" (PASSED→FAILED) | "recovery" (FAILED→PASSED). */
  direction: string
}

/** Per-step roll-up across the analysed window — the actionable unit. */
export interface StepFlipSummary {
  ordinal: number
  step_name: string
  flip_count: number
  runs_observed: number
  last_status: string
  is_flaky: boolean
}

/** Cross-run step-flip report computed over the per-run step window. */
export interface StepFlipReport {
  has_step_flip: boolean
  runs_analyzed: number
  total_flips: number
  flips: StepFlip[]
  flipping_steps: StepFlipSummary[]
  summary: string
}

/** Response of ``GET /api/v1/runs/{run_id}/tests/{test_id}/step-flips``. */
export interface TestStepFlips {
  run_id: string
  test_id: string
  test_fingerprint: string | null
  report: StepFlipReport
}

/** One run test that has at least one flickering step (run-level roll-up). */
export interface RunStepFlipTest {
  test_id: string
  test_name: string
  test_fingerprint: string
  status: string
  report: StepFlipReport
}

/** Response of ``GET /api/v1/runs/{run_id}/step-flips`` — run-level roll-up of
 *  which TESTS in the run have a cross-run flickering step (FLK-P6 slice 5). */
export interface RunStepFlips {
  run_id: string
  project_id: string
  tests_analyzed: number
  tests_with_flips: number
  total_flips: number
  /** True when the run had more anchored tests than the analysis cap. */
  truncated: boolean
  tests: RunStepFlipTest[]
}

/** Response of ``GET /api/v1/runs/{run_id}/tests/{test_id}/steps``. */
export interface TestStepsTree {
  run_id: string
  test_id: string
  test_name: string
  status: string
  step_count: number | null
  retry_count: number | null
  is_flaky_run: boolean | null
  stack_trace: string | null
  steps: TestStep[]
  /** Test-level attachments (those with ``test_step_id === null``). */
  attachments: TestAttachment[]
}
