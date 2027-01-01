/**
 * W13 "test-library" wire shapes (TCL-01, TCL-03, TCL-04, TCL-05, TCL-06).
 *
 * Mirrors the backend's `app.models.schemas` models of the same names. Every
 * enum-like field is a plain `string` (the vocabularies live in ONE backend
 * module, `core/test_library_vocab.py`); every text field is rendered as React
 * TEXT, never as HTML, an `href` or a `style`.
 */
import type { ManagedTestCase, TestCaseFieldDiff, TestStep } from './test-management'

// ── TCL-03: library health (GET /api/v1/test-management/health) ────────────

export interface LibraryHealthComponent {
  /** `automation` | `stale_drafts` | `review_freshness` | `retired_in_open_plans` */
  key: string
  label: string
  weight: number
  /** False when its denominator is 0 (then value / numerator are null). */
  measured: boolean
  /** The component's 0..100 score. */
  value?: number | null
  numerator?: number | null
  denominator?: number | null
  /** One sentence with both numbers, e.g. "13 of 34 cases automated (target 60 %)". */
  detail: string
}

export interface LibraryCaseRow {
  id: string
  title: string
  status: string
  /** Full name, else username; null = nobody. */
  owner?: string | null
  /** Review queue: days in review; stale lists: days since the last change. */
  age_days?: number | null
  /** "flaky score 0.72 (high confidence)" / "owner deactivated" / "unassigned". */
  detail?: string | null
}

export interface LibraryCaseList {
  /** Every match: a count, not the page length. */
  total: number
  /** At most five (the preview). */
  items: LibraryCaseRow[]
  measured?: boolean
  /** When not measured: the server's sentence. */
  reason?: string | null
}

export interface ReviewQueueSummary extends LibraryCaseList {
  /** Null when the queue is empty. */
  oldest_age_days?: number | null
}

export interface StrategyGapRead {
  kind: string
  /** `critical` | `warn` */
  severity: string
  title: string
  detail: string
  /** The pill's number (cases; for automation_below_target the % points gap). */
  count: number
  pill: string
}

export interface RequirementGap {
  /** The key as first written (a link's typed key, else the extracted id). */
  key: string
  normalized_key: string
  /** `no_link` | `related_only` | `partly_verified` */
  reason: string
  /** `record` | `link` | `generation_batch` | `knowledge_source` */
  sources: string[]
  linked_cases?: number
  batch_claimed_cases?: number
}

export interface RequirementCoverageSummary {
  /** False when the project knows no requirement key. */
  measured: boolean
  known: number
  verified: number
  partly_verified: number
  gaps: number
  /** A source held more than 5,000 keys: the counts are lower bounds. */
  truncated?: boolean
  reason?: string | null
  top_gaps?: RequirementGap[]
}

export interface LibraryHealth {
  project_id: string
  computed_at: string
  /** False when the project has no non-retired authored case. */
  measured: boolean
  total_cases: number
  active_cases: number
  retired_cases: number
  automated_cases: number
  automation_target_pct: number
  stale_drafts: number
  retired_in_open_plans: number
  avg_age_days?: number | null
  older_than_180_days?: number
  older_than_180_pct?: number | null
  /** 0..100; null when not measured. */
  score?: number | null
  /** `Healthy` | `Needs attention` | `At risk`, or D-65's `Getting started` (fewer than 10 cases: no verdict yet); null when not measured. */
  tag?: string | null
  components: LibraryHealthComponent[]
  review_queue: ReviewQueueSummary
  strategy_gaps: StrategyGapRead[]
  flaky_active: LibraryCaseList
  no_owner: LibraryCaseList
  /** The authored suite names (the Suite filter's options), sorted, at most 500. */
  suite_names: string[]
  suite_names_total: number
  /** Null when the traceability flag is off for the project. */
  requirements?: RequirementCoverageSummary | null
}

// ── TCL-04: import (POST /api/v1/test-management/cases/import) ─────────────

export interface ImportHeaderReport {
  recognised: string[]
  ignored: string[]
  unknown: string[]
}

export interface ImportDuplicateOf {
  case_id?: string | null
  title?: string | null
  /** An earlier row of the same file. */
  row?: number | null
}

