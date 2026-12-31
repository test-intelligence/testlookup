import type { PaginatedResponse } from './common'
import type { CustomFieldValue, CustomFieldValues, SharedStepUse, TestCaseFile } from './test-library'

export type { PaginatedResponse }

/**
 * W13 TCL-01: `GET /test-management/cases`. `automation_rows_excluded` is true
 * when `include_automation` was asked and the authored-only path answered (a
 * filter the merged automation path cannot apply was set). Optional: an older
 * server, and every existing fixture, omit it.
 */
export type ManagedTestCaseListResponse = PaginatedResponse<ManagedTestCase> & {
  automation_rows_excluded?: boolean
}

/**
 * Wire vocabulary for the authored test-case lifecycle. Keep runtime UI
 * controls, filters and TypeScript types on this one list so a state cannot be
 * rendered without also being queryable.
 */
export const TEST_CASE_LIFECYCLE_STATES = [
  'draft',
  'review_requested',
  'under_review',
  'approved',
  'active',
  'rejected',
  'needs_update',
  'deprecated',
  'archived',
] as const

export type TestCaseLifecycleState = typeof TEST_CASE_LIFECYCLE_STATES[number]

export const TEST_CASE_TRANSITION_ACTIONS = [
  'request_review',
  'claim_review',
  'withdraw_review',
  'unclaim',
  'approve',
  'reject',
  'request_changes',
  'activate',
  'flag_stale',
  'revise',
  'deprecate',
  'reinstate',
  'archive',
] as const

export type TestCaseTransitionAction = typeof TEST_CASE_TRANSITION_ACTIONS[number]


export interface AllowedTestCaseTransition {
  action: TestCaseTransitionAction
  allowed: boolean
  blocked_reason?: string | null
  /** W28: the move needs a reason for this actor (a retire move, flag stale, a lead's self-approval). */
  requires_reason?: boolean
}

/**
 * W28 (TCM-01..05) vocabularies, mirroring the backend's single owners
 * (`test_case_lifecycle_service.py`). A string outside VERSION_SOURCES renders
 * as nothing; RUNNABLE_STATES is what Link Suite picks by default (the AI
 * plan's pinned rule); a RETIRED_STATES case is never linked and cannot be
 * edited; an edit of a DEFINITION_FIELDS value marks "edited after approval"
 * when the project requires review.
 */
export const VERSION_SOURCES = ['person', 'ai', 'api'] as const
export const RUNNABLE_STATES = ['approved', 'active'] as const
export const RETIRED_STATES = ['deprecated', 'archived'] as const
export const DEFINITION_FIELDS = ['steps', 'expected_result', 'preconditions'] as const

/** TM-4 A5: electronic signatures. */
export type SignatureMeaning = 'reviewed' | 'approved' | 'verified'
export type SignatureMethod = 'password' | 'totp'
export type SignedAction = 'approve' | 'reject' | 'create' | 'close'
/** The items a signature is on, as their part of the URL. */
export type SignedKind = 'cases' | 'strategies' | 'baselines' | 'plan-runs'

/** Sent with the decision it is on. `proof` is the password or the authenticator code: checked, never stored. */
export interface TestSignatureInput {
  meaning: SignatureMeaning
  method: SignatureMethod
  proof: string
}

export interface TestSignature {
  id: string
  entity_type: string
  entity_id: string
  entity_label: string
  /** A test case or a strategy: the version the decision made. */
  entity_version?: number | null
  action: SignedAction
  meaning: SignatureMeaning
  method: SignatureMethod
  content_digest: string
  signer_id?: string | null
  signer_name: string
  signed_at: string
  /** Null: a run that was opened again since, so it cannot be said. */
  content_matches: boolean | null
}

export interface TestCaseTransitionRequest {
  action: TestCaseTransitionAction
  reason?: string
  notes?: string
  expected_version: number
  signature?: TestSignatureInput
}

export interface TestStep {
  step_number: number
  action: string
  expected_result?: string
  /** TM-6 L2: a step of shared steps names them and the version it is from. A test case's own step has neither. */
  shared_block_id?: string
  shared_block_version?: number
}

export interface TestCaseParameter {
  name: string
  /** W28: a masked row (masked, or mode masked | hidden) reads null; a PATCH row sent with null keeps the stored value. */
  value?: string | null
  mode?: string
  masked?: boolean
}

export interface AIReviewIssue {
  severity: string
  category: string
  description: string
  step?: number
}

export interface AIReviewSuggestion {
  field: string
  suggestion: string
}

export interface AIReviewResult {
  quality_score?: number
  grade?: string
  summary?: string
  score_breakdown?: Record<string, number>
  issues?: AIReviewIssue[]
  suggestions?: AIReviewSuggestion[]
  best_practices_violations?: string[]
  coverage_gaps?: string[]
  positive_aspects?: string[]
  error?: string
}

