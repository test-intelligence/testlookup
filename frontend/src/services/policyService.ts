import { api } from './api';

// ── Types ───────────────────────────────────────────────────────────────────

export interface PolicyThresholds {
  go_threshold: number;
  no_go_threshold: number;
  pass_rate_minimum: number;
  pass_rate_hard_floor_factor: number;
}

export interface PolicyDimensionWeights {
  user_impact: number;
  env_sensitivity: number;
  reproducibility: number;
  regression_likely: number;
  hist_recurrence: number;
  blast_radius: number;
  diagnosis_conf: number;
}

export interface PolicyRule {
  id: string;
  name: string;
  type: string;
  enabled: boolean;
  params: Record<string, unknown>;
}

export interface PolicyPassRateBands {
  orange_min: number;  // below this → red
  yellow_min: number;  // [orange_min, yellow_min) → orange
  green_min: number;   // [yellow_min, green_min) → yellow; ≥ green_min → green
}

export interface PolicyHardCaps {
  /** Active P0 defects allowed before the band is downgraded one step. */
  max_p0_defects: number;
  /** Flaky-test count allowed before the band is downgraded one step. */
  max_flaky_count: number;
  /** New failures in the last 24h allowed before downgrade. */
  max_new_failures_24h: number;
}

export interface PolicyKindBudget {
  /** Failures of this kind the gate will excuse from the NO_GO trigger. */
  max_failures: number;
  /** Hard rule: a NO_GO may soften at most to CONDITIONAL_GO — never GO. */
  downgrade_to: 'CONDITIONAL_GO';
  /**
   * AI-4 (optional, 0-100): a failure only counts toward the excusable
   * budget when its per-failure kind confidence meets this floor;
   * below-floor failures count as product (conservative). null/absent =
   * no floor — verdicts identical to the pre-floor behavior.
   */
  min_confidence_to_excuse?: number | null;
}

/**
 * Opt-in failure-kind weighting (US-9.3). Kinds are AI-classified
 * (derived from the failure-category classifier), never ground truth.
 * `product` failures always count; `unknown` counts as product.
 */
export interface PolicyKindRules {
  enabled: boolean;
  infrastructure?: PolicyKindBudget | null;
  test_code?: PolicyKindBudget | null;
}

/** TM-5 X8: whether a release's test plan runs count in its gate. */
export interface PolicyManualRuns {
  blocking: boolean;
}

export interface PolicyDocument {
  schema_version: number;
  thresholds: PolicyThresholds;
  dimension_weights: PolicyDimensionWeights;
  rules: PolicyRule[];
  /** Optional on read — older rows omit it; the backend fills defaults on write. */
  pass_rate_bands?: PolicyPassRateBands;
  hard_caps?: PolicyHardCaps;
  /** Optional on read — older rows omit it; defaults to disabled. */
  kind_rules?: PolicyKindRules;
  /** Optional on read: older rows omit it, and it reads as not blocking. */
  manual_runs?: PolicyManualRuns;
}

export interface PolicySummary {
  id: string;
  project_id: string | null;
  version: number;
  name: string;
  description: string | null;
  rules: PolicyDocument;
  is_active: boolean;
  is_draft: boolean;
  created_by: string;
  activated_by: string | null;
  activated_at: string | null;
  created_at: string;
  updated_at: string | null;
  /** W11 GATE-02: filled by the two history routes only (absent elsewhere). */
  created_by_name?: string | null;
  activated_by_name?: string | null;
}

export interface RuleEvaluation {
  rule_id: string;
  rule_name: string;
  rule_type: string;
  passed: boolean;
  action: string;
  message: string;
  actual_value: number | null;
  threshold_value: number | null;
}

export interface SimulateResponse {
  original_recommendation: string;
  simulated_recommendation: string;
  original_composite: number;
  simulated_composite: number;
  rule_evaluations: RuleEvaluation[];
  diff_summary: string;
}

// ── Default values ──────────────────────────────────────────────────────────

export const DEFAULT_THRESHOLDS: PolicyThresholds = {
  go_threshold: 20,
  no_go_threshold: 55,
  pass_rate_minimum: 90,
  pass_rate_hard_floor_factor: 0.7,
};

export const DEFAULT_WEIGHTS: PolicyDimensionWeights = {
  user_impact: 0.25,
  env_sensitivity: 0.10,
  reproducibility: 0.15,
  regression_likely: 0.20,
  hist_recurrence: 0.10,
  blast_radius: 0.15,
  diagnosis_conf: 0.05,
};