export interface ImportRowResult {
  /** The spreadsheet row number (the header is row 1). */
  row: number
  /** `create` | `duplicate` | `invalid` | `created`; in `upsert` mode also `update` | `unchanged` | `conflict` | `updated`; `skipped`: a stopped import did not come to it. */
  outcome: string
  title?: string | null
  reasons?: string[]
  warnings?: string[]
  duplicate_of?: ImportDuplicateOf | null
  /** The created case, or (upsert) the case the row names. */
  case_id?: string | null
  /** Upsert: the fields an `update` / `updated` row changes, as the API names them (`steps`, `feature_area`). */
  changed_fields?: string[]
  /** Upsert, `update` / `updated`: both sides of each change (null: more than one answer shows). */
  changes?: ImportFieldChange[] | null
  /** With `apply_status`: the status the row gives its case. */
  new_status?: string | null
  /** Several feature files (a `.zip`): the file the row's scenario is from, and the line it starts on. No line: the row is that file, which could not be read. */
  source_file?: string | null
  source_line?: number | null
}

/** As in `GET /cases/{id}/diff`, for a stored case and the row; also `owner` (a username) and `folder_path`. */
export type ImportFieldChange = TestCaseFieldDiff

export interface ImportSummary {
  rows: number
  create: number
  duplicate: number
  invalid: number
  created?: number
  /** Upsert mode only (0 otherwise): rows that will update, equal the stored case, or lost a version check. */
  update?: number
  unchanged?: number
  conflict?: number
  updated?: number
}

/** TM-1 I4: what became of one column of the file. */
export interface ImportFileColumn {
  name: string
  /** `read` (by its own name) | `mapped` | `left_out` (by the mapping) | `ignored` (export-only) | `unknown` (not imported) */
  state: string
  reads_as: string | null
}

/** TM-1 I4: one of the different values of the file's Priority or Type column. */
export interface ImportFileValue {
  /** `Priority` | `Type` */
  column: string
  value: string
  rows: number
  mapped: boolean
  /** What a row with it gets; null: such a row is not imported. */
  reads_as: string | null
}

/** TM-1 I4: what a mapping of the file can change. */
export interface ImportMappingReport {
  /** The first 200 of the file. */
  columns: ImportFileColumn[]
  /** The columns this import reads, the project's own fields included. */
  targets: string[]
  values: ImportFileValue[]
  /**
   * TM-1 I5: whose export the file is: "TestRail", "Zephyr Scale", "Xray", "Zephyr Squad" or "Jira" of an XML file,
   * "qTest" of an Excel workbook. Absent for any other file.
   */
  tool?: string | null
}

/** TM-1 I4: what the file's own columns and words are read as; a column that maps to null is left out. */
export interface ImportMapping {
  columns: Record<string, string | null>
  values: Record<string, Record<string, string>>
}

/** `create` adds every row as a new Draft; `upsert` also updates the cases a row names by ID (TM-1 I1). */
export type ImportMode = 'create' | 'upsert'

export interface TestCaseImportResponse {
  project_id: string
  dry_run: boolean
  file_name: string
  /** `csv` | `xlsx` | `gherkin` */
  format: string
  /** `create` | `upsert` (absent from an older server: `create`). */
  mode?: string
  /** The Status column is applied too (an administrator's choice). */
  apply_status?: boolean
  headers: ImportHeaderReport
  summary: ImportSummary
  rows: ImportRowResult[]
  /** TM-6 L1: the folders of the file's Folder path column that the project did not have. */
  new_folders?: string[]
  /** TM-1 I7: the import in the project's list, where it can be undone (null: it changed no case). */
  import_id?: string | null
  mapping_report?: ImportMappingReport | null
}

// ── TM-1 I3, I7: large imports, the list of imports and undo (/case-imports) ──

export type CaseImportStatus = 'queued' | 'running' | 'checked' | 'succeeded' | 'cancelled' | 'failed'

/** The latest undo of an import; its three counts are over every undo it had. */
export interface CaseImportUndo {
  id: string
  status: CaseImportStatus
  requested_by: string | null
  requested_at: string
  finished_at: string | null
  total_rows: number | null
  done_rows: number
  cancelling: boolean
  deprecated: number
  restored: number
  skipped: number
  error: string | null
}

/** One import of the project, or the caller's own check of a file (`kind` `check`: no test case is written yet). */
export interface CaseImport {
  id: string
  project_id: string
  kind: 'check' | 'import'
  background: boolean
  status: CaseImportStatus
  file_name: string
  format: string
  mode: string
  apply_status: boolean
  requested_by_id: string | null
  requested_by: string | null
  requested_at: string
  finished_at: string | null
  /** Null while a check still counts them. */
  total_rows: number | null
  done_rows: number
  cancelling: boolean
  headers: ImportHeaderReport
  /** Null: an import from before mappings. */
  mapping_report?: ImportMappingReport | null
  /** The first 200; `new_folders_count` is how many there are. */
  new_folders: string[]
  new_folders_count: number
  error_code: string | null
  error: string | null
  summary: ImportSummary & { skipped: number }
  undo: CaseImportUndo | null
  can_undo: boolean
}

