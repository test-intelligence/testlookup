import type { ReviewEnvelopeFields } from '@/types/review'
import type { ContractFindings, LogFindings } from '@/types/specialistEvidence'
import { api } from './api'

export interface RunSummary {
  id: string
  build_number: string
  branch: string | null
  status: string
  total_tests: number
  passed_tests: number
  failed_tests: number
  ingestion_attempted_tests?: number | null
  ingestion_rejected_tests?: number
  ingestion_complete?: boolean | null
  ingestion_rejection_reasons?: Array<{
    row_index: number
    fingerprint: string
    error_type: string
    code?: string
  }> | null
  skipped_tests: number
  broken_tests: number
  unknown_tests?: number
  pass_rate: number | null
  duration_ms: number | null
  start_time: string | null
  end_time: string | null
  ocp_namespace: string | null
  primary_suite_name?: string | null
  suite_names?: string[] | null
}

export interface ExecutivePanelMetrics {
  build_number: string
  branch: string
  total_tests: number
  passed: number
  failed: number
  skipped: number
  pass_rate: number
  duration_seconds: number | null
  failure_clusters: number
  anomaly_count: number
}

export interface DominantFailure {
  category: string
  count: number
  percentage: number
}

export interface BaselineComparisonPanel {
  pass_rate_delta: number
  new_failures: number
  resolved: number
  classification: string
}

export interface ExecutivePanel {
  headline: string
  /** The stored release decision's recommendation; null when there is none (D-145). */
  status_signal: 'GO' | 'CONDITIONAL_GO' | 'NO_GO' | null
  risk_score: number | null
  metrics: ExecutivePanelMetrics
  dominant_failure: DominantFailure | null
  key_takeaways: string[]
  baseline_comparison: BaselineComparisonPanel | null
  next_actions: string[]
}

export interface StructuredSummary {
  executive_summary: string | null
  executive_panel: ExecutivePanel | null
  layer1_executive: string | null
  layer2_incident: {
    what_failed?: string
    likely_cause?: string
    scope?: string
    criticality?: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'
    release_impact?: 'GO' | 'CONDITIONAL_GO' | 'NO_GO'
    failure_breakdown?: Record<string, number>
  } | null
  layer3_evidence: {
    top_stack_traces?: string[]
    log_anomalies?: string[]
    flaky_test_ids?: string[]
    similar_historical_failures?: string[]
    /** "unavailable" when the search for them failed; absent when it ran, whatever it found. */
    similar_failures_status?: 'unavailable'
    data_sources_used?: string[]
  } | null
  layer4_action_plan: {
    immediate_mitigation?: string
    fix_recommendations?: string[]
    validation_steps?: string[]
    rollback_guidance?: string
    owner_hints?: Record<string, string>
  } | null
  decision_intelligence?: DecisionIntelligence | null
  decision_report_verification?: DecisionReportVerification | null
  decision_report?: DecisionReportVersion | null
  latest_decision_attempt?: DecisionReportAttempt | null
  generated_at: string | null
  schema_version: number
}

export interface DecisionVerificationCheck {
  name: string
  status: 'pass' | 'fail' | 'warn'
  detail?: Record<string, unknown>
}

export interface DecisionReportEvaluation {
  schema_version?: number
  status: 'pass' | 'warn' | 'fail'
  metrics?: Record<string, number | null>
  unavailable_metrics?: string[]
  checks?: Array<{
    name: string
    status: 'pass' | 'warn' | 'fail' | 'not_evaluated'
    detail?: Record<string, unknown>
  }>
}

export interface DecisionReportVerification {
  schema_version?: number
  status: 'pending' | 'passed' | 'failed'
  repair_attempted?: boolean
  repairs?: string[]
  checks?: DecisionVerificationCheck[]
  initial_checks?: DecisionVerificationCheck[]
  unresolved_failures?: string[]
  verified_at?: string
  durable_snapshot?: {
    schema_version?: number
    content_sha256?: string
    signature_key_id?: string
  }
  policy_replay?: Record<string, unknown>
  release_record_comparison?: Record<string, unknown>
  report_evaluation?: DecisionReportEvaluation
  error?: string
}

