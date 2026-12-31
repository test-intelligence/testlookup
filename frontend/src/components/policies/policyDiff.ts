/**
 * W11 GATE-02: what changed between two versions of a release-gate policy,
 * one line per changed setting — computed on the client over the two
 * documents the history already returned (no diff route).
 *
 * The settings' labels live in ONE table, `POLICY_FIELD_LABELS`, which the
 * editor (`pages/PolicyEditorPage.tsx`) also reads for its own field labels, so
 * the Compare list and the form cannot name one field two ways.
 */
import {
  POLICY_FIELD_LABELS, decisionKey, decisionLabel, dimensionLabel, plainLabel, ruleActionLabel, ruleParamLabel,
} from '@/content/labels'
import type { PolicyDocument, PolicyKindBudget, PolicyRule } from '@/services/policyService'

/** The editor's field labels and hints: declared in the one label map (`content/labels.ts`, issue 998). */
export { POLICY_FIELD_LABELS }

export type PolicySection =
  | 'thresholds'
  | 'pass_rate_bands'
  | 'hard_caps'
  | 'dimension_weights'
  | 'kind_rules'
  | 'manual_runs'
  | 'rules'

export interface PolicyChange {
  section: PolicySection
  /** The setting (or the rule id). */
  key: string
  /** What the line names: `Go below risk score`, `Go starts at`, `Rule "Block on P0"`. Never a stored key. */
  label: string
  /** The two values as shown (`20`, `0.30`, `97%`), or null for an added / removed rule or budget. */
  before: string | null
  after: string | null
  /** The whole line: `Go below risk score: 20 → 25`, `Go starts at: 95% → 97%`, `Rule "Block on P0" added`. */
  text: string
}

/** A stored word as a reader's: a verdict (`CONDITIONAL_GO` → `Conditional`), else the plain words. */
function word(value: string): string {
  if (decisionKey(value)) return decisionLabel(value)
  return /^[A-Za-z]+(?:_[A-Za-z]+)+$/.test(value) || /^[A-Z]{2,}$/.test(value) ? plainLabel(value) : value
}

function show(value: unknown, fixed?: number, unit = ''): string {
  if (value === null || value === undefined) return 'none'
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return String(value)
    if (fixed !== undefined) return `${value.toFixed(fixed)}${unit}`
    return `${Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)))}${unit}`
  }
  if (typeof value === 'boolean') return value ? 'on' : 'off'
  if (typeof value === 'string') return word(value)
  return JSON.stringify(value)
}

