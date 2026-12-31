/**
 * Issue 998's acceptance check: "A test finds no stored value (for example `QA_ENGINEER`, `slm`, `NO_GO`) in
 * rendered text outside 'Technical details'."
 *
 * Three parts:
 *  1. the check itself has positive controls (it finds each kind of stored value, it leaves words alone, it
 *     refuses an empty render), so no page can pass by rendering nothing;
 *  2. every value of the real vocabularies (`src/types`) has a label in `content/labels.ts` that is not the
 *     stored value: a value added to a union fails here until it is given words;
 *  3. the components that need no page around them are rendered with every value and checked.
 * The pages themselves (Users, Activity, Pipeline runs, Gate policies, AI configuration) run the same check
 * in their own test files, where their mocks already live: search for `expectNoStoredValues`.
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import ActivityDrawer from '@/components/activity/ActivityDrawer'
import ActivityRow from '@/components/activity/ActivityRow'
import DeepRunConfigurationCard from '@/components/deep/DeepRunConfigurationCard'
import { EMPTY_CONFIG } from '@/components/deep/deepRunModel'
import PolicyDiffList from '@/components/policies/PolicyDiffList'
import { diffPolicyDocuments } from '@/components/policies/policyDiff'
import DecisionChip from '@/components/ui/DecisionChip'
import StatusBadge from '@/components/ui/StatusBadge'
import TechnicalDetails from '@/components/ui/TechnicalDetails'
import type { ActivityEvent, ActivityEventDetail } from '@/services/activityService'
import {
  DEFAULT_HARD_CAPS, DEFAULT_KIND_RULES, DEFAULT_PASS_RATE_BANDS, DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS,
  type PolicyDocument,
} from '@/services/policyService'
import { ESTIMATE_FIXTURE, PRESCAN_FIXTURE } from '@/test/agentOpsMocks'
import {
  ORDINARY_WORDS, STORED_VALUES, STORED_VOCABULARIES, expectNoStoredValues, findStoredValues,
} from '@/test/storedValues'
import type { PublicPipelineStatus } from '@/types/agent'
import {
  ACTIVITY_CATEGORY_LABEL, ACTOR_TYPE_LABEL, ANALYSIS_ENGINE_INFO, EVIDENCE_SOURCE_LABEL, MODEL_TIER_INFO,
  POLICY_FIELD_LABELS, ROLE_INFO, RULE_ACTION_INFO, RULE_TYPE_LABEL, STAGE_STATUS_LABEL, activityCategoryLabel,
  activityEventLabel, actorTypeLabel, decisionLabel, dimensionLabel, evidenceSourceLabel, modelTierLabel,
  modelTierOption, pipelineStatusLabel, plainLabel, policyWordsIn, roleLabel, stageStatusLabel, storedValueLabel,
} from './labels'

const activityEvent = vi.hoisted(() => ({ current: null as unknown }))
vi.mock('@/hooks/useActivityFeed', () => ({
  useActivityEvent: () => ({ event: activityEvent.current, error: undefined, isLoading: false }),
}))

const values = (root: Element, options?: Parameters<typeof findStoredValues>[1]) =>
  findStoredValues(root, { minText: 1, ...options }).map((hit) => hit.value)

function html(markup: string): HTMLElement {
  const host = document.createElement('div')
  host.innerHTML = markup
  return host
}

describe('the stored-value check (positive controls)', () => {
  it('reads its vocabularies from the real types: the issue\'s three examples are in them', () => {
    expect(STORED_VOCABULARIES.roles).toContain('QA_ENGINEER')
    expect(STORED_VOCABULARIES.modelTiers).toEqual(expect.arrayContaining(['deterministic', 'slm', 'llm', 'auto']))
    expect(STORED_VOCABULARIES.verdicts).toEqual(expect.arrayContaining(['GO', 'NO_GO', 'CONDITIONAL_GO', 'NOT_EVALUATED']))
    expect(STORED_VOCABULARIES.pipelineStatuses).toEqual(expect.arrayContaining(['in_progress', 'completed', 'failed', 'passed']))
    expect(STORED_VOCABULARIES.activityCategories).toContain('test_management')
    expect(STORED_VOCABULARIES.actorTypes).toContain('service_account')
    expect(STORED_VOCABULARIES.policyFields).toEqual(expect.arrayContaining(['go_threshold', 'yellow_min', 'max_flaky_count', 'hist_recurrence']))
    expect(STORED_VALUES.length).toBeGreaterThan(50)
  })

  it.each([
    ['a role', '<td>QA_ENGINEER</td>', 'QA_ENGINEER'],
    ['a model tier in an option', '<select><option value="slm">slm</option></select>', 'slm'],
    ['a verdict inside a sentence', '<p>Original recommendation: NO_GO (score: 35)</p>', 'NO_GO'],
    ['an upper-case verdict of one word', '<b>GO</b>', 'GO'],
    ['a lower-case tier inside a sentence', '<p>The pipeline runs in llm mode.</p>', 'llm'],
    ['an event type', '<p>feature_flag.updated</p>', 'feature_flag.updated'],
    ['a config key in a sentence', '<li>Pass-rate band yellow_min 95 → 97</li>', 'yellow_min'],
    ['a value no enum declares, by its shape', '<span>some_new_status</span>', 'some_new_status'],
    ['an upper-case value no enum declares', '<span>HUMAN_REQUIRED_NOW</span>', 'HUMAN_REQUIRED_NOW'],
    ['an ordinary word that is the whole text of its element', '<select><option>auto</option></select>', 'auto'],
    ['a status that is the whole text of its element', '<span>completed</span>', 'completed'],
  ])('finds %s', (_what, markup, stored) => {
    expect(values(html(markup))).toContain(stored)
  })

  it.each([
    ['the labels of the same values', '<p>QA Engineer · Small model, fast, low cost · No-Go · Go · Conditional</p>'],
    ['an acronym and a word', '<p>LLM (AI Agent) needs a model connection. Go under risk 20.</p>'],
    ['an ordinary word inside a sentence', '<p>The system default applies; 3 failed, 12 passed, 1 agent.</p>'],
    ['a stored key under Technical details', '<p>Feature flag updated</p><div data-technical-details=""><div>Event type: feature_flag.updated</div></div>'],
    ['a stored key in code, a path, a URL and an e-mail address', '<p>See <code>run_complete</code>, /api/v1/stream/ingest_batch, https://x.test/a_b and first_last@example.test.</p>'],
    ['a stored key in a title', '<span title="hist_recurrence">Historical recurrence</span>'],
  ])('leaves %s alone', (_what, markup) => {
    expect(values(html(markup))).toEqual([])
  })

  it('an allowed token is data of the fixture, not a stored value', () => {
    const host = html('<p>qa_engineer</p><p>QA_LEAD</p>')
    expect(values(host)).toEqual(['qa_engineer', 'QA_LEAD'])
    expect(values(host, { allow: ['qa_engineer'] })).toEqual(['QA_LEAD'])
  })

  it('refuses to pass on an empty render, and names what it found on a failing one', () => {
    expect(() => expectNoStoredValues(html('<div></div>'))).toThrow(/only 0 characters of text were rendered/)
    expect(() => expectNoStoredValues(html('<p>The role of this person is QA_ENGINEER in the project.</p>')))
      .toThrow(/QA_ENGINEER {2}in "The role of this person/)
  })

  it('the Technical details toggle keeps a stored key reachable and out of the checked text', () => {
    render(<div data-testid="host"><p>Feature flag updated by a person in this project.</p><TechnicalDetails>feature_flag.updated</TechnicalDetails></div>)
    const host = screen.getByTestId('host')
    expect(host).not.toHaveTextContent('feature_flag.updated')
    fireEvent.click(within(host).getByRole('button', { name: 'Technical details' }))
    expect(host).toHaveTextContent('feature_flag.updated')
    expect(host.querySelector('[data-technical-details]')).toHaveTextContent('feature_flag.updated')
    expectNoStoredValues(host)
    fireEvent.click(within(host).getByRole('button', { name: 'Hide technical details' }))
    expect(host).not.toHaveTextContent('feature_flag.updated')
  })
})

describe('every stored value has words in the one label map', () => {
  /** The label is not the stored value, holds no stored value, and is not empty. */
  const readable = (stored: string, label: string) => {
    expect(label, stored).not.toBe(stored)
    expect(label.trim().length, stored).toBeGreaterThan(1)
    expect(values(html(`<p>${label}</p>`)), `${stored} → ${label}`).toEqual([])
    if (ORDINARY_WORDS.has(stored)) expect(label, stored).not.toBe(stored)
  }

  it('roles: a name and one line on what the role can do', () => {
    for (const role of STORED_VOCABULARIES.roles) {
      readable(role, roleLabel(role))
      expect(ROLE_INFO[role].description.length, role).toBeGreaterThan(20)
      expect(values(html(`<p>${ROLE_INFO[role].description}</p>`)), role).toEqual([])
    }
    expect(roleLabel('QA_ENGINEER')).toBe('QA Engineer')
  })

  it('model tiers: a name and a cost or speed hint', () => {
    for (const tier of STORED_VOCABULARIES.modelTiers) {
      readable(tier, modelTierLabel(tier))
      expect(MODEL_TIER_INFO[tier].hint, tier).toMatch(/cost|fast|model|tier/)
      readable(tier, modelTierOption(tier))
    }
    expect(modelTierOption('slm')).toBe('Small model, fast, low cost')
  })

  it('verdicts: Go / Conditional / No-Go', () => {
    expect(decisionLabel('GO')).toBe('Go')
    expect(decisionLabel('CONDITIONAL_GO')).toBe('Conditional')
    expect(decisionLabel('NO_GO')).toBe('No-Go')
    for (const verdict of STORED_VOCABULARIES.verdicts) readable(verdict, decisionLabel(verdict))
  })

  it('pipeline runs: Done, needs review / Done / Done with gaps / Failed, and a stage\'s own status', () => {
    const say = (status: PublicPipelineStatus, gaps = false) => pipelineStatusLabel(status, gaps)
    expect([say('in_progress'), say('completed'), say('passed'), say('failed')]).toEqual([
      'In progress', 'Done, needs review', 'Done', 'Failed',
    ])
    expect(say('completed', true)).toBe('Done with gaps')
    expect(say('failed', true)).toBe('Failed')
    for (const status of STORED_VOCABULARIES.pipelineStatuses) readable(status, say(status as PublicPipelineStatus))
    for (const status of Object.keys(STAGE_STATUS_LABEL)) readable(status, stageStatusLabel(status))
  })

  it('activity: categories, who acted, and an event type', () => {
    for (const category of STORED_VOCABULARIES.activityCategories) {
      expect(ACTIVITY_CATEGORY_LABEL[category], category).toBeTruthy()
      readable(category, activityCategoryLabel(category))
    }
    for (const actor of STORED_VOCABULARIES.actorTypes) {
      expect(ACTOR_TYPE_LABEL[actor], actor).toBeTruthy()
      readable(actor, actorTypeLabel(actor))
    }
    expect(activityEventLabel('feature_flag.updated')).toBe('Feature flag updated')
    expect(storedValueLabel('enabled_global')).toBe('Enabled global')
    expect(storedValueLabel('Priya Nair')).toBe('Priya Nair')
    expect(storedValueLabel('3')).toBe('3')
    expect(plainLabel(null)).toBe('—')
  })

  it('gate policies: every stored field has a full label and a one-line meaning', () => {
    const tables = [POLICY_FIELD_LABELS.thresholds, POLICY_FIELD_LABELS.bands, POLICY_FIELD_LABELS.caps, POLICY_FIELD_LABELS.dimensions]
    const named = Object.assign({}, ...tables) as Record<string, { label: string; hint: string }>
    for (const field of STORED_VOCABULARIES.policyFields) {
      expect(named[field], field).toBeTruthy()
      readable(field, named[field].label)
      expect(named[field].hint.length, field).toBeGreaterThan(15)
      expect(values(html(`<p>${named[field].hint}</p>`)), field).toEqual([])
    }
    expect(dimensionLabel('hist_recurrence')).toBe('Historical recurrence')
    expect(dimensionLabel('diagnosis_conf')).toBe('Diagnosis uncertainty')
    expect(POLICY_FIELD_LABELS.dimensions.env_sensitivity.label).toBe('Environment sensitivity')
    for (const [type, label] of Object.entries(RULE_TYPE_LABEL)) readable(type, label)
    for (const [action, info] of Object.entries(RULE_ACTION_INFO)) readable(action, `${info.label}: ${info.hint}`)
    // A sentence the server wrote keeps its meaning and loses its stored words.
    expect(policyWordsIn('Would change NO_GO → CONDITIONAL_GO (composite 61.2 → 48.0) due to rule(s): \'P0\''))
      .toBe('Would change No-Go → Conditional (risk score 61.2 → 48.0) due to rule(s): \'P0\'')
    expect(policyWordsIn('regression_likely: 81.0 (ceiling: 70)')).toBe('likely regression: 81.0 (ceiling: 70)')
  })

  it('engines are described by outcome, and evidence sources by what they are', () => {
    expect(ANALYSIS_ENGINE_INFO.llm.hint).toBe('Best explanations; needs a model connection.')
    for (const info of Object.values(ANALYSIS_ENGINE_INFO)) {
      expect(info.hint).not.toMatch(/LangChain|ReAct|zero dependencies|tier of/)
    }
    expect([evidenceSourceLabel('logs'), evidenceSourceLabel('history'), evidenceSourceLabel('code_changes')])
      .toEqual(['Logs', 'Run history', 'Code changes'])
    for (const [source, label] of Object.entries(EVIDENCE_SOURCE_LABEL)) readable(source, label)
    // A tool the map does not know yet still reads in words.
    expect(evidenceSourceLabel('fetch_new_thing')).toBe('Fetch new thing')
  })
})