export interface CaseImportList {
  items: CaseImport[]
  total: number
  /** The caller's own check that is in progress or waits to be applied. */
  check: CaseImport | null
}

export interface CaseImportRows {
  rows: ImportRowResult[]
  next_after: number | null
}

// ── TCL-05: the case timeline (GET /cases/{case_id}/timeline) ───────────────

export interface TimelineLink {
  /** `run_result` | `run` | `plan` | `defect` */
  type: string
  run_id?: string | null
  /** A per-run RESULT id (run_result). */
  test_case_id?: string | null
  plan_id?: string | null
  /** TM-5: the test plan run the result is in (`plan`, with test plan runs on). */
  plan_run_id?: string | null
  defect_id?: string | null
  jira_key?: string | null
}

export interface TimelineEntry {
  id: string
  /** `version` | `review_requested` | `review_decided` | `comment` | `plan_execution` | `automated_execution` | `defect` | `requirement` */
  kind: string
  occurred_at: string
  actor_id?: string | null
  /** Null = nobody recorded (shown "not recorded", never blank). */
  actor_name?: string | null
  /** `person` | `ai` | `api` on version rows; `automation` on runs. */
  actor_source?: string | null
  title: string
  detail?: string | null
  status?: string | null
  version?: number | null
  link?: TimelineLink | null
  /** TM-5: the files attached to the result of a `plan_execution`. */
  files?: Array<{ id: string; file_name: string; media_type: string; size_bytes: number }>
}

export interface TestCaseTimeline {
  case_id: string
  kinds: string[]
  items: TimelineEntry[]
  /** Null = the start of the timeline (a stream is paged, not counted). */
  next_cursor?: string | null
  automation_linked?: boolean
}

// ── TCL-06: requirement links and gaps ──────────────────────────────────────

export interface RequirementLink {
  id: string
  test_case_id: string
  requirement_key: string
  normalized_key: string
  requirement_title?: string | null
  /** `verifies` | `partially_verifies` | `related` */
  link_type: string
  created_by_name?: string | null
  created_at: string
  /** Null: a link from before requirement records (TM-7). */
  requirement_id?: string | null
  /** `active` | `retired` */
  requirement_status?: string | null
  external_url?: string | null
}

export interface RequirementLinkList {
  /** Oldest first. */
  items: RequirementLink[]
  total: number
}

export interface TraceabilityGaps {
  project_id: string
  summary: RequirementCoverageSummary
  gaps: RequirementGap[]
  gaps_total: number
  page: number
  size: number
  cases_without_requirements_total: number
  cases_without_requirements: LibraryCaseRow[]
}

// ── TCL-01: a saved case view (a saved_views row's `filters`) ───────────────

export interface CaseViewFilters {
  kind: 'test_case_view'
  statuses?: string[]
  priorities?: string[]
  types?: string[]
  /** `me` (the READER, also in a shared view) or a user id. */
  owner?: string | null
  /** `automated` | `not_automated` */
  automation?: string | null
  suite?: string | null
  q?: string | null
  ai_generated?: boolean | null
  requirement?: string | null
  /** TM-6 L1: a folder's id, or `none` (the cases in no folder). */
  folder?: string | null
  /** False: the folder alone, without the folders below it. */
  subfolders?: boolean
  /** TM-6 L3: `<field key>:<value>` each; several values of one field are alternatives. */
  custom_field?: string[]
}

// ── TM-6 L3: a project's own fields (GET /api/v1/test-management/case-fields) ──

export type CaseFieldType = 'text' | 'number' | 'date' | 'single_choice' | 'multi_choice' | 'user'

/** One value: text, a number, `YYYY-MM-DD`, an option, a list of options, or a user's id. */
export type CustomFieldValue = string | number | string[]
/** A case's values by field key; a field without a value has no key. */
export type CustomFieldValues = Record<string, CustomFieldValue>

export interface CaseField {
  id: string
  project_id: string
  /** What the values are stored under; it stays when the field is renamed. */
  key: string
  name: string
  type: CaseFieldType
  /** Empty for a field that is no choice. */
  options: string[]
  required: boolean
  help_text?: string | null
  position: number
  /** Out of the forms, filters and exports; the history still names it. */
  removed: boolean
  /** Test cases with a value of it; only when the list was asked for it. */
  cases?: number | null
}

export interface CaseFieldList {
  project_id: string
  /** In the forms' order, removed ones included. */
  items: CaseField[]
  /** In use at a time. */
  max_fields: number
}

