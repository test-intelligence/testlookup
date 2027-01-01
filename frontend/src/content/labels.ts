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
import { decisionKey, decisionLabel, statusLabel } from '@/components/ui/statusVocabulary'
import { PUBLIC_PIPELINE_STATUS_LABEL, type PublicPipelineStatus } from '@/types/agent'
import { DEFAULT_GATES, EVAL_VERDICT_LABELS } from '@/types/aiEval'
import { ROLE_INFO, roleLabel } from './roles'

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

// ── Issue 998, the three places 1003 left: engines on results, search rows, evaluation ───────────────────────

/** A map's label for `key`, else the key in words (`plainLabel`). Never throws, never the stored spelling. */
function labelFrom(map: Readonly<Record<string, string>>, raw: string | null | undefined, key: string): string {
  return own(map, key) ? map[key] : plainLabel(raw)
}

const lower = (raw: string | null | undefined): string => String(raw ?? '').trim().toLowerCase()

// ── The engine that produced a result (`analysis_mode`, `mode_used`, `execution_path`, a candidate tier) ──────

/** Other spellings the server has used for one engine. */
const ENGINE_ALIAS: Readonly<Record<string, string>> = {
  rule: 'rules', rules_engine: 'rules', heuristic: 'rules',
  ml_classifier: 'ml', classifier: 'ml',
  local_llm: 'llm',
  react: 'react_agent',
  fast_path: 'fast_classifier',
}

/**
 * ONE name per engine, wherever a result says what produced it (a badge, a tooltip, a history line, an
 * evaluation row). The four engines an administrator chooses read exactly as the configuration page names them
 * (`ANALYSIS_ENGINE_INFO`), and a model tier reads as `MODEL_TIER_INFO` names it; the rest are the paths and
 * sources the analysis router records beside them.
 */
export const ENGINE_NAME: Readonly<Record<string, string>> = {
  auto: ANALYSIS_ENGINE_INFO.auto.label,
  llm: ANALYSIS_ENGINE_INFO.llm.label,
  ml: ANALYSIS_ENGINE_INFO.ml.label,
  rules: ANALYSIS_ENGINE_INFO.rules.label,
  slm: MODEL_TIER_INFO.slm.label,
  deterministic: MODEL_TIER_INFO.deterministic.label,
  mixed: 'Mixed engines',
  hybrid: 'Hybrid',
  react_agent: 'Full investigation',
  fast_classifier: 'Fast-path classifier',
  tiered_root_cause: 'Tiered root cause',
  investigator: 'Investigator',
  hint: 'Project hint',
  human_corrected: 'Human review',
  agent_memory: 'Agent memory',
  embedding: 'Similarity match',
  keyword: 'Keyword match',
  manual: 'Set by a person',
  blocked: 'Blocked',
  unknown: 'Unknown engine',
}

/** The stored key of an engine, with its aliases folded (`heuristic` → `rules`); `''` when none was recorded. */
export function engineKey(mode: string | null | undefined): string {
  const key = lower(mode).replace(/[\s-]+/g, '_')
  return own(ENGINE_ALIAS, key) ? ENGINE_ALIAS[key] : key
}

/**
 * `rules` → `Rules-Based`, `slm` → `Small model`, nothing → `Unknown engine`; an engine no map names, in words.
 * A value that is already words (a caller's own phrase, with a space in it) is left as it is.
 */
export function engineName(mode: string | null | undefined): string {
  const raw = String(mode ?? '').trim()
  const key = engineKey(raw)
  if (!key) return ENGINE_NAME.unknown
  if (own(ENGINE_NAME, key)) return ENGINE_NAME[key]
  return /\s/.test(raw) ? raw : plainLabel(raw)
}

/**
 * A sentence the server wrote around two stored engines (`... between these versions (rules -> llm).`,
 * `Baseline analysed by rules; current by llm.`): the same sentence with each engine's one name. A sentence
 * that does not carry the pair as the server writes it is returned as it came.
 */