export interface DecisionReportVersion {
  report_id: string
  report_version: number
  supersedes_report_id?: string | null
  status: "published"
  generated_at: string
}

export type DecisionReportVersionSummary = DecisionReportVersion

export type DecisionReportFeedbackKind = 'utility' | 'claim_correction'
export type DecisionReportUtilityRating = 'useful' | 'partially_useful' | 'not_useful'
export type DecisionReportCorrectionType = 'category' | 'cause' | 'flaky' | 'release'

export interface DecisionReportFeedbackPayload {
  report_version: number
  feedback_kind: DecisionReportFeedbackKind
  utility_rating?: DecisionReportUtilityRating
  claim_id?: string
  correction_type?: DecisionReportCorrectionType
  corrected_value?: string | boolean
  reason?: string
  evidence_ids?: string[]
  idempotency_key?: string
}

export interface DecisionReportFeedbackResponse {
  feedback_id: string
  status: 'recorded' | 'already_recorded'
  report_id: string
  report_version: number
  feedback_kind?: DecisionReportFeedbackKind
}export interface DecisionReportAttempt {
  pipeline_run_id: string
  status: 'published' | 'rejected'
  verification_status: 'passed' | 'failed'
  at: string
}

export interface DecisionIntelligence {
  schema_version: number
  status: 'complete' | 'degraded'
  generated_at: string
  metrics: Record<string, number>
  metric_snapshot?: {
    schema_version: number
    definition_version: string
    window: { kind: 'single_run'; test_run_id: string }
    values: Record<string, number>
    denominators: Record<string, number>
    source_fields: Record<string, string>
    quality_flags: Array<{
      code: string
      severity: 'warning' | 'error'
      detail: string
    }>
    content_sha256: string
  }
  run_evidence_bundle_sha256?: string
  failure_clusters: Array<Record<string, unknown>>
  deep_findings: Record<string, Record<string, unknown>>
  flaky_findings: Array<Record<string, unknown>>
  test_health_findings: Array<Record<string, unknown>>
  release_decision: {
    recommendation?: 'GO' | 'CONDITIONAL_GO' | 'NO_GO'
    risk_score?: number
    composite_risk?: number
    reasoning?: string
    blocking_issues?: string[]
    conditions_for_go?: string[]
    dimension_scores?: Record<string, number>
    policy_id?: string | null
    policy_name?: string
    score_model_version?: string
  } | null
  quality_review: {
    missing_or_failed_specialists: string[]
    contradictions: Array<Record<string, unknown>>
    /** Coverage audit from gap_detection_agent. Null on reports
     *  generated before it was published -- absent is NOT "no gaps". */
    gap_report: Record<string, unknown> | null
    refined_report: Record<string, unknown> | null
    requires_human_review: boolean
    data_quality_flags?: Array<{
      code: string
      severity: 'warning' | 'error'
      detail: string
    }>
  }
  claims?: DecisionClaim[]
  proposed_actions?: ProposedAction[]
  /**
   * W23d AGT-14 / AGT-15: the API contract stage's and the log stage's findings, copied by the decision report
   * (free-form dicts; read them through `parseContractFindings` / `parseLogFindings`). Absent on reports
   * written without those stages — the `Specialist evidence` row then renders nothing.
   */
  contract_findings?: ContractFindings | null
  log_findings?: LogFindings | null
  source_stages: string[]
  evidence_bundle_sha256: string
  verification: DecisionReportVerification
}

export interface DecisionClaim {
  claim_id: string
  kind: 'fact' | 'inference' | 'unknown' | 'recommendation'
  text: string
  confidence: number
  confidence_basis: string
  evidence: Array<Record<string, unknown>>
  counter_evidence: Array<Record<string, unknown>>
  source_stage: string
  freshness?: string | null
  hypothesis?: boolean
}

export interface ProposedAction {
  action_id: string
  title: string
  owner: string
  rationale: string
  evidence: Array<Record<string, unknown>>
  risk: 'low' | 'medium' | 'high' | 'unknown'
  required_permission: string
  idempotency_key: string
  status: 'proposed'
}
export interface DimensionScore {
  name: string
  label: string
  score: number        // 0-100
  weight: number
  contribution: number // score * weight
}

