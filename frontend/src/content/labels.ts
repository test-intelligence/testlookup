/**
 * The ONE map of display labels for stored values (issue 998).
 *
 * A page never prints the value the database or the config stores (`QA_ENGINEER`, `slm`, `NO_GO`,
 * `feature_flag.updated`); it asks this module for the words. The stored key stays reachable for an
 * administrator: in a `title`, or under `TechnicalDetails` (`components/ui/TechnicalDetails.tsx`).
 *
 * Three vocabularies already had a home and keep it; this module re-exports them so a page has one import:
 * - roles: `content/roles.ts` (`ROLE_INFO`: a name and one line on what the role can do, from
 *   `backend/app/core/permissions.py`);
 * - result statuses and gate decisions: `components/ui/statusVocabulary.ts` (Go / Conditional / No-Go);
 * - the four public pipeline statuses: `types/agent.ts` (`PUBLIC_PIPELINE_STATUS_LABEL`).
 *
 * Everything else (model tiers, engines, evidence sources, policy fields, activity words) is declared here.
 * `stored-values.test.tsx` beside this file fails when a touched page prints a stored value.
 */
import { decisionLabel } from '@/components/ui/statusVocabulary'
import { PUBLIC_PIPELINE_STATUS_LABEL, type PublicPipelineStatus } from '@/types/agent'

export { ROLE_INFO, roleLabel, rolesSummary } from './roles'
export { DECISION_LABEL, decisionKey, decisionLabel, statusLabel } from '@/components/ui/statusVocabulary'
export { PUBLIC_PIPELINE_STATUS_LABEL }

const own = (map: object, key: string): boolean => Object.prototype.hasOwnProperty.call(map, key)

/**
 * The fallback for a value no map names: `feature_flag.updated` → `Feature flag updated`,
 * `enabled_global` → `Enabled global`. Never the stored spelling; `'—'` when empty.
 */
export function plainLabel(raw: string | null | undefined): string {
  const words = String(raw ?? '').replace(/[._\-\s]+/g, ' ').trim().toLowerCase()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : '—'
}

// ── Model tiers (`services/model_router.py`: deterministic < slm < llm; `auto` starts at the default) ─────────

export interface LabelInfo {
  label: string
  /** One short line: what it costs, how fast it is, or what it means. */
  hint: string
}

export const MODEL_TIER_INFO: Readonly<Record<string, LabelInfo>> = {
  deterministic: { label: 'Rules only', hint: 'no model, fastest' },
  slm: { label: 'Small model', hint: 'fast, low cost' },
  llm: { label: 'Large model', hint: 'most thorough, higher cost' },
  auto: { label: 'Automatic', hint: 'moves up a tier when needed' },
}

export function modelTierLabel(tier: string | null | undefined): string {
  const key = String(tier ?? '').toLowerCase()
  return own(MODEL_TIER_INFO, key) ? MODEL_TIER_INFO[key].label : plainLabel(tier)
}

/** A select option: `Small model, fast, low cost`. */
export function modelTierOption(tier: string | null | undefined): string {
  const key = String(tier ?? '').toLowerCase()
  return own(MODEL_TIER_INFO, key) ? `${MODEL_TIER_INFO[key].label}, ${MODEL_TIER_INFO[key].hint}` : plainLabel(tier)
}

// ── Analysis engines (`analysis_mode` in Settings › AI): described by outcome ────────────────────────────────

export const ANALYSIS_ENGINE_INFO: Readonly<Record<string, LabelInfo>> = {
  auto: { label: 'Auto', hint: 'Uses the best engine that is ready for each run: the trained classifier, then the model, then rules.' },
  llm: { label: 'LLM (AI Agent)', hint: 'Best explanations; needs a model connection.' },
  ml: { label: 'Machine Learning', hint: 'Fast categories from a classifier trained on your results; no model connection.' },
  rules: { label: 'Rules-Based', hint: 'Always available; matches known error patterns, with the plainest explanations.' },
}

export function analysisEngineLabel(mode: string | null | undefined): string {
  const key = String(mode ?? '').toLowerCase()
  return own(ANALYSIS_ENGINE_INFO, key) ? ANALYSIS_ENGINE_INFO[key].label : plainLabel(mode)
}

/** The LLM providers of Settings › AI (`LLM_PROVIDER` in `backend/app/core/config.py`), by their product names. */
export const LLM_PROVIDER_LABEL: Readonly<Record<string, string>> = {
  ollama: 'Ollama',
  lmstudio: 'LM Studio',
  localai: 'LocalAI',
  vllm: 'vLLM',
  openai: 'OpenAI',
  gemini: 'Gemini',
  anthropic: 'Anthropic',
  openrouter: 'OpenRouter',
}