export function engineWordsIn(
  sentence: string | null | undefined,
  from: string | null | undefined,
  to: string | null | undefined,
): string {
  const written = String(sentence ?? '')
  // `ai_history_core._engine_word`: the stored engine, or `none`.
  const [a, b] = [from, to].map((engine) => String(engine ?? '').trim() || 'none')
  const [nameA, nameB] = [a, b].map((engine) => (engine === 'none' ? 'no engine' : engineName(engine)))
  return written
    .replace(`(${a} -> ${b})`, `(${nameA} → ${nameB})`)
    // Issue 1075: a server that already writes the names keeps this sentence's arrow the same on screen.
    .replace(`(${nameA} -> ${nameB})`, `(${nameA} → ${nameB})`)
    .replace(`analysed by ${a}; current by ${b}.`, `analysed by ${nameA}; current by ${nameB}.`)
}

// ── Failure categories (`FailureCategory`) and a defect's states ─────────────────────────────────────────────

/**
 * The same words as the charts' category map (`charts/failureGroups/failureGroups.model.ts` `categoryLabel`;
 * `stored-values.test.tsx` holds the two together). Not imported from there: the label map stays free of chart code.
 */
export const FAILURE_CATEGORY_LABEL: Readonly<Record<string, string>> = {
  product_bug: 'Product bug',
  automation_defect: 'Automation defect',
  test_data: 'Test data',
  infrastructure: 'Infrastructure',
  flaky: 'Flaky',
  unknown: 'Unknown',
  other: 'Other',
}

export function failureCategoryLabel(category: string | null | undefined): string {
  const key = lower(category)
  return key ? labelFrom(FAILURE_CATEGORY_LABEL, category, key) : FAILURE_CATEGORY_LABEL.unknown
}

// ── Issue 1075: the triage evidence panel, the decision trail and the stored comparison summary ──────────────

/** A failure category in a chip or a sentence; `Uncategorized` when the analysis recorded none. */
export function failureCategoryText(category: string | null | undefined): string {
  return lower(category) ? failureCategoryLabel(category) : 'Uncategorized'
}

/** Who set a test's recorded classification (`TriageEvidence.classification_source`). */
export const CLASSIFICATION_SOURCE_LABEL: Readonly<Record<string, string>> = {
  human: 'set by a person',
  analysis: 'set by analysis',
}

export function classificationSourceLabel(source: string | null | undefined): string {
  const key = lower(source)
  if (!key) return 'source unknown'
  return own(CLASSIFICATION_SOURCE_LABEL, key) ? CLASSIFICATION_SOURCE_LABEL[key] : plainLabel(source).toLowerCase()
}

/** The kind of pipeline run a decision trail belongs to (`PipelineRun.workflow_type`). */
export const WORKFLOW_TYPE_LABEL: Readonly<Record<string, string>> = {
  offline: 'Standard analysis',
  deep: 'Deep investigation',
  investigation: 'Investigation',
}

export function workflowTypeLabel(type: string | null | undefined): string {
  return labelFrom(WORKFLOW_TYPE_LABEL, type, lower(type))
}

const UUID_SHAPE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/**
 * What a decision chose or rejected (`DecisionLogEntry.chosen`, `alternatives`), in words. A step records
 * whatever it decided between: a verdict (`NO_GO` → `No-Go`), a role (`QA_LEAD` → `QA Lead`), an engine
 * (`llm` → `LLM (AI Agent)`), a failure category (`PRODUCT_BUG` → `Product bug`), a counted outcome
 * (`deduped:3` → `Deduped: 3`) or a step's own word (`skip_no_failures` → `Skip no failures`). Text that is
 * already words, a number and an id are left as they are.
 */
export function trailChoiceLabel(chosen: string | null | undefined): string {
  const raw = String(chosen ?? '').trim()
  if (!raw) return '—'
  if (/\s/.test(raw) || /^[\d.]+$/.test(raw) || UUID_SHAPE.test(raw)) return raw
  if (decisionKey(raw)) return decisionLabel(raw)
  if (own(ROLE_INFO, raw.toUpperCase())) return roleLabel(raw.toUpperCase())
  const engine = engineKey(raw)
  if (engine !== 'unknown' && own(ENGINE_NAME, engine)) return ENGINE_NAME[engine]
  if (own(FAILURE_CATEGORY_LABEL, lower(raw))) return FAILURE_CATEGORY_LABEL[lower(raw)]
  const counted = /^([A-Za-z_]+):(.+)$/.exec(raw)
  return counted ? `${plainLabel(counted[1])}: ${counted[2]}` : plainLabel(raw)
}

