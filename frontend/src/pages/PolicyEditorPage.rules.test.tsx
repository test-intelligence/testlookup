/**
 * PolicyEditorPage: what an Administrator sets is the policy document that is
 * sent. Every rule type, the caps, the failure-kind budgets, the bands and the
 * weights, and what a cleared number becomes (`PolicyEditorPage.test.tsx`
 * covers the layout, the defaults and the publish).
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  createPolicy, DEFAULT_HARD_CAPS, DEFAULT_KIND_RULES, DEFAULT_PASS_RATE_BANDS, DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS,
  getPolicy, type PolicyDocument, type PolicySummary,
} from '@/services/policyService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import PolicyEditorPage from './PolicyEditorPage'
import { expectNoStoredValues } from '@/test/storedValues'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/components/runs/RunPicker', () => ({ default: () => null }))
vi.mock('@/services/policyService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/policyService')>()), createPolicy: vi.fn(), getPolicy: vi.fn(),
}))

function open(path = '/policies/new') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="policies/:policyId" element={<PolicyEditorPage />} /></Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}
const set = (label: string, value: string, within_: HTMLElement = document.body) =>
  fireEvent.change(within(within_).getByLabelText(label), { target: { value } })
const valueOf = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value
const add = (type: string) => set('Add rule', type)
const card = (type: string) => document.querySelector(`[data-policy-rule="${type}"]`) as HTMLElement
const section = (name: RegExp) => screen.getByRole('button', { name })

/** Names the policy, presses Save Draft and hands back the document that was sent. */
async function sent(): Promise<PolicyDocument> {
  set('Name', 'Payments gate')
  fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
  await waitFor(() => expect(createPolicy).toHaveBeenCalledTimes(1))
  return vi.mocked(createPolicy).mock.calls[0][0].rules as PolicyDocument
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(createPolicy).mockResolvedValue({ id: 'pol-1' } as PolicySummary)
  vi.mocked(getPolicy).mockReturnValue(new Promise(() => undefined))
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
  useProjectStore.setState({ projects: [{ id: 'proj-pay', name: 'Payments' }] as never })
})
afterEach(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState({ projects: [] })
})