export interface ManagedTestCase {
  /**
   * "managed" for rows backed by ``managed_test_cases``, "automation" for
   * synthesised rows derived from per-run ``test_cases`` (returned by
   * /cases when ``include_automation=true``). The Test Management UI
   * uses this to render an "Automation" badge and disable edit
   * affordances on automation rows.
   */
  source?: 'managed' | 'automation' | string
  /** Source-framework owner from the latest automation execution. */
  owner?: string | null
  /** Latest execution identity used to open the complete run test detail. */
  latest_run_id?: string | null
  latest_test_case_id?: string | null
  canonical_test_case_id?: string | null
  id: string
  project_id: string
  title: string
  description?: string
  objective?: string
  preconditions?: string
  steps?: TestStep[]
  parameters?: TestCaseParameter[]
  expected_result?: string
  test_data?: string
  test_type: string
  priority: string
  severity: string
  feature_area?: string
  suite_name?: string
  test_suite_id: string | null
  tags?: string[]
  status: TestCaseLifecycleState
  version: number
  author_id?: string
  draft_author?: string | null
  assignee_id?: string
  reviewer_id?: string
  allowed_actions?: TestCaseTransitionAction[]
  lifecycle_state_changed_at?: string | null
  approved_at?: string | null
  approved_by_id?: string | null
  needs_update_reason?: string | null
  deprecation_reason?: string | null
  deprecated_at?: string | null
  deprecated_by_id?: string | null
  archived_at?: string | null
  archived_by_id?: string | null
  is_automated: boolean
  automation_status: string
  test_fingerprint?: string
  ai_generated: boolean
  ai_quality_score?: number
  ai_review_notes?: AIReviewResult
  estimated_duration_minutes?: number
  last_executed_at?: string
  last_execution_status?: string
  created_at: string
  updated_at: string
  /** W28: the project's "Require review before Active" setting (absent = false). */
  review_required?: boolean
  pr_review_reason?: string | null
  /** W28: the subset of allowed_actions that needs a reason FOR THIS ACTOR (absent: fall back to REASON_ACTIONS). */
  reason_required_actions?: TestCaseTransitionAction[]
  /** W28: the version a definition edit marked "edited after approval" at (the raw marker). */
  edited_since_approval_version?: number | null
  /** W28: review required, approved / active, and the marker set. */
  edited_after_approval?: boolean
  /** TM-2 E1: the case in another system, `<system>:<id>`; one case of a project has it. */
  external_ref?: string | null
  /** TM-6 L1: the folder the case is in and its full path (`Checkout/Payments`); null = none. */
  folder_id?: string | null
  folder_path?: string | null
  /** TM-6 L5: the case this one was cloned from. The title comes with one case, and is null when the original is gone. */
  cloned_from_id?: string | null
  cloned_from_version?: number | null
  cloned_from_title?: string | null
  /** TM-6 L3: the values of the project's own fields, by field key, and the names of the people in them by user id. */
  custom_fields?: CustomFieldValues | null
  custom_field_people?: Record<string, string> | null
  /** TM-6 L2: the shared steps among its steps; null = none. */
  shared_steps?: SharedStepUse[] | null
  /** TM-6 L4: its files, in its order; null = none. */
  file_ids?: string[] | null
  files?: TestCaseFile[] | null
}

/** W28 TCM-05: a plan execution recorded against one case version. */
export interface TestCaseVersionExecution {
  plan_id: string
  plan_name: string
  item_id: string
  execution_status: string
  executed_at?: string | null
  /** TM-5: the test plan run it was recorded in (with test plan runs on). */
  plan_run_id?: string | null
  plan_run_name?: string | null
}

/** A requirement the case was linked to when a version was saved (TM-3 V5). */
export interface TestCaseVersionLink {
  requirement_key: string
  requirement_key_norm: string
  requirement_title?: string | null
  link_type: string
}