export interface FailureClusterIntel {
  id: string
  cluster_id: string
  label: string
  size: number
  representative_error: string | null
  member_test_ids: string[]
  cohesion_score: number | null
  criticality_level: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW' | null
  dimension_scores: DimensionScore[]
}

export interface AnalysisItem {
  test_case_id: string
  failure_category: string
  root_cause_summary: string | null
  confidence_score: number | null
  is_flaky: boolean
  requires_human_review: boolean
  recommended_actions: string[]
  evidence_references: Array<{ source: string; reference_id: string; excerpt: string }>
  role_actions: Record<string, string>
}

export interface ReleaseDecisionIntel {
  recommendation: 'GO' | 'CONDITIONAL_GO' | 'NO_GO'
  risk_score?: number
  composite_risk: number | null
  blocking_issues: string[]
  conditions_for_go: string[]
  reasoning: string
  /** The reason a person gave when overriding the decision; null when nobody did (D-99). */
  human_override?: string | null
}

export interface PipelineStage {
  stage_name: string
  status: string
  started_at: string | null
  completed_at: string | null
  skipped_reason: string | null
  execution_path: string | null
  fallback_used: boolean | null
}

export interface RegressionCluster {
  cluster_id: string
  label: string
  size: number
  classification: string
}

export interface ClassifiedFailure {
  name: string
  classification: string
}

export interface CommitRange {
  from_commit: string | null
  to_commit: string | null
  same_commit: boolean
}

export interface ConfigDriftEntry {
  field: string
  old_value: string | null
  new_value: string | null
}

export interface BaselineDiff {
  baseline_run_id: string | null
  baseline_build_number: string | null
  pass_rate_delta: number | null
  new_failures: string[]
  resolved_failures: string[]
  regression_classification: string
  // Cluster-level classification
  regression_clusters: RegressionCluster[]
  classified_new_failures: ClassifiedFailure[]
  suites_impacted_delta: number
  current_suite_count: number
  baseline_suite_count: number
  // Epic 3: commit/config drift
  commit_range: CommitRange | null
  config_drift: ConfigDriftEntry[]
  selection_reason: string
}

export interface DefectCandidate {
  cluster_id: string
  label: string
  severity_hint: string
  failure_category: string
  confidence: number
  recommended_actions: string[]
  // ROI-01: lifecycle fields from persisted candidates
  status?: 'pending' | 'promoted' | 'duplicate' | 'dismissed'
  duplicate_detected?: boolean
  duplicate_defect_id?: string | null
  promoted_defect_id?: string | null
  composite_score?: number
}

export interface SummaryModes {
  available: string[]
  default: string
}

export interface Provenance {
  schema_version: number
  fallback_used: boolean
  generated_by: string
  tools_used_count: number
  generated_at: string | null
  // Epic 4: trustworthy AI provenance
  confidence: number | null
  confidence_reason: string | null
  evidence_count: number
  sources_used: string[]
  deterministic_checks_used: string[]
}

export interface RunIntelligence extends ReviewEnvelopeFields {
  run: RunSummary
  structured_summary: StructuredSummary | null
  failure_clusters: FailureClusterIntel[]
  category_breakdown: Record<string, number>
  affected_suites: Array<{ suite: string; failed_count: number }>
  top_analyses: AnalysisItem[]
  avg_confidence: number
  release_decision: ReleaseDecisionIntel | null
  role_actions: Record<string, string>
  pipeline_stages: PipelineStage[]
  intelligence_available: boolean
  all_green: boolean
  dimension_scores: DimensionScore[]
  what_changed_since_last_good_run: BaselineDiff | null
  defect_candidates: DefectCandidate[]
  summary_modes: SummaryModes | null
  provenance: Provenance | null
  partial_errors: string[] | null
  deep_pipeline_status?: {
    pipeline_run_id?: string | null
    status: string
    started_at: string | null
    completed_at: string | null
    workflow_type?: string
  } | null
  _snapshot?: { cached: boolean; stale: boolean; just_refreshed?: boolean }
}