describe('PolicyEditorPage: a rule is sent as it was set', () => {
  it.each([
    { type: 'flaky_recurrence', name: 'Flaky test limit', typed: { 'Most flaky tests': '3', 'When it fails': 'WARN' }, params: { max_flaky_tests: 3, action: 'WARN' } },
    { type: 'open_defect_limit', name: 'Open defect limit', typed: { 'Most open defects': '2', 'When it fails': 'INFO' }, params: { max_open_defects: 2, action: 'INFO' } },
    {
      type: 'dimension_ceiling', name: 'Risk dimension limit', typed: { Dimension: 'blast_radius', 'Highest score (0-100)': '62.5', 'When it fails': 'WARN' },
      params: { dimension: 'blast_radius', max_score: 62.5, action: 'WARN' },
    },
    {
      type: 'perf_regression', name: 'Performance regression',
      typed: { 'Max slower tests': '1', 'Min σ above baseline': '4.5', 'When it fails': 'WARN', 'Max slower suites': '2', 'Suite slower by (×)': '2.5' },
      params: { max_spikes: 1, min_sigma: 4.5, action: 'WARN', max_suite_regressions: 2, suite_ratio: 2.5 },
    },
  ])('$type', async ({ type, name, typed, params }) => {
    open()
    add(type)
    for (const [label, value] of Object.entries(typed)) set(label, value as string)
    expect((await sent()).rules).toEqual([{ id: expect.stringMatching(new RegExp(`^${type}-\\d+$`)), name, type, enabled: true, params }])
  })

  it('override_rules: forbidding NO_GO to GO, and the shortest reason', async () => {
    open()
    add('override_rules')
    expect(screen.getByLabelText('A No-Go may be overridden to Go')).toBeChecked()
    fireEvent.click(screen.getByLabelText('A No-Go may be overridden to Go'))
    set('Shortest override reason (characters)', '20')
    expect((await sent()).rules[0].params).toEqual({ allow_override_to_go_from_no_go: false, require_reason_min_length: 20 })
  })

  it('a cleared count means none; a cleared floor goes back to the smallest one the rule can use', async () => {
    open()
    for (const type of ['flaky_recurrence', 'open_defect_limit', 'dimension_ceiling', 'override_rules', 'perf_regression']) add(type)
    set('Shortest override reason (characters)', '20')
    set('Max slower tests', '7')
    set('Max slower suites', '7')
    set('Min σ above baseline', '9')
    set('Suite slower by (×)', '9')
    for (const label of [
      'Most flaky tests', 'Most open defects', 'Highest score (0-100)', 'Shortest override reason (characters)', 'Max slower tests', 'Max slower suites', 'Min σ above baseline', 'Suite slower by (×)',
    ]) set(label, '')
    const params = Object.fromEntries((await sent()).rules.map((rule) => [rule.type, rule.params]))
    expect(params.flaky_recurrence.max_flaky_tests).toBe(0)
    expect(params.open_defect_limit.max_open_defects).toBe(0)
    expect(params.dimension_ceiling.max_score).toBe(0)
    expect(params.override_rules.require_reason_min_length).toBe(0)
    expect(params.perf_regression).toMatchObject({ max_spikes: 0, max_suite_regressions: 0, min_sigma: 3, suite_ratio: 1.5 })
  })

  it('several rules: each edit, switch and removal is for its own rule', async () => {
    open()
    expect(screen.getByText('No rules configured. The policy will use thresholds only.')).toBeInTheDocument()
    for (const type of ['flaky_recurrence', 'open_defect_limit', 'dimension_ceiling']) add(type)
    // The picker goes back to its prompt, so the same rule type can be added again.
    expect(valueOf('Add rule')).toBe('')
    set('Rule name', 'No open defects', card('open_defect_limit'))
    set('Most open defects', '0')
    set('When it fails', 'WARN', card('dimension_ceiling'))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Risk dimension limit enabled' }))
    fireEvent.click(within(card('flaky_recurrence')).getByRole('button', { name: 'Remove' }))
    expect(card('flaky_recurrence')).toBeNull()

    expect((await sent()).rules).toEqual([
      { id: expect.any(String), name: 'No open defects', type: 'open_defect_limit', enabled: true, params: { max_open_defects: 0, action: 'BLOCK' } },
      { id: expect.any(String), name: 'Risk dimension limit', type: 'dimension_ceiling', enabled: false, params: { dimension: 'regression_likely', max_score: 70, action: 'WARN' } },
    ])
  })
})

// Issue 998's acceptance check on this page: every rule type added, every section open, every dimension chosen.
describe('PolicyEditorPage: no stored value is printed', () => {
  it('the whole form reads in words: thresholds, bands, rules, caps, failure kinds and weights', () => {
    open()
    for (const type of ['flaky_recurrence', 'open_defect_limit', 'dimension_ceiling', 'override_rules', 'perf_regression']) add(type)
    for (const name of [/^Hard caps/, /^Failure-kind weighting/, /^Dimension weights/]) fireEvent.click(section(name))
    fireEvent.click(screen.getByLabelText('Enabled (opt-in)'))
    for (const budget of screen.getAllByLabelText(/ budget$/)) fireEvent.click(budget)
    const form = document.querySelector('main') ?? document.body
    // Positive controls: the fields are there under their full labels, and a stored value is still what is sent.
    for (const label of [
      'Go below risk score', 'No-Go from risk score', 'Pass rate needed for Go (%)', 'Conditional starts at (%)', 'Go starts at (%)',
      'Green starts at (%)', 'Most flaky tests', 'Most open defects', 'Highest score (0-100)', 'P0 defects allowed', 'Flaky tests allowed',
      'New failures allowed in 24 hours', 'User impact', 'Diagnosis uncertainty',
    ]) expect(screen.getByLabelText(label), label).toBeInTheDocument()
    const action = within(card('flaky_recurrence')).getByLabelText('When it fails') as HTMLSelectElement
    expect(Array.from(action.options, (o) => [o.value, o.text])).toEqual([
      ['BLOCK', 'Block: the verdict is No-Go'], ['WARN', 'Warn: a Go becomes Conditional'], ['INFO', 'Note only: the verdict does not change'],
    ])
    const dimension = screen.getByLabelText('Dimension') as HTMLSelectElement
    expect(Array.from(dimension.options, (o) => o.value)).toContain('hist_recurrence')
    expect(Array.from(dimension.options, (o) => o.text)).toContain('Historical recurrence')
    expect(screen.getByText('A risk score at or above this is a No-Go.')).toBeInTheDocument()
    expectNoStoredValues(form)
  })
})