export function llmProviderLabel(provider: string | null | undefined): string {
  const key = String(provider ?? '').toLowerCase()
  return own(LLM_PROVIDER_LABEL, key) ? LLM_PROVIDER_LABEL[key] : String(provider ?? '')
}

/** What a required model is for (`RequiredModel.purpose`). */
export const MODEL_PURPOSE_LABEL: Readonly<Record<string, string>> = {
  llm: 'Language model',
  embedding: 'Embedding model',
  classifier: 'Classifier',
}

export function modelPurposeLabel(purpose: string | null | undefined): string {
  const key = String(purpose ?? '').toLowerCase()
  return own(MODEL_PURPOSE_LABEL, key) ? MODEL_PURPOSE_LABEL[key] : plainLabel(purpose)
}

// ── Evidence sources of a deep run: the Root Cause agent's tools (`AGENT_TOOL_PERMISSIONS`) ──────────────────

export const EVIDENCE_SOURCE_LABEL: Readonly<Record<string, string>> = {
  logs: 'Logs',
  history: 'Run history',
  code_changes: 'Code changes',
  analyze_openshift_pod_events: 'Pod events',
  check_quarantine_status: 'Quarantine status',
  check_test_flakiness: 'Flakiness history',
  compare_builds: 'Build comparison',
  count_failure_kinds: 'Failure kinds',
  detect_log_rate_anomaly: 'Log rate',
  embed_and_cluster: 'Failure grouping',
  fetch_allure_stacktrace: 'Stack traces',
  fetch_app_metrics: 'Application metrics',
  fetch_build_changes: 'Code changes',
  fetch_rest_api_payload: 'API responses',
  get_failure_clusters: 'Failure groups',
  get_release_gate_verdict: 'Release gate verdict',
  get_test_history: 'Run history',
  list_flaky_tests: 'Flaky tests',
  list_recent_runs: 'Recent runs',
  list_run_failures: 'Run failures',
  query_splunk_logs: 'Logs',
  recall_failure_history: 'Past failures',
  recall_similar_failures: 'Similar failures',
  reconstruct_distributed_trace: 'Traces',
  validate_api_contract: 'API contract',
}

export function evidenceSourceLabel(source: string | null | undefined): string {
  const key = String(source ?? '')
  return own(EVIDENCE_SOURCE_LABEL, key) ? EVIDENCE_SOURCE_LABEL[key] : plainLabel(source)
}

// ── Pipeline runs: the four public statuses, and a stage's own status ────────────────────────────────────────

/** A finished run in which a step failed or used its fallback (`isDegradedPipeline`). */
export const PIPELINE_GAPS_LABEL = 'Done with gaps'

/**
 * What a pipeline run's status pill says: `In progress`, `Done, needs review`, `Done`, `Failed`; a finished
 * run with gaps says `Done with gaps` (the reason follows it in the row, from the server's detail).
 */
export function pipelineStatusLabel(status: PublicPipelineStatus, degraded = false): string {
  if (degraded && status !== 'failed' && status !== 'in_progress') return PIPELINE_GAPS_LABEL
  return PUBLIC_PIPELINE_STATUS_LABEL[status]
}

export const STAGE_STATUS_LABEL: Readonly<Record<string, string>> = {
  pending: 'Waiting',
  running: 'Running',
  retry_wait: 'Retrying',
  in_progress: 'In progress',
  completed: 'Done',
  passed: 'Done',
  failed: 'Failed',
  skipped: 'Skipped',
}

export function stageStatusLabel(status: string | null | undefined): string {
  const key = String(status ?? '').toLowerCase()
  return own(STAGE_STATUS_LABEL, key) ? STAGE_STATUS_LABEL[key] : plainLabel(status)
}

// ── Release gate policies ────────────────────────────────────────────────────────────────────────────────────

/**
 * The editor's field labels and one-line meanings: the form, the Compare list and the simulator read this
 * table, so one setting has one name. Meanings follow `services/criticality_service.py` (the dimensions) and
 * `models/schemas.py` (the bands: below `orange_min` is No-Go, from it Conditional, from `yellow_min` Go).
 */