function valueChange(
  section: PolicySection,
  key: string,
  label: string,
  a: unknown,
  b: unknown,
  fixed?: number,
  unit?: string,
): PolicyChange | null {
  const before = show(a, fixed, unit)
  const after = show(b, fixed, unit)
  if (before === after) return null
  return { section, key, label, before, after, text: `${label}: ${before} → ${after}` }
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

/** Keys of both objects: `a`'s order first, then `b`'s new ones. */
function keysOf(a: Record<string, unknown>, b: Record<string, unknown>): string[] {
  return [...Object.keys(a), ...Object.keys(b).filter((key) => !(key in a))]
}

function thresholdChanges(a: PolicyDocument, b: PolicyDocument): PolicyChange[] {
  const before = record(a.thresholds)
  const after = record(b.thresholds)
  const labels: Record<string, { label: string; unit?: string }> = POLICY_FIELD_LABELS.thresholds
  return keysOf(before, after)
    .map((key) => valueChange(
      'thresholds', key, labels[key]?.label ?? `Threshold, ${plainLabel(key).toLowerCase()}`, before[key], after[key],
      undefined, labels[key]?.unit,
    ))
    .filter((change): change is PolicyChange => change !== null)
}

/** A band's, a cap's or a weight's name: the form's own label; a key the form does not know reads in words. */
function settingName(
  section: 'pass_rate_bands' | 'hard_caps' | 'dimension_weights',
  key: string,
): { label: string; unit?: string } {
  if (section === 'dimension_weights') return { label: `${POLICY_FIELD_LABELS.sections.dimension_weights} ${dimensionLabel(key).toLowerCase()}` }
  const table: Record<string, { label: string; unit?: string }> =
    section === 'pass_rate_bands' ? POLICY_FIELD_LABELS.bands : POLICY_FIELD_LABELS.caps
  return table[key] ?? { label: `${POLICY_FIELD_LABELS.sections[section]}, ${plainLabel(key).toLowerCase()}` }
}

function keyedChanges(
  section: 'pass_rate_bands' | 'hard_caps' | 'dimension_weights',
  a: unknown,
  b: unknown,
  fixed?: number,
): PolicyChange[] {
  const before = record(a)
  const after = record(b)
  return keysOf(before, after)
    .map((key) => {
      const named = settingName(section, key)
      return valueChange(section, key, named.label, before[key], after[key], fixed, named.unit)
    })
    .filter((change): change is PolicyChange => change !== null)
}

const KIND_KEYS = ['infrastructure', 'test_code'] as const

function budgetWord(key: string): string {
  const words: Record<string, string> = POLICY_FIELD_LABELS.budget
  return words[key] ?? plainLabel(key).toLowerCase()
}

/** A rule parameter's value: its action and its dimension in words, else the value as shown. */
function paramValue(key: string, value: unknown): string {
  if (key === 'action' && typeof value === 'string') return ruleActionLabel(value)
  if (key === 'dimension' && typeof value === 'string') return dimensionLabel(value)
  return show(value)
}

function kindChanges(a: PolicyDocument, b: PolicyDocument): PolicyChange[] {
  const before = record(a.kind_rules)
  const after = record(b.kind_rules)
  const changes: PolicyChange[] = []
  const enabled = valueChange('kind_rules', 'enabled', 'Failure-kind weighting', Boolean(before.enabled), Boolean(after.enabled))
  if (enabled) changes.push(enabled)
  const prefix = POLICY_FIELD_LABELS.sections.kind_rules
  for (const kind of KIND_KEYS) {
    const was = (before[kind] ?? null) as PolicyKindBudget | null
    const now = (after[kind] ?? null) as PolicyKindBudget | null
    const label = `${prefix}, ${POLICY_FIELD_LABELS.kinds[kind]}`
    if (!was && !now) continue
    if (!was || !now) {
      const word = now ? 'added' : 'removed'
      changes.push({ section: 'kind_rules', key: kind, label, before: null, after: null, text: `${label} ${word}` })
      continue
    }
    const budget = keysOf(record(was), record(now))
      .map((key) => valueChange('kind_rules', `${kind}.${key}`, `${label}, ${budgetWord(key)}`, record(was)[key], record(now)[key]))
      .filter((change): change is PolicyChange => change !== null)
    changes.push(...budget)
  }
  return changes
}

function manualRunChanges(a: PolicyDocument, b: PolicyDocument): PolicyChange[] {
  const change = valueChange(
    'manual_runs', 'blocking', POLICY_FIELD_LABELS.sections.manual_runs,
    a.manual_runs?.blocking === true, b.manual_runs?.blocking === true,
  )
  return change ? [change] : []
}

function ruleChanges(a: PolicyDocument, b: PolicyDocument): PolicyChange[] {
  const before: PolicyRule[] = Array.isArray(a.rules) ? a.rules : []
  const after: PolicyRule[] = Array.isArray(b.rules) ? b.rules : []
  const afterById = new Map(after.map((rule) => [rule.id, rule]))
  const beforeIds = new Set(before.map((rule) => rule.id))
  const changes: PolicyChange[] = []
  const line = (rule: PolicyRule, text: string, valueBefore: string | null = null, valueAfter: string | null = null) => {
    const label = `Rule "${rule.name}"`
    changes.push({ section: 'rules', key: rule.id, label, before: valueBefore, after: valueAfter, text: `${label} ${text}` })
  }
  for (const rule of before) {
    const next = afterById.get(rule.id)
    if (!next) {
      line(rule, 'removed')
      continue
    }
    if (next.name !== rule.name) line(rule, `renamed to "${next.name}"`, rule.name, next.name)
    if (Boolean(next.enabled) !== Boolean(rule.enabled)) {
      const was = rule.enabled ? 'enabled' : 'disabled'
      const now = next.enabled ? 'enabled' : 'disabled'
      line(next, `${was} → ${now}`, was, now)
    }
    const was = record(rule.params)
    const now = record(next.params)
    const params = keysOf(was, now)
      .filter((key) => show(was[key]) !== show(now[key]))
      .map((key) => `${ruleParamLabel(key)} ${paramValue(key, was[key])} → ${paramValue(key, now[key])}`)
    if (params.length > 0) line(next, `changed (${params.join(', ')})`)
  }
  for (const rule of after) {
    if (!beforeIds.has(rule.id)) line(rule, 'added')
  }
  return changes
}

/**
 * Every setting that differs from `a` (the older version) to `b` (the newer):
 * thresholds, pass-rate bands, hard caps, dimension weights, failure-kind
 * budgets, test plan runs and the rules (matched by id). `[]` when the documents agree.
 */
export function diffPolicyDocuments(a: PolicyDocument, b: PolicyDocument): PolicyChange[] {
  return [
    ...thresholdChanges(a, b),
    ...keyedChanges('pass_rate_bands', a.pass_rate_bands, b.pass_rate_bands),
    ...keyedChanges('hard_caps', a.hard_caps, b.hard_caps),
    ...keyedChanges('dimension_weights', a.dimension_weights, b.dimension_weights, 2),
    ...kindChanges(a, b),
    ...manualRunChanges(a, b),
    ...ruleChanges(a, b),
  ]
}

export const NO_DIFFERENCES = 'No settings differ.'