export interface TestCaseVersion {
  id: string
  test_case_id: string
  version: number
  title: string
  description?: string
  objective?: string
  preconditions?: string
  steps?: TestStep[]
  parameters?: TestCaseParameter[]
  expected_result?: string
  test_data?: string
  test_type?: string
  priority?: string
  severity?: string
  feature_area?: string
  suite_name?: string
  test_suite_id?: string | null
  tags?: string[]
  estimated_duration_minutes?: number
  is_automated?: boolean
  automation_status?: string
  test_fingerprint?: string | null
  status: TestCaseLifecycleState
  changed_fields?: string[]
  changed_by_id?: string
  change_summary?: string
  change_type: string
  created_at: string
  /** W28: the owner at this version. */
  assignee_id?: string | null
  /** W28: VERSION_SOURCES, or null = not recorded (before 0222). */
  source?: string | null
  /** W28: the user's full name, else username; null when the user is gone. */
  changed_by_name?: string | null
  /** W28 TCM-05: the plan executions recorded against this version. */
  executions?: TestCaseVersionExecution[]
  /** TM-3 V5: null or absent = not recorded (a version saved before 0285). */
  requirement_links?: TestCaseVersionLink[] | null
  /** TM-3 V6: a short name such as "release 2.4", set once. */
  label?: string | null
  /** TM-6 L3: as the case had them, with the names of the people in them. */
  custom_fields?: CustomFieldValues | null
  custom_field_people?: Record<string, string> | null
  external_ref?: string | null
  /** TM-6 L2 / L4: the shared steps and the files it had. */
  shared_steps?: SharedStepUse[] | null
  files?: TestCaseFile[] | null
}

export interface TestCaseReview {
  id: string
  test_case_id: string
  reviewer_id?: string
  requested_by_id?: string
  status: string
  ai_review_completed: boolean
  ai_quality_score?: number
  ai_review_notes?: AIReviewResult
  ai_reviewed_at?: string
  human_notes?: string
  reviewed_at?: string
  created_at: string
  updated_at: string
}

export interface TestCaseComment {
  id: string
  test_case_id: string
  author_id?: string
  content: string
  comment_type: string
  parent_id?: string
  step_number?: number
  is_resolved: boolean
  created_at: string
  updated_at: string
}

export interface TestPlan {
  id: string
  project_id: string
  name: string
  description?: string
  objective?: string
  status: string
  planned_start_date?: string
  planned_end_date?: string
  actual_start_date?: string
  actual_end_date?: string
  created_by_id?: string
  assigned_to_id?: string
  ai_generated: boolean
  total_cases: number
  executed_cases: number
  passed_cases: number
  failed_cases: number
  blocked_cases: number
  created_at: string
  updated_at: string
  /** TM-3 V1: the plan's current version; 1 for a plan from before plan history. */
  version?: number
  /** TM-6 L5: the plan this one was cloned from; null when it is gone. */
  cloned_from_id?: string | null
}

export interface TestPlanItem {
  id: string
  plan_id: string
  test_case_id: string
  order_index: number
  priority_override?: string
  execution_status: string
  executed_by_id?: string
  executed_at?: string
  execution_notes?: string
  actual_duration_minutes?: number
  created_at: string
  /** W28 TCM-05: the case version the recorded execution ran against; null = not run, or run before 0222. */
  executed_case_version?: number | null
  /** W28 TCM-05: the case's current version (the list route's join); null on a create / execute answer. */
  case_version?: number | null
  /** D-62: the case's title (the list route's join); null on a create / execute answer, or a deleted case. */
  test_case_title?: string | null
  /** TM-3 V4: the case version this item was planned with; null = the item follows the live case. */
  pinned_case_version?: number | null
  /** TM-5: who is to run it in the plan's newest run; null: nobody, no run yet, or test plan runs are off. */
  assigned_to_id?: string | null
  assigned_to_name?: string | null
  /** Why the reader cannot record a result for it (it is assigned to someone else); null: they can. */
  record_refusal?: string | null
}

// ── TM-3 V1 / V4: plan history, restore and version pinning ─────────────────

export interface TestPlanVersionItemChange {
  test_case_id: string
  test_case_title?: string | null
  /** added / removed: the pin the item had. */
  pinned_case_version?: number | null
  /** repinned */
  from_version?: number | null
  to_version?: number | null
}

export interface TestPlanVersionItemChangeList {
  /** Exact; `items` names at most 200 of them. */
  count: number
  items: TestPlanVersionItemChange[]
}

export interface TestPlanVersionItemChanges {
  added?: TestPlanVersionItemChangeList | null
  removed?: TestPlanVersionItemChangeList | null
  repinned?: TestPlanVersionItemChangeList | null
  reordered?: number
}

/** One version of a plan, without its item list (`GET /plans/{id}/history`, newest first). */
export interface TestPlanVersion {
  id: string
  plan_id: string
  version: number
  name: string
  description?: string | null
  objective?: string | null
  status?: string | null
  planned_start_date?: string | null
  planned_end_date?: string | null
  actual_start_date?: string | null
  actual_end_date?: string | null
  assigned_to_id?: string | null
  assigned_to_name?: string | null
  tags: string[]
  item_count: number
  /** created | updated | items_added | items_removed | repinned | restored | baseline */
  change_type: string
  change_summary?: string | null
  changed_fields: string[]
  item_changes?: TestPlanVersionItemChanges | null
  changed_by_id?: string | null
  changed_by_name?: string | null
  /** person | ai | api | system */
  source?: string | null
  created_at: string
}