export const POLICY_FIELD_LABELS = {
  thresholds: {
    go_threshold: { label: 'Go below risk score', hint: 'A risk score under this can be a Go (lower is better).' },
    no_go_threshold: { label: 'No-Go from risk score', hint: 'A risk score at or above this is a No-Go.' },
    pass_rate_minimum: { label: 'Pass rate needed for Go', unit: '%', hint: 'A Go also needs at least this pass rate.' },
    pass_rate_hard_floor_factor: {
      label: 'No-Go pass-rate factor',
      // Two lines at the editor's column width: a third pushed the page over its height budget (policy-editor.spec).
      hint: 'No-Go under this × the Go pass rate (0.7 × 90% = 63%).',
    },
  },
  bands: {
    orange_min: { label: 'Conditional starts at', unit: '%', hint: 'Under this pass rate: No-Go.' },
    yellow_min: { label: 'Go starts at', unit: '%', hint: 'Under this pass rate: Conditional.' },
    green_min: { label: 'Green starts at', unit: '%', hint: 'A Go under this pass rate shows yellow.' },
  },
  caps: {
    max_p0_defects: { label: 'P0 defects allowed', hint: 'Open defects of severity P0. 0 means none allowed.' },
    max_flaky_count: { label: 'Flaky tests allowed', hint: 'Tests with a flaky pattern in their last 10 runs. 0 turns this off.' },
    max_new_failures_24h: { label: 'New failures allowed in 24 hours', hint: 'Failures first seen in the last 24 hours. 0 turns this off.' },
  },
  dimensions: {
    user_impact: { label: 'User impact', hint: 'High when product bugs and open defects break what users see.' },
    env_sensitivity: { label: 'Environment sensitivity', hint: 'High when the environment is unstable, not the application.' },
    reproducibility: { label: 'Reproducibility', hint: 'High when failures repeat every time and are not flaky.' },
    regression_likely: { label: 'Likely regression', hint: 'High when this run has failures the earlier runs did not.' },
    hist_recurrence: { label: 'Historical recurrence', hint: 'High when known failures from earlier runs still fail.' },
    blast_radius: { label: 'Blast radius', hint: 'High when failures spread across many tests or suites.' },
    diagnosis_conf: { label: 'Diagnosis uncertainty', hint: 'High when the analysis is unsure of the root cause.' },
  },
  /** The other sections, named before the setting in a Compare line. */
  sections: {
    pass_rate_bands: 'Pass-rate band',
    hard_caps: 'Hard cap',
    dimension_weights: 'Weight of',
    kind_rules: 'Failure-kind budget',
    manual_runs: 'Test plan runs block the release',
  },
  kinds: {
    infrastructure: 'infrastructure',
    test_code: 'test code',
  },
  budget: {
    max_failures: 'most failures excused',
    downgrade_to: 'No-Go becomes',
    min_confidence_to_excuse: 'lowest confidence to excuse',
  },
} as const

/** What a failed rule does (`policy_evaluator_service.escalate_recommendation`). */
export const RULE_ACTION_INFO: Readonly<Record<string, LabelInfo>> = {
  BLOCK: { label: 'Block', hint: 'the verdict is No-Go' },
  WARN: { label: 'Warn', hint: 'a Go becomes Conditional' },
  INFO: { label: 'Note only', hint: 'the verdict does not change' },
}

/** The short word: `Block`. */
export function ruleActionLabel(action: string | null | undefined): string {
  const key = String(action ?? '').toUpperCase()
  return own(RULE_ACTION_INFO, key) ? RULE_ACTION_INFO[key].label : plainLabel(action)
}

/** A select option: `Block: the verdict is No-Go`. */
export function ruleActionOption(action: string | null | undefined): string {
  const key = String(action ?? '').toUpperCase()
  return own(RULE_ACTION_INFO, key) ? `${RULE_ACTION_INFO[key].label}: ${RULE_ACTION_INFO[key].hint}` : plainLabel(action)
}

/** A field's label with its unit, for a form: `Pass rate needed for Go (%)`. */
export function fieldLabel(field: { label: string; unit?: string }): string {
  return field.unit ? `${field.label} (${field.unit})` : field.label
}

export const RULE_TYPE_LABEL: Readonly<Record<string, string>> = {
  pr_draft_review: 'PR test review (release only)',
  flaky_recurrence: 'Flaky test limit',
  open_defect_limit: 'Open defect limit',
  dimension_ceiling: 'Risk dimension limit',
  override_rules: 'Override restrictions',
  perf_regression: 'Performance regression',
}

export function ruleTypeLabel(type: string | null | undefined): string {
  const key = String(type ?? '')
  return own(RULE_TYPE_LABEL, key) ? RULE_TYPE_LABEL[key] : plainLabel(type)
}