const VERDICT_TOKEN = /\b(NO[_-]?GO|CONDITIONAL(?:[_-]GO)?|GO)\b/g
const STORED_ENGINE = '([a-z][a-z_]*)'
const BASELINE_ENGINES = new RegExp(`^Baseline analysed by ${STORED_ENGINE}; current by ${STORED_ENGINE}\\.`)
const VERSION_ENGINES = new RegExp(`^(The analysis engine changed between these versions) \\(${STORED_ENGINE} -> ${STORED_ENGINE}\\)\\.$`)
const CATEGORY_PAIR = /: ([A-Z][A-Z_]*|none) -> ([A-Z][A-Z_]*|none) \(confidence ([^()]*)\)$/

const storedEngineName = (engine: string): string => (engine === 'none' ? 'no engine' : engineName(engine))
const storedCategoryName = (category: string): string => (category === 'none' ? 'none' : failureCategoryLabel(category))

/**
 * A sentence of a comparison summary that was STORED with the values as the database holds them (a report
 * written before issue 1075, or by a model that copied them): `The AI verdict went from GO to NO_GO` reads
 * `… from Go to No-Go`. Only the upper-case verdict values are reworded; every other word is the writer's.
 */
export function verdictWordsIn(sentence: string | null | undefined): string {
  return String(sentence ?? '').replace(VERDICT_TOKEN, (stored) => decisionLabel(stored))
}

/**
 * One line of a comparison's "analysis changes" as the server stored it, with the stored values in words:
 * `Baseline analysed by rules; current by llm.` names the two engines, `Verdict GO -> NO_GO` the two verdicts
 * and `checkout total: INFRASTRUCTURE -> PRODUCT_BUG (confidence 60 -> 85)` the two categories. A line the
 * server already wrote in words, and a line that is a root cause or a test name, is returned as it came.
 */
export function storedChangeLine(line: string | null | undefined): string {
  const written = String(line ?? '')
  if (/^Verdict\b/.test(written)) return verdictWordsIn(written)
  if (BASELINE_ENGINES.test(written)) {
    return written.replace(BASELINE_ENGINES, (_all, from: string, to: string) =>
      `Baseline analysed by ${storedEngineName(from)}; current by ${storedEngineName(to)}.`)
  }
  if (VERSION_ENGINES.test(written)) {
    return written.replace(VERSION_ENGINES, (_all, lead: string, from: string, to: string) =>
      `${lead} (${storedEngineName(from)} -> ${storedEngineName(to)}).`)
  }
  return written.replace(CATEGORY_PAIR, (_all, from: string, to: string, confidence: string) =>
    `: ${storedCategoryName(from)} -> ${storedCategoryName(to)} (confidence ${confidence})`)
}

// ── Search: what a result is, how it was found, and its second line ──────────────────────────────────────────

/** A result's kind (`SearchEntityType`): one of it, and many of it. */
export const SEARCH_KIND_INFO: Readonly<Record<string, { label: string; plural: string }>> = {
  test_case: { label: 'Test', plural: 'Tests' },
  test_run: { label: 'Run', plural: 'Runs' },
  suite: { label: 'Suite', plural: 'Suites' },
  defect: { label: 'Defect', plural: 'Defects' },
  flaky_test: { label: 'Flaky test', plural: 'Flaky tests' },
  release: { label: 'Release', plural: 'Releases' },
}

export function searchKindLabel(kind: string | null | undefined, many = false): string {
  const key = lower(kind)
  if (!own(SEARCH_KIND_INFO, key)) return plainLabel(kind)
  return many ? SEARCH_KIND_INFO[key].plural : SEARCH_KIND_INFO[key].label
}

/** How a search was answered (`SearchType`). */
export const SEARCH_MODE_LABEL: Readonly<Record<string, string>> = {
  keyword: 'Keyword',
  hybrid: 'Hybrid',
  semantic: 'Semantic',
}