export interface TestPlanVersionItem {
  test_case_id: string
  /** null: the case is no longer in the project. */
  test_case_title?: string | null
  pinned_case_version?: number | null
  case_version?: number | null
  order_index: number
  priority_override?: string | null
}

export interface TestPlanVersionDetail extends TestPlanVersion {
  items: TestPlanVersionItem[]
}

export interface TestPlanRestoreResult {
  plan: TestPlan
  from_version: number
  /** false: the plan already read as that version, nothing was written. */
  restored: boolean
  items_added: number
  items_removed: number
  /** Cases of the old version that the project no longer has. */
  items_skipped: number
  /** That version's owner can no longer be assigned the plan; the plan kept the owner it has. */
  owner_kept?: boolean
}

export interface TestPlanItemsBulkResult {
  added: number
  already_in_plan: number
  not_found: number
  plan_version: number
}

export interface TestPlanPinLatestResult {
  updated: number
  already_current: number
  plan_version: number
}

// ── W28 editing (TCM-01, TCM-03, TCM-04) ────────────────────────────────────

/** The PATCH body: expected_version + ONLY the changed fields. */
export interface ManagedTestCaseUpdateBody {
  expected_version: number
  change_summary?: string
  title?: string
  description?: string | null
  objective?: string | null
  preconditions?: string | null
  steps?: TestStep[]
  parameters?: TestCaseParameter[] | null
  expected_result?: string | null
  test_data?: string | null
  test_type?: string
  priority?: string
  severity?: string
  feature_area?: string | null
  suite_name?: string | null
  /** TM-2 E1: null or '' = none. */
  external_ref?: string | null
  /** TM-6 L1: null = out of every folder. */
  folder_id?: string | null
  tags?: string[]
  estimated_duration_minutes?: number | null
  is_automated?: boolean
  automation_status?: string
  assignee_id?: string | null
  /** TM-6 L3: only the fields that changed; null empties one. */
  custom_fields?: Record<string, CustomFieldValue | null>
  /** TM-6 L4: every file it is to have, in order; none = []. */
  file_ids?: string[]
}

export type TestCaseBulkAction =
  | 'transition' | 'set_owner' | 'set_priority' | 'add_tags' | 'remove_tags' | 'move_to_suite' | 'move_to_folder' | 'set_field'
  | 'update_shared_steps'

export interface TestCaseBulkRequest {
  project_id: string
  case_ids: string[]
  expected_versions?: Record<string, number>
  action: TestCaseBulkAction
  transition?: TestCaseTransitionAction
  reason?: string
  assignee_id?: string | null
  priority?: string
  tags?: string[]
  suite_name?: string
  /** move_to_folder; null = out of every folder. */
  folder_id?: string | null
  /** set_field: one of the project's own fields by its key, and its value; null empties it. */
  field?: string
  value?: CustomFieldValue | null
  /** update_shared_steps: the shared steps the test cases take the newest version of. */
  shared_block_id?: string
}

export interface TestCaseBulkItemResult {
  id: string
  outcome: 'changed' | 'unchanged' | 'skipped' | 'not_found' | string
  reason?: string | null
  version?: number | null
  status?: string | null
}

export interface TestCaseBulkResponse {
  action: string
  requested: number
  changed: number
  unchanged: number
  skipped: number
  not_found: number
  results: TestCaseBulkItemResult[]
}

export interface TestCaseRestoreRequest {
  version: number
  expected_version: number
  change_summary?: string
}

export interface RiskItem {
  risk: string
  likelihood: string
  impact: string
  mitigation: string
}

export interface TestTypeItem {
  type: string
  priority: string
  tools: string[]
  coverage_target_pct: number
  rationale: string
}

export interface EnvironmentItem {
  name: string
  type: string
  purpose: string
}

export interface TestStrategy {
  id: string
  project_id: string
  name: string
  version_label: string
  status: string
  objective?: string
  scope?: string
  out_of_scope?: string
  test_approach?: string
  risk_assessment?: RiskItem[]
  test_types?: TestTypeItem[]
  entry_criteria?: string[]
  exit_criteria?: string[]
  environments?: EnvironmentItem[]
  automation_approach?: string
  defect_management?: string
  ai_generated: boolean
  ai_model_used?: string
  created_by_id?: string
  approved_by_id?: string
  approved_at?: string
  /** TM-3 V2: counts saved versions; `version_label` is a display name. */
  version?: number
  /** The version the last approval was of; null when there is no record of one. */
  approved_version?: number | null
  approved_by_name?: string | null
  /** The text differs from the approved version's (a new status or label does not count). */
  changed_since_approval?: boolean
  created_at: string
  updated_at: string
}