export const DEFAULT_PASS_RATE_BANDS: PolicyPassRateBands = {
  orange_min: 90,
  yellow_min: 95,
  green_min: 99,
};

export const DEFAULT_HARD_CAPS: PolicyHardCaps = {
  max_p0_defects: 0,
  max_flaky_count: 10,
  max_new_failures_24h: 20,
};

/** Disabled by default — kind weighting is strictly opt-in. */
export const DEFAULT_KIND_RULES: PolicyKindRules = {
  enabled: false,
};

/**
 * W11 GATE-04: a policy's pass-rate bands, each missing (or non-numeric) key
 * read from the defaults — the rule the server's classifier applies per key.
 */
export function policyBands(
  source: { rules?: { pass_rate_bands?: Partial<PolicyPassRateBands> | null } | null } | null | undefined,
): PolicyPassRateBands {
  const configured = source?.rules?.pass_rate_bands ?? {};
  const pick = (key: keyof PolicyPassRateBands): number => {
    const value = configured[key];
    return typeof value === 'number' && Number.isFinite(value) ? value : DEFAULT_PASS_RATE_BANDS[key];
  };
  return { orange_min: pick('orange_min'), yellow_min: pick('yellow_min'), green_min: pick('green_min') };
}

// ── API ─────────────────────────────────────────────────────────────────────

export async function listPolicies(params?: {
  project_id?: string;
  is_active?: boolean;
}): Promise<PolicySummary[]> {
  const { data } = await api.get<PolicySummary[]>('/api/v1/release-gate-policies', { params });
  return data;
}

export async function getPolicy(id: string): Promise<PolicySummary> {
  const { data } = await api.get<PolicySummary>(`/api/v1/release-gate-policies/${id}`);
  return data;
}

export async function getEffectivePolicy(projectId: string): Promise<PolicySummary | null> {
  const { data } = await api.get<PolicySummary | null>(`/api/v1/release-gate-policies/effective/${projectId}`);
  return data;
}

/** The page toasts a refused write itself, as for a publish (below). */
const OWN_TOAST = { suppressToast: true };

export async function createPolicy(payload: {
  project_id?: string | null;
  name: string;
  /** null: a version copied from one with no description ("New version from this"). */
  description?: string | null;
  rules?: PolicyDocument;
}): Promise<PolicySummary> {
  const { data } = await api.post<PolicySummary>('/api/v1/release-gate-policies', payload, OWN_TOAST);
  return data;
}

export async function updatePolicy(id: string, payload: {
  name?: string;
  description?: string;
  rules?: PolicyDocument;
}): Promise<PolicySummary> {
  const { data } = await api.patch<PolicySummary>(`/api/v1/release-gate-policies/${id}`, payload, OWN_TOAST);
  return data;
}

/**
 * GATE-03: the page renders a refused publish itself (one toast carrying the
 * server's sentence, then a reload of the list), so the global interceptor's
 * toast is suppressed for this one request; it would be the second toast.
 */
export async function publishPolicy(id: string): Promise<PolicySummary> {
  const { data } = await api.post<PolicySummary>(
    `/api/v1/release-gate-policies/${id}/publish`,
    undefined,
    { suppressToast: true },
  );
  return data;
}

export async function deactivatePolicy(id: string): Promise<PolicySummary> {
  const { data } = await api.post<PolicySummary>(`/api/v1/release-gate-policies/${id}/deactivate`, undefined, OWN_TOAST);
  return data;
}

/**
 * D-141: delete a draft that was never published (204). The server refuses a
 * published version, or a draft a stored decision names, with a 409 sentence;
 * the page toasts that sentence itself, so the interceptor's toast is off.
 */
export async function deletePolicy(id: string): Promise<void> {
  await api.delete(`/api/v1/release-gate-policies/${id}`, { suppressToast: true });
}

export async function simulatePolicy(runId: string, policyDocument: PolicyDocument): Promise<SimulateResponse> {
  const { data } = await api.post<SimulateResponse>('/api/v1/release-gate-policies/simulate', {
    run_id: runId,
    policy_document: policyDocument,
  });
  return data;
}

export async function getPolicyHistory(projectId: string): Promise<PolicySummary[]> {
  const { data } = await api.get<PolicySummary[]>(`/api/v1/release-gate-policies/history/${projectId}`);
  return data;
}

export async function getSystemPolicyHistory(): Promise<PolicySummary[]> {
  const { data } = await api.get<PolicySummary[]>('/api/v1/release-gate-policies/system-history');
  return data;
}