/** The words for a rule's stored parameter, in a Compare line. */
export const RULE_PARAM_LABEL: Readonly<Record<string, string>> = {
  max_flaky_tests: 'most flaky tests',
  max_open_defects: 'most open defects',
  dimension: 'dimension',
  max_score: 'highest score',
  action: 'when it fails',
  allow_override_to_go_from_no_go: 'a No-Go may be overridden to Go',
  require_reason_min_length: 'shortest override reason',
  max_spikes: 'most slower tests',
  min_sigma: 'lowest σ above baseline',
  suite_ratio: 'suite slower by (×)',
  max_suite_regressions: 'most slower suites',
}

export function ruleParamLabel(param: string): string {
  return own(RULE_PARAM_LABEL, param) ? RULE_PARAM_LABEL[param] : plainLabel(param).toLowerCase()
}

/** A policy dimension's name: `hist_recurrence` → `Historical recurrence`. */
export function dimensionLabel(key: string | null | undefined): string {
  const dims: Record<string, { label: string }> = POLICY_FIELD_LABELS.dimensions
  const k = String(key ?? '')
  return own(dims, k) ? dims[k].label : plainLabel(key)
}

/**
 * A sentence the server wrote (a simulation's summary, a rule's answer) with its stored words made readable:
 * `NO_GO` → `No-Go`, `CONDITIONAL_GO` → `Conditional`, `regression_likely` → `likely regression`,
 * `composite` → `risk score`. Everything else is left as the server wrote it.
 */
export function policyWordsIn(text: string | null | undefined): string {
  const dims: Record<string, { label: string }> = POLICY_FIELD_LABELS.dimensions
  return String(text ?? '')
    .replace(/\b(NO[_-]?GO|CONDITIONAL[_-]GO|CONDITIONAL|GO)\b/g, (stored) => decisionLabel(stored))
    .replace(/\b[a-z]+(?:_[a-z]+)+\b/g, (stored) => (own(dims, stored) ? dims[stored].label.toLowerCase() : stored))
    .replace(/\bcomposite\b/g, 'risk score')
}

// ── Activity ─────────────────────────────────────────────────────────────────────────────────────────────────

export const ACTIVITY_CATEGORY_LABEL: Readonly<Record<string, string>> = {
  runs: 'Runs',
  analysis: 'Analysis',
  release: 'Releases',
  quality: 'Quality',
  configuration: 'Configuration',
  membership: 'Members',
  test_management: 'Test management',
  integration: 'Integrations',
  agent: 'Agents',
  system: 'System',
}

export function activityCategoryLabel(category: string | null | undefined): string {
  const key = String(category ?? '').toLowerCase()
  return own(ACTIVITY_CATEGORY_LABEL, key) ? ACTIVITY_CATEGORY_LABEL[key] : plainLabel(category)
}

/** Who acted: the filter's options and the detail's "Who" line. */
export const ACTOR_TYPE_LABEL: Readonly<Record<string, string>> = {
  user: 'Person',
  api_key: 'API key',
  service_account: 'Service account',
  system: 'System',
  agent: 'Agent',
}

export function actorTypeLabel(type: string | null | undefined): string {
  const key = String(type ?? '').toLowerCase()
  return own(ACTOR_TYPE_LABEL, key) ? ACTOR_TYPE_LABEL[key] : plainLabel(type)
}

/** Where an event's compliance record is kept (`source.table`). */
export const ACTIVITY_SOURCE_LABEL: Readonly<Record<string, string>> = {
  audit_logs: 'Audit log',
  settings_audit_log: 'Settings audit log',
  access_audit_logs: 'Access audit log',
  test_case_audit_logs: 'Test case audit log',
}

export function activitySourceLabel(table: string | null | undefined): string {
  const key = String(table ?? '')
  return own(ACTIVITY_SOURCE_LABEL, key) ? ACTIVITY_SOURCE_LABEL[key] : plainLabel(table)
}

/** An event type as words: `feature_flag.updated` → `Feature flag updated`. */
export function activityEventLabel(eventType: string | null | undefined): string {
  return plainLabel(eventType)
}

/**
 * A changed field or a context value as words when it is a stored identifier (`enabled_global` →
 * `Enabled global`); anything else (a name, a number, a sentence, an id with digits) is shown as it is.
 */
export function storedValueLabel(value: string): string {
  return /^[a-z]+(?:[_.][a-z]+)+$/.test(value) || /^[A-Z]+(?:_[A-Z]+)+$/.test(value) ? plainLabel(value) : value
}