describe('PolicyEditorPage: a rule stored without its numbers', () => {
  const stored = (type: string, params: Record<string, unknown>) => {
    vi.mocked(getPolicy).mockResolvedValue({
      id: 'pol-api', project_id: null, version: 1, name: 'From the API', description: null, is_active: false, is_draft: true,
      rules: {
        schema_version: 1, thresholds: DEFAULT_THRESHOLDS, dimension_weights: DEFAULT_WEIGHTS,
        rules: [{ id: 'r1', name: 'Rule', type, enabled: true, params }],
      },
    } as unknown as PolicySummary)
    open('/policies/pol-api')
  }

  it.each([
    // What `policy_evaluator_service` applies when the key is absent.
    { type: 'flaky_recurrence', shows: { 'Most flaky tests': '10', 'When it fails': 'BLOCK' } },
    { type: 'open_defect_limit', shows: { 'Most open defects': '5', 'When it fails': 'BLOCK' } },
    { type: 'override_rules', shows: { 'Shortest override reason (characters)': '0' } },
    { type: 'perf_regression', shows: { 'Max slower tests': '0', 'Min σ above baseline': '3', 'Max slower suites': '0', 'Suite slower by (×)': '1.5', 'When it fails': 'BLOCK' } },
  ])('$type shows what the gate applies', async ({ type, shows }) => {
    stored(type, {})
    await screen.findByDisplayValue('From the API')
    for (const [label, value] of Object.entries(shows)) expect(valueOf(label), label).toBe(value)
  })

  it('dimension_ceiling shows the score the gate applies', async () => {
    stored('dimension_ceiling', { dimension: 'blast_radius' })
    await screen.findByDisplayValue('From the API')
    expect(valueOf('Highest score (0-100)')).toBe('100')
    expect(valueOf('Dimension')).toBe('blast_radius')
    expect(screen.queryByRole('option', { name: 'None (never blocks)' })).toBeNull()
  })

  it('dimension_ceiling without a dimension does not name one: the gate checks none', async () => {
    stored('dimension_ceiling', { max_score: 70 })
    await screen.findByDisplayValue('From the API')
    expect(screen.getByLabelText('Dimension')).toHaveDisplayValue('None (never blocks)')
  })
})