/** One version of a strategy: the whole document and what the version changed (TM-3 V2). */
export interface TestStrategyVersion {
  id: string
  strategy_id: string
  version: number
  name: string
  version_label?: string | null
  status?: string | null
  objective?: string | null
  scope?: string | null
  out_of_scope?: string | null
  test_approach?: string | null
  risk_assessment?: unknown[] | null
  test_types?: unknown[] | null
  entry_criteria?: unknown[] | null
  exit_criteria?: unknown[] | null
  environments?: unknown[] | null
  automation_approach?: string | null
  defect_management?: string | null
  change_type: string
  change_summary?: string | null
  changed_fields: string[]
  changed_by_id?: string | null
  changed_by_name?: string | null
  source?: string | null
  created_at: string
}

export interface TestStrategyRestoreResult {
  strategy: TestStrategy
  from_version: number
  /** false: the strategy already read as that version, nothing was written. */
  restored: boolean
}

export interface AuditLogEntry {
  id: string
  entity_type: string
  entity_id: string
  project_id?: string
  action: string
  actor_id?: string
  actor_name?: string
  old_values?: Record<string, unknown> | null
  new_values?: Record<string, unknown> | null
  details?: string | null
  reason?: string | null
  transition_from?: string | null
  transition_to?: string | null
  /** `session` or `api_key`; null for a change the worker made and for an old entry. */
  actor_credential_kind?: string | null
  created_at: string
  /** What the entry is about today, and where this page opens it; null for something that is gone. */
  subject_name?: string | null
  link_kind?: AuditLinkKind | null
  link_id?: string | null
}

export type AuditLinkKind =
  'case' | 'plan' | 'run' | 'requirement' | 'shared_steps' | 'baseline' | 'folder' | 'suite' | 'strategy'

export interface AIGenerateResponse {
  test_cases: Partial<ManagedTestCase>[]
  coverage_summary?: string
  gaps_noted: string[]
  created_ids: string[]
}

export interface AICoverageResponse {
  coverage_score?: number
  covered_areas?: string[]
  uncovered_areas?: string[]
  recommended_new_tests?: Array<{ title: string; priority: string; rationale: string }>
  summary?: string
}

/** W13 TCL-03 adds `flaky_active` and `no_owner` (the server's `EVIDENCE_GAP_KINDS`). */
export type TestCaseEvidenceGapKind = 'never_executed' | 'automation_vanished' | 'flaky_active' | 'no_owner'

export interface TestCaseEvidenceGapItem {
  id: string
  project_id: string
  title: string
  status: TestCaseLifecycleState
  canonical_test_case_id?: string | null
  canonical_status?: string | null
  deleted_observed_at?: string | null
  last_executed_at?: string | null
  /** W13 `no_owner`: `unassigned` | `deactivated`. */
  owner_state?: string | null
  /** W13 `flaky_active`. */
  flaky_score?: number | null
  flaky_confidence?: string | null
}

export interface TestCaseEvidenceGapResponse {
  items: TestCaseEvidenceGapItem[]
  total: number
}

// ── Duplicate Detection (Phase 4) ──────────────────────────────────────────
// Mirrors backend ``app.models.schemas`` Duplicate* models exactly.

export type DuplicateBand = 'exact' | 'strong' | 'possible'
export type DuplicateMethod = 'fingerprint' | 'structural' | 'semantic'
export type DuplicateCandidateStatus = 'open' | 'merged' | 'dismissed'

/** Minimal reference to one ManagedTestCase in a duplicate pair. */
export interface DuplicateCaseRef {
  id: string
  title: string
  suite_name?: string | null
  status?: string | null
}

/** One detected near-duplicate pair with its explainable score breakdown. */
export interface DuplicateCandidate {
  id: string
  project_id: string
  band: DuplicateBand
  score: number
  reason?: string | null
  method: DuplicateMethod
  component_scores?: Record<string, number> | null
  status: DuplicateCandidateStatus
  detected_at: string
  case_a: DuplicateCaseRef
  case_b: DuplicateCaseRef
}

/** Paginated list of duplicate candidates for a project's review queue. */
export interface DuplicateCandidateList {
  items: DuplicateCandidate[]
  total: number
  open_count: number
}

/** Non-destructive merge request body. */
export interface DuplicateMergeRequest {
  candidate_id: string
  keep_case_id: string
  deprecate_loser?: boolean
}

/** Result of a dismiss / merge action on a candidate pair. */
export interface DuplicateActionResult {
  candidate_id: string
  status: DuplicateCandidateStatus
  deprecated_case_id?: string | null
}