export interface CaseFieldCreate {
  name: string
  type: CaseFieldType
  options?: string[]
  required: boolean
  help_text?: string | null
}

export interface CaseFieldUpdate {
  name?: string
  options?: string[]
  required?: boolean
  help_text?: string | null
  /** Brings a removed field back. */
  removed?: false
}

export interface CaseFieldDeleted {
  /** False: kept as removed, because saved versions have values of it. */
  deleted: boolean
  cases: number
}

// ── TM-6 L5: what a new test case can start from ────────────────────────────

export interface CaseTemplateContent {
  name: string
  description?: string | null
  test_type?: string | null
  priority?: string | null
  preconditions?: string | null
  steps?: TestStep[] | null
  expected_result?: string | null
  tags?: string[] | null
  custom_fields?: CustomFieldValues | null
}

export interface CaseTemplate extends CaseTemplateContent {
  id: string
  project_id: string
  /** The shared steps among its steps. */
  shared_steps?: SharedStepUse[] | null
  created_at: string
  updated_at: string
}

export interface CaseTemplateList {
  project_id: string
  items: CaseTemplate[]
  max_templates: number
}

// ── TM-6 L2: shared steps (GET /api/v1/test-management/shared-steps) ─────────

/** Shared steps that a test case, a version of one or a template has, at the version it has them. */
export interface SharedStepUse {
  id: string
  name: string
  version: number
  step_count: number
  /** Higher than `version`: the test case can be updated. */
  current_version: number
  /** Taken off the list; the steps stay where they are used. */
  removed: boolean
}

export interface SharedSteps {
  id: string
  project_id: string
  name: string
  description?: string | null
  version: number
  step_count: number
  /** Test cases that have them, at any version. */
  used_by: number
  /** Those of them at an older version. Deprecated and archived ones are not edited, so they do not count. */
  outdated: number
  updated_at: string
  updated_by_name?: string | null
}

export interface SharedStepsList {
  project_id: string
  /** By name. */
  items: SharedSteps[]
  max_blocks: number
}

export interface SharedStepsTestCase {
  id: string
  title: string
  status: ManagedTestCase['status']
  version: number
  /** The versions of the shared steps it has, lowest first. */
  uses_versions: number[]
  /** At an older version, and it can be edited. */
  outdated: boolean
}

export interface SharedStepsDetail extends SharedSteps {
  steps: TestStep[]
  /** By title, at most 1,000. */
  test_cases: SharedStepsTestCase[]
}

export interface SharedStepsVersion {
  version: number
  steps: TestStep[]
  change_summary?: string | null
  changed_by_name?: string | null
  created_at: string
}

export interface SharedStepsWrite {
  name: string
  description: string | null
  steps: Array<{ action: string; expected_result: string | null }>
  change_summary?: string
}

export interface SharedStepsDeleted {
  id: string
  /** False: kept as removed, because test cases or versions of them have the steps. */
  deleted: boolean
  test_cases: number
}

// ── TM-6 L4: files on a test case ───────────────────────────────────────────

export interface TestCaseFile {
  id: string
  file_name: string
  media_type: string
  size_bytes: number
  /** `clean`; `not_scanned`: no malware scanner is set up. */
  scan_status: string
  uploaded_by_name?: string | null
  uploaded_at: string
}

/** What the server takes as a file of a test case. */
export interface TestCaseFileRules {
  extensions: string[]
  max_bytes: number
  /** The most files one test case has. */
  per_case: number
}

// ── TM-6 L1: folders (GET /api/v1/test-management/folders) ──────────────────

export interface TestCaseFolder {
  id: string
  project_id: string
  parent_id?: string | null
  name: string
  /** The names from the top: `Checkout/Payments`. */
  path: string
  /** 1 = at the top. */
  depth: number
  /** In this folder itself, without deprecated and archived cases. */
  cases: number
  /** In the folders below it. */
  cases_below: number
}

export interface TestCaseFolderList {
  project_id: string
  /** A parent before what is in it. */
  items: TestCaseFolder[]
  without_folder: number
  max_depth: number
}

export interface TestCaseFolderDeleted {
  deleted: number
  cases_moved: number
  /** The folder above; null = no folder. */
  moved_to?: string | null
}

/** What the first folders are made from. */
export type FolderSetUpSource = 'suite' | 'feature_area'

export interface FolderSetUpReport {
  project_id: string
  source: string
  dry_run: boolean
  folders: Array<{ path: string; cases: number; new: boolean }>
  /** The folders above them included. */
  folders_new: number
  cases: number
  without_value: number
  left_out: Array<{ value: string; cases: number; reason: string }>
}