describe('components rendered with every value print none of them', () => {
  it('Root cause run settings: every tier and every evidence source', () => {
    // The stored sources are the Root Cause agent's tool names; the three short names are the same things.
    const sources = Object.keys(EVIDENCE_SOURCE_LABEL).filter((source) => !['logs', 'history', 'code_changes'].includes(source))
    expect(sources.length).toBeGreaterThan(20)
    expect(new Set(sources.map(evidenceSourceLabel)).size).toBe(sources.length)
    render(
      <DeepRunConfigurationCard
        preScan={PRESCAN_FIXTURE}
        preScanError={undefined}
        onRetryPreScan={vi.fn()}
        canConfigure
        configuration={{
          ...ESTIMATE_FIXTURE.configuration,
          allowed_tiers: [...STORED_VOCABULARIES.modelTiers],
          evidence_sources: sources,
          project_evidence_sources: sources,
        }}
        config={EMPTY_CONFIG}
        onChange={vi.fn()}
        onEstimate={vi.fn()}
        estimating={false}
        blockedMessage={null}
        onRun={vi.fn()}
        running={false}
        runNote={null}
      />,
    )
    const card = screen.getByTestId('deep-run-configuration')
    // Positive controls: the controls are there, in words.
    const tier = within(card).getByRole('combobox', { name: 'Model tier' }) as HTMLSelectElement
    expect(Array.from(tier.options, (o) => o.value)).toEqual([...STORED_VOCABULARIES.modelTiers])
    expect(Array.from(tier.options, (o) => o.text)).toContain('Small model, fast, low cost')
    expect(within(card).getByText('Max failures')).toBeInTheDocument()
    for (const name of ['Logs', 'Run history', 'Code changes']) {
      expect(within(card).getByRole('checkbox', { name })).toBeInTheDocument()
    }
    expect(within(card).getAllByRole('checkbox').length).toBeGreaterThanOrEqual(sources.length)
    // The pre-scan fixture's signatures and test names are data.
    const controls = card.querySelector('[data-run-controls]') as HTMLElement
    expectNoStoredValues(controls)
  })

  it('an activity row in every category, for every kind of actor', () => {
    const event = (category: string, type: string, index: number): ActivityEvent => ({
      id: `ev-${index}`, project_id: 'p1', release_id: null, occurred_at: '2026-10-20T10:00:00Z',
      category: category as ActivityEvent['category'], event_type: 'feature_flag.updated',
      actor: { type: type as ActivityEvent['actor']['type'], id: 'u1', name: 'Priya Nair', ref: null },
      entity: { type: 'feature_flag', id: 'ff-1', label: null, href: '/settings/flags' },
      target: null, summary: 'Priya Nair turned on a feature flag', context: null, has_diff: true,
      source: { table: 'audit_logs', id: 'al-1' }, group_key: null,
    })
    const rows = STORED_VOCABULARIES.activityCategories.flatMap((category, c) =>
      STORED_VOCABULARIES.actorTypes.map((type, a) => event(category, type, c * 10 + a)))
    render(<MemoryRouter><ul data-testid="feed">{rows.map((e) => <ActivityRow key={e.id} event={e} />)}</ul></MemoryRouter>)
    const feed = screen.getByTestId('feed')
    expect(within(feed).getAllByText('Test management').length).toBe(STORED_VOCABULARIES.actorTypes.length)
    expect(within(feed).getAllByText('Service account').length).toBe(STORED_VOCABULARIES.activityCategories.length)
    expect(within(feed).getAllByRole('link', { name: 'Feature flag' }).length).toBe(rows.length)
    expectNoStoredValues(feed)
  })

  it('an activity event\'s detail: words on the page, the stored names under Technical details', () => {
    const detail: ActivityEventDetail = {
      id: 'ev-1', project_id: 'p1', release_id: null, occurred_at: '2026-10-20T10:00:00Z',
      category: 'configuration', event_type: 'feature_flag.updated',
      actor: { type: 'service_account', id: 'u1', name: 'Priya Nair', ref: null },
      entity: { type: 'feature_flag', id: 'ff-1', label: 'New reports', href: '/settings/flags' },
      target: null, summary: 'Priya Nair turned on New reports', has_diff: true,
      context: { rollout_scope: 'enabled_global', changed_by_role: 'QA_LEAD', note: 'Agreed in the release review' },
      source: { table: 'audit_logs', id: 'al-1' }, group_key: null,
      diff: { before: { enabled_global: false, mode: 'shadow_only' }, after: { enabled_global: true, mode: 'enabled_global' }, changed_fields: ['enabled_global', 'mode'] },
    }
    activityEvent.current = detail
    render(<MemoryRouter><ActivityDrawer projectId="p1" eventId="ev-1" onClose={vi.fn()} /></MemoryRouter>)
    const aside = screen.getByRole('complementary')
    // Positive controls.
    expect(aside).toHaveTextContent('Configuration · Feature flag updated')
    expect(aside).toHaveTextContent('(Service account)')
    expect(aside).toHaveTextContent('Compliance record: Audit log')
    expect(within(aside).getAllByText('Enabled global').length).toBeGreaterThanOrEqual(2)
    expect(aside).toHaveTextContent('Agreed in the release review')
    expectNoStoredValues(aside)
    // The stored names are one click away, and only there.
    fireEvent.click(within(aside).getByRole('button', { name: 'Technical details' }))
    const technical = aside.querySelector('[data-technical-details]') as HTMLElement
    expect(technical).toHaveTextContent('Event type: feature_flag.updated')
    expect(technical).toHaveTextContent('Compliance record: audit_logs · al-1')
    expect(technical).toHaveTextContent('Changed fields: enabled_global, mode')
    expectNoStoredValues(aside)
  })

  it('a policy Compare list in which every stored setting changed', () => {
    const doc = (over: Partial<PolicyDocument>): PolicyDocument => ({
      schema_version: 1, thresholds: { ...DEFAULT_THRESHOLDS }, dimension_weights: { ...DEFAULT_WEIGHTS }, rules: [],
      pass_rate_bands: { ...DEFAULT_PASS_RATE_BANDS }, hard_caps: { ...DEFAULT_HARD_CAPS }, kind_rules: { ...DEFAULT_KIND_RULES },
      ...over,
    })
    const bump = <T extends object>(table: T, by: number) =>
      Object.fromEntries(Object.entries(table).map(([key, value]) => [key, Number(value) + by])) as T
    const before = doc({
      rules: [{ id: 'r1', name: 'Ceiling', type: 'dimension_ceiling', enabled: true, params: { dimension: 'regression_likely', max_score: 70, action: 'BLOCK' } }],
      kind_rules: { enabled: true, test_code: { max_failures: 5, downgrade_to: 'CONDITIONAL_GO' } },
    })
    const after = doc({
      thresholds: bump(DEFAULT_THRESHOLDS, 1), pass_rate_bands: { orange_min: 92, yellow_min: 97, green_min: 99.5 },
      hard_caps: bump(DEFAULT_HARD_CAPS, 1), dimension_weights: bump(DEFAULT_WEIGHTS, 0.01),
      rules: [{ id: 'r1', name: 'Ceiling', type: 'dimension_ceiling', enabled: false, params: { dimension: 'hist_recurrence', max_score: 60, action: 'WARN' } }],
      kind_rules: { enabled: true, test_code: { max_failures: 2, downgrade_to: 'CONDITIONAL_GO', min_confidence_to_excuse: 80 }, infrastructure: { max_failures: 1, downgrade_to: 'CONDITIONAL_GO' } },
      manual_runs: { blocking: true },
    })
    const changes = diffPolicyDocuments(before, after)
    expect(changes.length).toBeGreaterThanOrEqual(STORED_VOCABULARIES.policyFields.length)
    render(<PolicyDiffList changes={changes} />)
    const list = screen.getByRole('list', { name: 'Changed settings' })
    expect(list).toHaveTextContent('Go starts at: 95% → 97%')
    expect(list).toHaveTextContent('Conditional starts at: 90% → 92%')
    expectNoStoredValues(list)
  })

  it('the status pill and the verdict chip print words for every stored value', () => {
    render(
      <div data-testid="pills">
        {STORED_VOCABULARIES.verdicts.map((verdict) => <DecisionChip key={verdict} decision={verdict} />)}
        {(['in_progress', 'completed', 'passed', 'failed'] as const).map((status) => (
          <StatusBadge key={status} status={status === 'completed' ? 'passed' : status} label={pipelineStatusLabel(status)} />
        ))}
        <StatusBadge status="broken" label={pipelineStatusLabel('completed', true)} />
      </div>,
    )
    const pills = screen.getByTestId('pills')
    expect(pills).toHaveTextContent('GoNo-GoConditional')
    expect(pills).toHaveTextContent('Done, needs review')
    expect(pills).toHaveTextContent('Done with gaps')
    expectNoStoredValues(pills, { minText: 20 })
  })
})