/** Summary of a triggered detection sweep over a project's authored cases. */
export interface DuplicateDetectionRunResult {
  project_id: string
  candidates_created: number
  candidates_total: number
  cases_scanned: number
  sampled: boolean
  note?: string | null
}

// ── Baselines (TM-3 V3) ────────────────────────────────────────────────────
// Mirrors backend ``app.models.schemas`` TestBaseline* models.

export type TestBaselineSourceKind = 'filter' | 'suite' | 'plan' | 'folder'

/** What a baseline is taken from. `plan` takes `plan_id` alone; the others take the case list's filters. */
export interface TestBaselineSource {
  kind: TestBaselineSourceKind
  plan_id?: string
  suite_name?: string
  /** `folder`: its id, and whether the folders below it are taken too (the server's default: yes). */
  folder?: string
  subfolders?: boolean
  status?: string[]
  test_type?: string[]
  priority?: string[]
  automation?: string
  /** TM-6 L3: `<field key>:<value>`, as in the case list. */
  custom_field?: string[]
}

export interface TestBaselinePreview {
  count: number
  by_status: Record<string, number>
  source_label: string
  /** The digest of these cases and versions: sent back with a signature, which is on nothing else. */
  content_digest?: string
}

export interface TestBaselineCreate {
  project_id: string
  name: string
  description?: string
  release_id?: string
  supersedes_id?: string
  source: TestBaselineSource
  expected_digest?: string
  signature?: TestSignatureInput
}

export interface TestBaseline {
  id: string
  project_id: string
  name: string
  description?: string | null
  release_id?: string | null
  release_name?: string | null
  source_kind: TestBaselineSourceKind
  source_label?: string | null
  source_plan_id?: string | null
  source_plan_version?: number | null
  item_count: number
  content_digest: string
  /** Only on a baseline that came with an imported project: the digest it had in the source project. */
  source_content_digest?: string | null
  supersedes_id?: string | null
  supersedes_name?: string | null
  /** Set when a newer baseline replaced this one. */
  superseded_by_id?: string | null
  superseded_by_name?: string | null
  created_by_name?: string | null
  created_at: string
}

/** What became of a frozen case since. */
export type TestBaselineItemState = 'unchanged' | 'changed' | 'retired' | 'missing'

export interface TestBaselineDetail extends TestBaseline {
  states: Record<TestBaselineItemState, number>
  digest_matches: boolean
}

export interface TestBaselineItem {
  test_case_id: string
  case_version: number
  case_title: string
  case_status?: string | null
  suite_name?: string | null
  current_version?: number | null
  current_status?: string | null
  state: TestBaselineItemState
  /** False: the text of this version was never saved. */
  recorded: boolean
}

export type TestBaselineChange = 'added' | 'removed' | 'changed' | 'unchanged'

export interface TestBaselineCompareItem {
  test_case_id: string
  case_title: string
  suite_name?: string | null
  from_version?: number | null
  to_version?: number | null
  change: TestBaselineChange
}

export interface TestBaselineComparison extends PaginatedResponse<TestBaselineCompareItem> {
  from_id: string
  from_name: string
  to_id: string
  to_name: string
  counts: Record<TestBaselineChange, number>
}

/** One field of `GET /cases/{id}/diff` (TM-3 V6). */
export interface TestCaseFieldDiff {
  field: string
  label: string
  before?: unknown
  after?: unknown
  steps?: Array<{
    position: number
    kind: 'added' | 'removed' | 'changed'
    part?: 'action' | 'expected_result' | null
    before?: string | null
    after?: string | null
  }> | null
  parameters?: Array<{
    name: string
    kind: 'added' | 'removed' | 'changed' | 'masked'
    before?: string | null
    after?: string | null
  }> | null
  requirement_links?: Array<{
    requirement_key: string
    kind: 'added' | 'removed' | 'changed'
    before?: string | null
    after?: string | null
  }> | null
  custom_fields?: Array<{ key: string; name: string; before?: string | null; after?: string | null }> | null
  /** With field `steps`: the shared steps that came, went or are at another version. */
  shared_steps?: Array<{ name: string; before?: number | null; after?: number | null }> | null
  /** With field `file_ids`. */
  files?: Array<{ file_name: string; kind: 'added' | 'removed' }> | null
}

export interface TestCaseVersionDiff {
  test_case_id: string
  from_version: number
  from_label?: string | null
  to_version: number
  to_label?: string | null
  changes: TestCaseFieldDiff[]
}

// ── Test plan runs (TM-5) ───────────────────────────────────────────────────
// Mirrors backend ``app.models.schemas`` TestPlanRun* models.

export type PlanRunState = 'open' | 'closed'
export type PlanRunResultStatus = 'passed' | 'failed' | 'blocked' | 'skipped'
export type PlanRunItemStatus = 'not_run' | PlanRunResultStatus