export function searchModeLabel(mode: string | null | undefined): string {
  return labelFrom(SEARCH_MODE_LABEL, mode, lower(mode))
}

/** What was searched (`SEARCH_SCOPES`). */
export const SEARCH_SCOPE_LABEL: Readonly<Record<string, string>> = {
  all: 'All',
  tests: 'Tests',
  runs: 'Runs',
  suites: 'Suites',
  defects: 'Defects',
  flaky: 'Flaky',
  releases: 'Releases',
}

export function searchScopeLabel(scope: string | null | undefined): string {
  return labelFrom(SEARCH_SCOPE_LABEL, scope, lower(scope))
}

/** One search row as the label map reads it (a `GlobalSearchResult`). */
export interface SearchRowLike {
  entity_type: string
  subtitle?: string | null
  metadata?: Record<string, unknown> | null
}

const SUBTITLE_SEPARATOR = ' · '
/** A status or a category as it is stored: `FAILED`, `IN_PROGRESS`, `PRODUCT_BUG`. */
const UPPER_STORED = /^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/
/** The same, or a lower-case one (`active`, `in_progress`): read so only where a status is expected. */
const STORED_WORD = /^(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*|[a-z][a-z0-9]*(?:_[a-z0-9]+)*)$/

const text = (value: unknown): string => (typeof value === 'string' ? value.trim() : '')

/** A phrase the server wrote in lower case (`no pass rate yet`) opens with a capital, as every other part does. */
const phrase = (part: string): string => (/^no\s/.test(part) ? part.charAt(0).toUpperCase() + part.slice(1) : part)

/**
 * A named thing: `Suite Checkout`, `Branch main`; the server's own words when it has none (`No suite`), and
 * the name alone when it already says what it is (`E2E Suite`, never `Suite E2E Suite`).
 */
function named(noun: string, value: string, none: RegExp): string {
  if (none.test(value)) return phrase(value)
  return new RegExp(`\\b${noun}\\b`, 'i').test(value) ? value : `${noun} ${value}`
}

/**
 * The second line of a search result, in words. The server writes it from stored values
 * (`Checkout · FAILED · 3 runs`, `main · IN_PROGRESS · no pass rate yet`, `PRODUCT_BUG · OPEN`,
 * `2.4.0 · active`); this reads each part by its place for the row's kind: a name a person recognises is
 * kept and given its noun (`Suite Checkout`, `Branch main`, `Version 2.4.0`), a status or a category gets
 * its label, and a sentence (`45% failure rate over 20 runs`) is left as it is. Never throws: a kind or a
 * shape it does not know comes back as the server wrote it.
 */
export function searchSubtitle(row: SearchRowLike): string {
  const subtitle = text(row.subtitle)
  if (!subtitle) return ''
  const meta = row.metadata ?? {}
  const parts = subtitle.split(SUBTITLE_SEPARATOR)
  const isStatus = (part: string, shape: RegExp) => part === text(meta.status) || shape.test(part)
  const status = (part: string) => (isStatus(part, STORED_WORD) ? statusLabel(part) : phrase(part))
  /** `[name, status, …]`: the name keeps its spelling and takes a noun. */
  const nameFirst = (noun: string, none: RegExp) =>
    parts.length > 1
      ? [named(noun, parts[0], none), ...parts.slice(1).map(status)]
      : parts.map((part) => (isStatus(part, UPPER_STORED) ? statusLabel(part) : part))
  let words: string[]
  switch (row.entity_type) {
    case 'test_case':
      words = nameFirst('Suite', /^no suite$/i)
      break
    case 'test_run':
      words = nameFirst('Branch', /^no branch$/i)
      break
    case 'release':
      words = nameFirst('Version', /^no version$/i)
      break
    case 'defect':
      words = parts.map((part, index) => {
        const stored = STORED_WORD.test(part) || part === text(meta.failure_category) || part === text(meta.resolution_status)
        if (!stored) return part
        return index === 0 ? failureCategoryLabel(part) : statusLabel(part)
      })
      break
    default:
      // A suite, a flaky test (sentences the server wrote) and a kind this map does not know yet: only a part
      // with the shape of a stored value is read in words.
      words = parts.map(storedPartInWords)
  }
  return words.join(SUBTITLE_SEPARATOR)
}

