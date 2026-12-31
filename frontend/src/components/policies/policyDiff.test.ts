import { describe, expect, it } from 'vitest'

import {
  DEFAULT_HARD_CAPS, DEFAULT_KIND_RULES, DEFAULT_PASS_RATE_BANDS, DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS,
  type PolicyDocument, type PolicyRule,
} from '@/services/policyService'
import { POLICY_FIELD_LABELS, diffPolicyDocuments } from './policyDiff'

function doc(over: Partial<PolicyDocument> = {}): PolicyDocument {
  return {
    schema_version: 1,
    thresholds: { ...DEFAULT_THRESHOLDS },
    dimension_weights: { ...DEFAULT_WEIGHTS },
    rules: [],
    pass_rate_bands: { ...DEFAULT_PASS_RATE_BANDS },
    hard_caps: { ...DEFAULT_HARD_CAPS },
    kind_rules: { ...DEFAULT_KIND_RULES },
    ...over,
  }
}

const P0_RULE: PolicyRule = { id: 'r-p0', name: 'Block on P0', type: 'open_defect_limit', enabled: true, params: { max: 0, action: 'BLOCK' } }
const texts = (a: PolicyDocument, b: PolicyDocument) => diffPolicyDocuments(a, b).map((change) => change.text)

describe('diffPolicyDocuments', () => {
  it('identical documents differ in nothing', () => {
    expect(diffPolicyDocuments(doc(), doc())).toEqual([])
  })

  // Issue 998 (changed on purpose): every line names its setting by the form's label and never by the stored
  // key; a percentage carries its unit ("Go starts at: 95% → 97%").
  it('names a threshold by the editor\'s label', () => {
    const next = doc({ thresholds: { ...DEFAULT_THRESHOLDS, go_threshold: 25, pass_rate_minimum: 92, pass_rate_hard_floor_factor: 0.8 } })
    expect(texts(doc(), next)).toEqual([
      'Go below risk score: 20 → 25',
      `Pass rate needed for Go: ${DEFAULT_THRESHOLDS.pass_rate_minimum}% → 92%`,
      'No-Go pass-rate factor: 0.7 → 0.8',
    ])
    expect(POLICY_FIELD_LABELS.thresholds.no_go_threshold.label).toBe('No-Go from risk score')
  })

  it('no line of a full diff prints a stored key', () => {
    const before = doc({
      rules: [{ id: 'r1', name: 'Ceiling', type: 'dimension_ceiling', enabled: true, params: { dimension: 'regression_likely', max_score: 70, action: 'BLOCK' } }],
      kind_rules: { enabled: true, test_code: { max_failures: 5, downgrade_to: 'CONDITIONAL_GO' } },
    })
    const after = doc({
      thresholds: { go_threshold: 1, no_go_threshold: 2, pass_rate_minimum: 3, pass_rate_hard_floor_factor: 0.1 },
      pass_rate_bands: { orange_min: 1, yellow_min: 2, green_min: 3 },
      hard_caps: { max_p0_defects: 9, max_flaky_count: 9, max_new_failures_24h: 9 },
      dimension_weights: { user_impact: 0.01, env_sensitivity: 0.02, reproducibility: 0.03, regression_likely: 0.04, hist_recurrence: 0.05, blast_radius: 0.06, diagnosis_conf: 0.79 },
      rules: [{ id: 'r1', name: 'Ceiling', type: 'dimension_ceiling', enabled: true, params: { dimension: 'hist_recurrence', max_score: 60, action: 'WARN' } }],
      kind_rules: { enabled: true, test_code: { max_failures: 2, downgrade_to: 'CONDITIONAL_GO', min_confidence_to_excuse: 80 }, infrastructure: { max_failures: 1, downgrade_to: 'CONDITIONAL_GO' } },
      manual_runs: { blocking: true },
    })
    const lines = texts(before, after)
    expect(lines.length).toBeGreaterThanOrEqual(22)
    for (const line of lines) expect(line, line).not.toMatch(/[a-z0-9]_[a-z0-9]|[A-Z]_[A-Z]|\b(BLOCK|WARN|INFO)\b/)
    expect(lines).toContain('Rule "Ceiling" changed (dimension Likely regression → Historical recurrence, highest score 70 → 60, when it fails Block → Warn)')
    expect(lines).toContain('Failure-kind budget, test code, most failures excused: 5 → 2')
    expect(lines).toContain('Failure-kind budget, infrastructure added')
    expect(lines).toContain('Weight of diagnosis uncertainty: 0.05 → 0.79')
  })

  it('each other section names its setting by the form\'s label', () => {
    const next = doc({
      pass_rate_bands: { ...DEFAULT_PASS_RATE_BANDS, yellow_min: 97 },
      hard_caps: { ...DEFAULT_HARD_CAPS, max_flaky_count: 5 },
      dimension_weights: { ...DEFAULT_WEIGHTS, user_impact: 0.3, blast_radius: 0.1 },
    })
    expect(texts(doc(), next)).toEqual([
      'Go starts at: 95% → 97%',
      'Flaky tests allowed: 10 → 5',
      'Weight of user impact: 0.25 → 0.30',
      'Weight of blast radius: 0.15 → 0.10',
    ])
  })

  it('a section missing from the older document reads its values as none', () => {
    const older = doc()
    delete older.hard_caps
    expect(texts(older, doc())).toEqual([
      'P0 defects allowed: none → 0',
      'Flaky tests allowed: none → 10',
      'New failures allowed in 24 hours: none → 20',
    ])
  })

  it('failure-kind weighting: on / off, a budget added, removed and changed', () => {
    const on = doc({ kind_rules: { enabled: true, infrastructure: { max_failures: 5, downgrade_to: 'CONDITIONAL_GO' } } })
    expect(texts(doc(), on)).toEqual(['Failure-kind weighting: off → on', 'Failure-kind budget, infrastructure added'])
    expect(texts(on, doc())).toEqual(['Failure-kind weighting: on → off', 'Failure-kind budget, infrastructure removed'])
    const tighter = doc({ kind_rules: { enabled: true, infrastructure: { max_failures: 3, downgrade_to: 'CONDITIONAL_GO' } } })
    expect(texts(on, tighter)).toEqual(['Failure-kind budget, infrastructure, most failures excused: 5 → 3'])
  })

  it('test plan runs in the release gate: a document without the setting reads as off', () => {
    expect(texts(doc(), doc({ manual_runs: { blocking: true } }))).toEqual(['Test plan runs block the release: off → on'])
    expect(texts(doc({ manual_runs: { blocking: true } }), doc({ manual_runs: { blocking: false } }))).toEqual(['Test plan runs block the release: on → off'])
    expect(texts(doc(), doc({ manual_runs: { blocking: false } }))).toEqual([])
  })

  it('a rule is matched by id: added, removed, toggled, re-parametrised, renamed', () => {
    const withRule = doc({ rules: [P0_RULE] })
    expect(texts(doc(), withRule)).toEqual(['Rule "Block on P0" added'])
    expect(texts(withRule, doc())).toEqual(['Rule "Block on P0" removed'])
    expect(texts(withRule, doc({ rules: [{ ...P0_RULE, enabled: false }] }))).toEqual(['Rule "Block on P0" enabled → disabled'])
    expect(texts(withRule, doc({ rules: [{ ...P0_RULE, params: { max: 1, action: 'BLOCK' } }] }))).toEqual([
      'Rule "Block on P0" changed (max 0 → 1)',
    ])
    expect(texts(withRule, doc({ rules: [{ ...P0_RULE, name: 'Block on P0/P1' }] }))).toEqual([
      'Rule "Block on P0" renamed to "Block on P0/P1"',
    ])
    // Reordering the same rules is not a change.
    const other: PolicyRule = { ...P0_RULE, id: 'r-flaky', name: 'Flaky' }
    expect(diffPolicyDocuments(doc({ rules: [P0_RULE, other] }), doc({ rules: [other, P0_RULE] }))).toEqual([])
  })

  it('two real versions: the GO threshold moved from 20 to 25', () => {
    const v4 = doc({ pass_rate_bands: { orange_min: 92, yellow_min: 97, green_min: 99 } })
    const v5 = { ...v4, thresholds: { ...v4.thresholds, go_threshold: 25 } }
    const [change] = diffPolicyDocuments(v4, v5)
    expect(change).toEqual({
      section: 'thresholds', key: 'go_threshold', label: 'Go below risk score', before: '20', after: '25',
      text: 'Go below risk score: 20 → 25',
    })
  })
})