export interface TestPlanRunCounts {
  total: number
  not_run: number
  passed: number
  failed: number
  blocked: number
  skipped: number
}

export interface TestPlanRun {
  id: string
  project_id: string
  plan_id: string
  plan_name: string
  /** 1, 2, 3 … within the plan. */
  number: number
  name: string
  state: PlanRunState
  /** `person` | `result` (a plan's first result opened it) | `import` (results from before runs existed). */
  source: string
  /** The plan's newest run: the one the plan's own results and counts show. */
  current: boolean
  plan_version?: number | null
  release_id?: string | null
  release_name?: string | null
  build?: string | null
  /** Null while a run has no environment, and after its environment was deleted: the name stays. */
  environment_id?: string | null
  environment_name?: string | null
  counts: TestPlanRunCounts
  created_by_name?: string | null
  created_at: string
  closed_by_name?: string | null
  closed_at?: string | null
}

export interface TestPlanRunList extends PaginatedResponse<TestPlanRun> {
  /** The plan has results from before runs existed that no run holds yet. */
  older_results: boolean
}

export interface TestPlanRunDetail extends TestPlanRun {
  /** Test cases the plan gained since the run was started. */
  new_cases: number
  /** Results recorded in the run, repeats included. */
  result_count: number
}

/** A new run's name (none: "Run 3", from its number), release and build; one run is started for each environment. */
export interface TestPlanRunStart {
  name?: string
  release_id?: string
  build?: string
  environment_ids?: string[]
}

/** The run that was started; with several environments the last one, which the plan shows. */
export interface TestPlanRunStarted extends TestPlanRunDetail {
  started: string[]
}

/** An edit of an open run: only what is sent changes; null clears the release, the build or the environment. */
export interface TestPlanRunFields {
  name?: string
  release_id?: string | null
  build?: string | null
  environment_id?: string | null
}

export interface TestPlanRunItem {
  id: string
  run_id: string
  /** Null: the test case was taken out of the plan since. */
  plan_item_id?: string | null
  test_case_id: string
  case_title: string
  suite_name?: string | null
  /** The version the run was started with. */
  case_version: number
  /** The case's version today; null: it is no longer in the project. */
  current_version?: number | null
  status: PlanRunItemStatus
  result_count: number
  executed_by_name?: string | null
  executed_at?: string | null
  notes?: string | null
  duration_minutes?: number | null
  ran_version?: number | null
  failed_steps: number
  /** Who is to run it; null: nobody in particular. */
  assigned_to_id?: string | null
  assigned_to_name?: string | null
}

export interface TestPlanRunStep {
  step_number: number
  action: string
  expected_result?: string | null
  shared_block_id?: string | null
  shared_block_version?: number | null
}

export interface TestPlanRunStepOutcome {
  step_number: number
  status: PlanRunResultStatus
  note?: string | null
}

export interface TestPlanRunResult {
  id: string
  number: number
  status: PlanRunResultStatus
  notes?: string | null
  duration_minutes?: number | null
  case_version?: number | null
  recorded_by_name?: string | null
  recorded_at: string
  /** `person` | `import` (recorded before runs existed). */
  source: string
  steps: TestPlanRunStepOutcome[]
  files: TestPlanRunFile[]
  defects: TestPlanRunDefect[]
}

/** TM-5 X4: a screenshot, a log or another file on a result. */
export interface TestPlanRunFile {
  id: string
  result_id: string
  file_name: string
  media_type: string
  size_bytes: number
  /** `clean`; `not_scanned`: no malware scanner is set up. */
  scan_status: string
  uploaded_by_name?: string | null
  uploaded_at: string
  /** The reader attached it, or may remove what others attached. */
  can_remove: boolean
}

/** What the server takes as a file. */
export interface TestPlanRunFileRules {
  extensions: string[]
  max_bytes: number
  /** The most files one result holds. */
  per_result: number
}

export type DefectPriority = 'P0' | 'P1' | 'P2' | 'P3'

/** TM-5 X7: a defect as the run screens show it. */
export interface TestPlanRunOpenDefect {
  id: string
  title: string
  severity?: DefectPriority | null
  status: string
  /** A QA lead has not approved it yet. */
  waits_for_review: boolean
  jira_key?: string | null
  jira_url?: string | null
}

export interface TestPlanRunDefect extends TestPlanRunOpenDefect {
  linked_by_name?: string | null
  linked_at: string
  /** The reader linked it, or may remove what others linked. */
  can_remove: boolean
}

export interface TestPlanRunLinkableDefect extends TestPlanRunOpenDefect {
  /** Already on another result of this test case. */
  same_case: boolean
}