/** `CRITICAL` → `Critical`, `in_review` → `In review`; a name, a sentence or a code (`P0`) is left as it is. */
function storedPartInWords(part: string): string {
  const stored = (UPPER_STORED.test(part) && !/^[A-Z]\d+$/.test(part)) || /^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$/.test(part)
  return stored ? plainLabel(part) : part
}

/** A line of parts the server joined with ` · ` (a suggestion's `Open · CRITICAL`): stored words in sentence case. */
export function storedWordsIn(line: string | null | undefined): string {
  return text(line).split(SUBTITLE_SEPARATOR).map(storedPartInWords).join(SUBTITLE_SEPARATOR)
}

// ── Evaluation: tasks, agents, verdicts, metrics, gate rules ─────────────────────────────────────────────────

/** `AnalysisAgent` → `Analysis agent`, `agent.summary.v1` → `Summary`: an agent's class or id, in words. */
export function agentNameLabel(agent: string | null | undefined): string {
  const raw = String(agent ?? '').trim().replace(/^agent\./, '').replace(/\.v\d+$/, '')
  return plainLabel(raw.replace(/([a-z0-9])([A-Z])/g, '$1 $2'))
}

/**
 * What an evaluation run says answered it (`model_name`): an agent's class (`AnalysisAgent` → `Analysis agent`)
 * or an engine (`rules` → `Rules-Based`) reads in words; a model's own name (`llama3.1`) is kept as it is.
 */
export function evalModelLabel(name: string | null | undefined): string {
  const raw = String(name ?? '').trim()
  if (!raw) return '—'
  if (own(ENGINE_NAME, engineKey(raw))) return engineName(raw)
  return /^[A-Z][A-Za-z0-9]*Agent$/.test(raw) ? agentNameLabel(raw) : raw
}

/** What a correct answer is, per task an evaluation scores (`TASK_TYPES`): the task name's hover text. */
const EVAL_TASK_HINT: Readonly<Record<string, string>> = {
  classification: 'The failure category matches the expected one.',
  root_cause: 'The root-cause category matches the expected one.',
  duplicate_detection: 'Two defects are told apart, or matched, as expected.',
  release_decision: 'The Go, Conditional or No-Go answer matches the expected one.',
}

/** What an evaluation scores: the gate's own name (`DEFAULT_GATES`, one name per task) and what counts as correct. */
export const EVAL_TASK_INFO: Readonly<Record<string, LabelInfo>> = Object.fromEntries(
  DEFAULT_GATES.map((gate) => [gate.task_type, { label: gate.label, hint: EVAL_TASK_HINT[gate.task_type] ?? '' }]),
)

export function evalTaskLabel(task: string | null | undefined): string {
  const key = lower(task)
  return own(EVAL_TASK_INFO, key) ? EVAL_TASK_INFO[key].label : plainLabel(task)
}

export function evalTaskHint(task: string | null | undefined): string | undefined {
  const key = lower(task)
  return (own(EVAL_TASK_INFO, key) && EVAL_TASK_INFO[key].hint) || undefined
}

/** A gate's, a rule's or a report cycle's answer (`EvalVerdict`, and a report cycle's `warn`). */
export const EVAL_VERDICT_LABEL: Readonly<Record<string, string>> = {
  ...EVAL_VERDICT_LABELS,
  warn: 'Warning',
}

export function evalVerdictLabel(verdict: string | null | undefined): string {
  return labelFrom(EVAL_VERDICT_LABEL, verdict, lower(verdict))
}

/** A run's, an item's, a label's or a model version's state on the evaluation page. */
export const EVAL_STATE_LABEL: Readonly<Record<string, string>> = {
  queued: 'Queued',
  running: 'Running',
  completed: 'Completed',
  partial: 'Partial',
  failed: 'Failed',
  correct: 'Correct',
  incorrect: 'Incorrect',
  unscored: 'Unscored',
  error: 'Error',
  pending: 'Waiting for a label',
  human_labelled: 'Labelled by a person',
  golden_match: 'Matched a reference answer',
  active: 'Active',
  training: 'Training',
  evaluating: 'Evaluating',
  retired: 'Retired',
}