describe('PolicyEditorPage: the caps, the budgets, the bands and the weights', () => {
  it('sends the caps as typed, and says them while the section is closed', async () => {
    open()
    fireEvent.click(section(/^Hard caps/))
    set('P0 defects allowed', '2')
    set('Flaky tests allowed', '')
    set('New failures allowed in 24 hours', '5')
    fireEvent.click(section(/^Hard caps/))
    expect(section(/^Hard caps/)).toHaveTextContent('P0 defects ≤ 2 · flaky ≤ 0 · new failures (24h) ≤ 5')
    expect((await sent()).hard_caps).toEqual({ max_p0_defects: 2, max_flaky_count: 0, max_new_failures_24h: 5 })
  })

  it('failure kinds: off until enabled, a budget per kind, the confidence floor kept in 0-100 or none', async () => {
    open()
    const kinds = () => section(/^Failure-kind weighting/)
    fireEvent.click(kinds())
    expect(kinds()).toHaveTextContent('Off (opt-in)')
    expect(screen.queryByLabelText('Infrastructure budget')).toBeNull()
    fireEvent.click(screen.getByLabelText('Enabled (opt-in)'))
    expect(kinds()).toHaveTextContent('On · no budgets')

    fireEvent.click(screen.getByLabelText('Infrastructure budget'))
    expect(valueOf('Max failures excused')).toBe('5')
    set('Max failures excused', '-3')
    expect(valueOf('Max failures excused')).toBe('0')
    set('Max failures excused', '8')
    const floor = 'Min confidence to excuse (optional, 0-100)'
    for (const [typed, kept] of [['150', '100'], ['-5', '0'], ['60', '60']]) {
      set(floor, typed)
      expect(valueOf(floor), typed).toBe(kept)
    }
    fireEvent.click(screen.getByLabelText('Test code budget'))
    expect(kinds()).toHaveTextContent('On · budgets: infrastructure, test code')
    fireEvent.click(screen.getByLabelText('Infrastructure budget'))
    expect(kinds()).toHaveTextContent('On · budgets: test code')
    set(floor, '40')
    set(floor, '')

    expect((await sent()).kind_rules).toEqual({
      enabled: true, infrastructure: null,
      test_code: { max_failures: 5, downgrade_to: 'CONDITIONAL_GO', min_confidence_to_excuse: null },
    })
  })

  it('switching the kinds off again sends them off', async () => {
    open()
    fireEvent.click(section(/^Failure-kind weighting/))
    fireEvent.click(screen.getByLabelText('Enabled (opt-in)'))
    fireEvent.click(screen.getByLabelText('Enabled (opt-in)'))
    expect(screen.queryByLabelText('Test code budget')).toBeNull()
    expect((await sent()).kind_rules).toEqual({ enabled: false })
  })

  it('bands must rise: two equal ones say so and are not sent; a rising set is', async () => {
    open()
    set('Name', 'Payments gate')
    set('Conditional starts at (%)', '95')
    expect(screen.getByText('Each band must start above the one before it (Conditional, then Go, then green)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(toast.error).toHaveBeenCalledWith('Each pass-rate band must start above the one before it (Conditional, then Go, then green)')
    set('Conditional starts at (%)', '80')
    set('Go starts at (%)', '99')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(toast.error).toHaveBeenCalledTimes(2)
    expect(createPolicy).not.toHaveBeenCalled()

    set('Green starts at (%)', '99.5')
    expect(screen.getByText('Bands valid')).toBeInTheDocument()
    expect((await sent()).pass_rate_bands).toEqual({ orange_min: 80, yellow_min: 99, green_min: 99.5 })
  })

  it('thresholds and weights are sent as typed; what was not touched keeps its default', async () => {
    open()
    set('Go below risk score', '15.5')
    set('Pass rate needed for Go (%)', '')
    fireEvent.click(section(/^Dimension weights/))
    set('User impact', '0.30')
    expect(section(/^Dimension weights/)).toHaveTextContent('Sum: 1.05 (must be 1.00)')
    set('Likely regression', '0.15')
    expect(section(/^Dimension weights/)).toHaveTextContent('Sum: 1.00')
    expect(await sent()).toEqual({
      schema_version: 1, rules: [],
      thresholds: { ...DEFAULT_THRESHOLDS, go_threshold: 15.5, pass_rate_minimum: 0 },
      dimension_weights: { ...DEFAULT_WEIGHTS, user_impact: 0.3, regression_likely: 0.15 },
      pass_rate_bands: DEFAULT_PASS_RATE_BANDS, hard_caps: DEFAULT_HARD_CAPS, kind_rules: DEFAULT_KIND_RULES,
    })
  })
})