/** What the defect form starts with, from the failed result. */
export interface TestPlanRunDefectDraft {
  title: string
  description: string
  severity: DefectPriority
  component?: string | null
  /** Where a Jira issue would be filed; null: `jira_refusal` says why none can be. */
  jira_project_key?: string | null
  jira_refusal?: string | null
  /** Every defect of this person waits for a QA lead. */
  always_reviewed: boolean
}

export interface TestPlanRunDefectInput {
  title: string
  description?: string
  severity: DefectPriority
  component?: string
  file_in_jira: boolean
}

export interface TestPlanRunItemDetail extends TestPlanRunItem {
  run_state: PlanRunState
  /** False: the text of this version was never saved, so its steps are not known. */
  recorded: boolean
  objective?: string | null
  preconditions?: string | null
  test_data?: string | null
  expected_result?: string | null
  steps: TestPlanRunStep[]
  /** Those of the version that is run. */
  shared_steps?: SharedStepUse[] | null
  files?: TestCaseFile[] | null
  file_rules: TestPlanRunFileRules
  /** Newest first, at most 100. */
  results: TestPlanRunResult[]
  /** The next test case of the run without a result; null: every one has a result. */
  next_not_run_id?: string | null
  /** Why the reader cannot record a result (the test case is assigned to someone else); null: they can. */
  record_refusal?: string | null
}

/** No `status`: the result follows from the steps. */
export interface TestPlanRunResultInput {
  status?: PlanRunResultStatus
  notes?: string
  duration_minutes?: number
  steps?: TestPlanRunStepOutcome[]
}

export interface TestPlanRunPerson {
  id: string
  name: string
  username: string
}

export interface TestPlanRunAssignOptions {
  /** The members of the project who may record results. */
  people: TestPlanRunPerson[]
  /** A null name: the test cases without a suite. */
  suites: Array<{ suite_name?: string | null; cases: number; unassigned: number }>
}

/** Who gets which test cases of a run: chosen ones, one suite, or all of them. `assignee_id` null: nobody. */
export type TestPlanRunAssignInput = { assignee_id: string | null } & (
  | { scope: 'run' }
  | { scope: 'cases'; run_item_ids: string[] }
  | { scope: 'suite'; suite_name: string | null }
)

export interface TestPlanRunAssigned {
  /** The ones that changed hands. */
  assigned: number
  assignee_name?: string | null
}

/** A test case of an open run that is assigned to me. */
export interface MyExecution {
  run_item_id: string
  case_title: string
  suite_name?: string | null
  status: PlanRunItemStatus
  run_id: string
  run_name: string
  plan_name: string
  project_id: string
  project_name: string
  environment_name?: string | null
  release_name?: string | null
  build?: string | null
  assigned_at?: string | null
  assigned_by_name?: string | null
}

export interface MyExecutionList extends PaginatedResponse<MyExecution> {
  /** Test plan runs are on: in the project asked about, or in one that has something for me. */
  enabled: boolean
  /** The ones without a result, whatever is listed. */
  to_do: number
}

export type TestEnvironmentType = 'development' | 'test' | 'staging' | 'production' | 'browser' | 'device' | 'other'

export interface TestEnvironment {
  id: string
  project_id: string
  name: string
  type: TestEnvironmentType
  /** Test plan runs that name it. */
  runs: number
  created_at: string
}

export interface TestPlanRunReportPerson {
  /** Null: the account was deleted. */
  user_id?: string | null
  name?: string | null
  /** Test cases whose newest result is theirs, and how they came out. */
  recorded: number
  passed: number
  failed: number
  blocked: number
  skipped: number
  assigned: number
  to_do: number
}

export interface TestPlanRunBurndownPoint {
  at: string
  /** Test cases without a result at that time. */
  remaining: number
}

/** TM-4 A5: what closing the run now would sign. */
export interface TestPlanRunSignOff extends TestPlanRunCounts { content_digest: string }

export interface TestPlanRunReport {
  run: TestPlanRunDetail
  generated_at: string
  /** At most 200; `suites_total` is all of them. A null name: the test cases without a suite. */
  suites: Array<{ suite_name?: string | null; counts: TestPlanRunCounts }>
  suites_total: number
  people: TestPlanRunReportPerson[]
  /** Test cases without a result that nobody is assigned to. */
  unassigned_to_do: number
  /** This run and the ones started together with it, one per environment. */
  environments: Array<{
    run_id: string; number: number; name: string; state: PlanRunState; environment_name?: string | null; counts: TestPlanRunCounts
  }>
  burndown: TestPlanRunBurndownPoint[]
  /** Failed, then blocked; at most 200, `problems_total` is all of them. */
  problems: TestPlanRunItem[]
  problems_total: number
}