export function evalStateLabel(state: string | null | undefined): string {
  return labelFrom(EVAL_STATE_LABEL, state, lower(state))
}

/** What a model version is for (`model_versions.track`). */
export const MODEL_TRACK_LABEL: Readonly<Record<string, string>> = {
  classifier: 'Classifier',
  reasoning: 'Reasoning',
  embedding: 'Embedding',
}

export function modelTrackLabel(track: string | null | undefined): string {
  return labelFrom(MODEL_TRACK_LABEL, track, lower(track))
}

/** Where a manifest or a measurement came from. */
export const EVAL_SOURCE_LABEL: Readonly<Record<string, string>> = {
  scheduled: 'Nightly',
  observation_batch: 'Batch',
  gate_run: 'Gate run',
  database_gate: 'Recorded gate run',
  bundled_attestation: 'Included in the release',
  agent_run: 'Agent run',
  corpus: 'Sample set',
  human_labelled: 'Labelled by a person',
  golden_match: 'Reference answer',
  human: 'Person',
  feedback: 'Feedback',
}

export function evalSourceLabel(source: string | null | undefined): string {
  return labelFrom(EVAL_SOURCE_LABEL, source, lower(source))
}

/**
 * Every metric the evaluation page prints, by the key the server sends: a name (the page's own words, kept),
 * and one short line on what it measures and which way is better (a tile's or a header's hover text).
 */
export const EVAL_METRIC_INFO: Readonly<Record<string, LabelInfo>> = {
  accuracy: { label: 'Accuracy', hint: 'Share of scored items the answer got right. Higher is better.' },
  precision: { label: 'Precision', hint: 'Of the items given a category, the share that were right. Higher is better.' },
  recall: { label: 'Recall', hint: 'Of the items that belong to a category, the share that were found. Higher is better.' },
  f1_score: { label: 'F1 score', hint: 'One figure that balances precision and recall. Higher is better.' },
  agreement_rate: { label: 'Agreement rate', hint: 'How often reviewers agreed with the answer; a partly correct answer counts half.' },
  incumbent_accuracy: { label: 'Incumbent accuracy', hint: 'Share of samples the tier in use today got right.' },
  candidate_accuracy: { label: 'Candidate accuracy', hint: 'Share of samples the proposed tier got right.' },
  paired_accuracy_delta: { label: 'Paired accuracy Δ', hint: 'Candidate accuracy minus incumbent accuracy on the same samples.' },
  candidate_validity: { label: 'Candidate validity', hint: 'Share of the candidate\'s answers that were well formed.' },
  cost_delta_usd: { label: 'Cost Δ per sample', hint: 'Candidate cost minus incumbent cost, in US dollars. Lower is better.' },
  latency_delta_ms: { label: 'Latency Δ', hint: 'Candidate answer time minus incumbent answer time, in milliseconds. Lower is better.' },
  deterministic_semantic_recall: { label: 'Deterministic recall', hint: 'Share of known problems the rule checks caught. Higher is better.' },
  second_model_semantic_recall: { label: 'Second-model recall', hint: 'Share of known problems the second-model check caught. Higher is better.' },
  clean_false_flag_rate: { label: 'False-flag rate', hint: 'Share of clean outputs the reviewer flagged by mistake. Lower is better.' },
  human_false_omission_rate: { label: 'False-omission rate', hint: 'Share of outputs people rejected that the reviewer let through. Lower is better.' },
  coherence: { label: 'Coherence', hint: 'How well the report holds together, out of 1. Higher is better.' },
  completeness: { label: 'Completeness', hint: 'How much of the expected content the report covers, out of 1. Higher is better.' },
  actionability: { label: 'Actionability', hint: 'How usable the proposed next steps are, out of 1. Higher is better.' },
  brier: { label: 'Brier score', hint: 'How far the stated confidence was from the outcome, out of 1. Lower is better.' },
  ece: { label: 'Calibration error', hint: 'How far confidence and accuracy are apart on average, out of 1. Lower is better.' },
}