export interface Citation {
  source: string
  excerpt: string
  test_id: string
}

export interface RunModeSummary {
  test_run_id: string
  mode: string
  executive_summary: string | null
  markdown_report: string
  layer1_executive: string | null
  layer2_incident: StructuredSummary['layer2_incident']
  layer3_evidence: StructuredSummary['layer3_evidence']
  layer4_action_plan: StructuredSummary['layer4_action_plan']
  executive_panel?: ExecutivePanel | null
  fallback_used: boolean
  generated_at: string | null
  citations: Citation[]
  similar_failures: Array<{ test_name?: string } | string>
  provenance: {
    schema_version: number
    data_sources_used: string[]
    fallback_used: boolean
    generated_at: string
  } | null
}

export interface ScoringDimension {
  name: string
  weight: number
  description: string
}

/**
 * GATE-05: which policy a project-scoped scoring model came from. `level` is
 * `project` (the project's active policy), `system` (the deployment default
 * policy) or `hardcoded` (no active policy: config defaults, name null).
 */
export interface ScoringModelPolicy {
  policy_id: string | null
  name: string | null
  version: number | null
  level: 'project' | 'system' | 'hardcoded'
}

export interface ScoringModel {
  version: number
  go_threshold: number
  no_go_threshold: number
  dimensions: ScoringDimension[]
  /** Present only when the model was asked for a project or run. */
  pass_rate_minimum?: number
  pass_rate_hard_floor_factor?: number
  policy?: ScoringModelPolicy
}

/** Whose verdict the model should describe: a project, or a run's project. */
export interface ScoringModelScope {
  projectId?: string | null
  runId?: string | null
}

export const runIntelligenceService = {
  async get(runId: string, include?: string, reportVersion?: number | null): Promise<RunIntelligence> {
    const params: Record<string, string | number> = {}
    if (include) params.include = include
    if (reportVersion != null) params.report_version = reportVersion
    const { data } = await api.get<RunIntelligence>(`/api/v1/runs/${runId}/intelligence`, { params })
    return data
  },

  async getReportVersions(runId: string): Promise<DecisionReportVersionSummary[]> {
    const { data } = await api.get<DecisionReportVersionSummary[]>(
      `/api/v1/runs/${encodeURIComponent(runId)}/decision-reports`,
    )
    return data
  },

  async getSummary(runId: string, mode: 'executive' | 'developer' | 'manager'): Promise<RunModeSummary> {
    const { data } = await api.get<RunModeSummary>(`/api/v1/runs/${runId}/summary`, { params: { mode } })
    return data
  },

  async getBaselineDiff(runId: string): Promise<BaselineDiff> {
    const { data } = await api.get<BaselineDiff>(`/api/v1/runs/${runId}/baseline-diff`)
    return data
  },

  /**
   * The risk scoring model. Scoped to a project (or a run's project), it is the
   * model that project's verdict applies: its active release-gate policy's
   * weights and thresholds, and which policy that is. Unscoped, the
   * deployment default.
   */
  async getScoringModel(scope: ScoringModelScope = {}): Promise<ScoringModel> {
    const params = scope.projectId
      ? { project_id: scope.projectId }
      : scope.runId
        ? { run_id: scope.runId }
        : null
    const { data } = params
      ? await api.get<ScoringModel>('/api/v1/scoring-model', { params })
      : await api.get<ScoringModel>('/api/v1/scoring-model')
    return data
  },

  async refreshIntelligence(runId: string): Promise<RunIntelligence> {
    const { data } = await api.post<RunIntelligence>(`/api/v1/runs/${runId}/intelligence/refresh`)
    return data
  },
}

export async function submitDecisionReportFeedback(
  runId: string,
  reportId: string,
  payload: DecisionReportFeedbackPayload,
): Promise<DecisionReportFeedbackResponse> {
  const response = await api.post<DecisionReportFeedbackResponse>(
    `/api/v1/runs/${encodeURIComponent(runId)}/decision-reports/${encodeURIComponent(reportId)}/feedback`,
    payload,
  )
  return response.data
}