export function evalMetricLabel(metric: string | null | undefined): string {
  const key = lower(metric)
  return own(EVAL_METRIC_INFO, key) ? EVAL_METRIC_INFO[key].label : plainLabel(metric)
}

/** The metric's one-line meaning; `undefined` for a metric no map names (no hover text is better than a guess). */
export function evalMetricHint(metric: string | null | undefined): string | undefined {
  const key = lower(metric)
  return own(EVAL_METRIC_INFO, key) ? EVAL_METRIC_INFO[key].hint : undefined
}

/** A gate's rules (`eval_gate_service._evaluate_rules`), by the key the server sends. */
export const EVAL_RULE_LABEL: Readonly<Record<string, string>> = {
  dataset_exists: 'Dataset found',
  baseline_metric_kind: 'Baseline of the same kind',
  baseline_dataset: 'Baseline on the same dataset',
  min_accuracy: 'Lowest accuracy',
  min_f1: 'Lowest F1 score',
  no_regression: 'No drop from the baseline',
  default_min_accuracy: 'Lowest accuracy (no baseline)',
  sufficient_data: 'Enough items',
  agent_report_quality: 'Report quality',
}

export function evalRuleLabel(rule: string | null | undefined): string {
  const key = lower(rule)
  if (own(EVAL_RULE_LABEL, key)) return EVAL_RULE_LABEL[key]
  // `agent_coherence`: a report metric's own rule.
  const metric = key.replace(/^agent_/, '')
  return key.startsWith('agent_') && own(EVAL_METRIC_INFO, metric) ? EVAL_METRIC_INFO[metric].label : plainLabel(rule)
}

/** A 0..1 figure as a percentage, as confidence is printed (issue 992): `0.8182` → `81.8%`, `0.70` → `70%`. */
function shareAsPercent(figure: string): string {
  const percent = Number(figure) * 100
  return `${Number.isInteger(Number(percent.toFixed(1))) ? percent.toFixed(0) : percent.toFixed(1)}%`
}

/**
 * A rule's sentence as the server wrote it, with its figures given a unit: a share written out of 1
 * (`Accuracy 0.8182 >= 0.80 threshold`) reads as a percentage (`Accuracy 81.8%, at or above the 80% threshold`),
 * and a report metric's `coherence=0.8 (pass)` reads `0.8 out of 1`. Any other sentence is left as it is.
 */
export function evalRuleDetail(detail: string | null | undefined): string {
  const written = String(detail ?? '').trim()
  // The server writes one sentence in lower case (`agent report passed on 5 sample(s)`).
  const sentence = written.charAt(0).toUpperCase() + written.slice(1)
  const scored = /^([a-z_]+)=(\S+) \((pass|fail)\)$/.exec(written)
  if (scored) return /^\d*\.?\d+$/.test(scored[2]) ? `${scored[2]} out of 1` : 'Not measured'
  return sentence
    .replace(/\s+>=\s+(\d\.\d{2,4}) threshold/, (_match, figure: string) => `, at or above the ${shareAsPercent(figure)} threshold`)
    .replace(/\bbelow (\d\.\d{2,4}) threshold/, (_match, figure: string) => `below the ${shareAsPercent(figure)} threshold`)
    .replace(/\b(?:0\.\d{2,4}|1\.0{2,4})\b/g, shareAsPercent)
}

/** A readiness reason the server sends as a code (`decision_report_eval_cycle_service`). */
export const EVAL_REASON_LABEL: Readonly<Record<string, string>> = {
  no_evaluation_cycle: 'no evaluation cycle is recorded',
  latest_cycle_not_pass: 'the latest cycle did not pass',
  consecutive_passes_below_threshold: 'too few passes in a row',
  qualified_user_utility_unavailable: 'usefulness to qualified users is not measured yet',
  qualified_user_utility_below_threshold: 'usefulness to qualified users is under the target',
}

export function evalReasonLabel(reason: string | null | undefined): string {
  const key = lower(reason)
  return own(EVAL_REASON_LABEL, key) ? EVAL_REASON_LABEL[key] : plainLabel(reason).toLowerCase()
}
