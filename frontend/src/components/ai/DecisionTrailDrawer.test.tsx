/**
 * The AI decision trail: what it shows for a loaded trail, what the search box
 * and the stage filter keep, and its loading, failed and closed states. The
 * real `useDecisionTrail` runs; only the HTTP service is replaced.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { decisionTrailService } from '@/services/decisionTrailService'
import type { DecisionTrailResponse, PerTestRouting, StageDecisionSummary } from '@/types/decisionTrail'
import DecisionTrailDrawer from './DecisionTrailDrawer'
import { STORED_VOCABULARIES, findStoredValues } from '@/test/storedValues'

vi.mock('@/services/decisionTrailService', () => ({ decisionTrailService: { get: vi.fn() } }))
const get = vi.mocked(decisionTrailService.get)

const stage = (over: Partial<StageDecisionSummary>): StageDecisionSummary => ({
  stage_name: 'triage', status: 'completed', started_at: null, completed_at: null, duration_seconds: null,
  analysis_mode: null, fallback_used: false, fallback_reason: null, route_rationale: null, error_category: null,
  skipped_reason: null, execution_path: null, confidence_score: null, evidence_count: null, input_tokens: null,
  output_tokens: null, cost_usd: null, decision_log: [], ...over,
})

const row = (over: Partial<PerTestRouting>): PerTestRouting => ({
  test_case_id: 'case-0001-long', test_name: 'login works', analysis_mode: 'rules', mode_requested: null,
  fallback_from: null, fallback_reason: null, confidence_adjustments: null, retry_count: null,
  duration_seconds: 1, ...over,
})

const trail = (over: Partial<DecisionTrailResponse> = {}): DecisionTrailResponse => ({
  run_id: 'run-1', pipeline_run_id: 'p-1', workflow_type: 'deep', pipeline_status: 'completed', started_at: null,
  completed_at: null, total_cost_usd: 0.01234, total_tokens: 12345,
  stages: [
    stage({
      stage_name: 'triage', duration_seconds: 2.345, analysis_mode: 'mixed', cost_usd: 0.002, confidence_score: 80,
      route_rationale: 'Enough evidence', execution_path: 'fast',
      decision_log: [
        { at: '', decision_point: 'engine', chosen: 'llm', rationale: 'Stack trace is novel', alternatives: ['rules', 'ml'], test_case_id: 'abcdefgh-1234' },
        { at: '', decision_point: 'depth', chosen: 'shallow', rationale: 'Budget is low' },
      ],
    }),
    stage({ stage_name: 'cluster', status: 'failed', error_category: 'timeout', fallback_used: true }),
    stage({ stage_name: 'report', status: 'skipped', skipped_reason: 'Nothing to report', cost_usd: 0 }),
  ],
  workflow_events: [
    { at: '', decision_point: 'fast_path', chosen: 'skip_llm', rationale: 'All failures known', alternatives: ['full_run'] },
  ],
  per_test: [
    row({ test_case_id: 'slow-test', test_name: 'slow checkout', duration_seconds: 9 }),
    row({ test_case_id: 'quick-test', test_name: 'quick login', duration_seconds: 1 }),
    row({ test_case_id: 'fallback-test', test_name: 'fallback cart', fallback_from: 'llm', duration_seconds: 0.5 }),
  ],
  mode_distribution: { rules: 2, llm: 1 }, fallback_count: 1,
  ...over,
})

const outage = Object.assign(new Error('Request failed with status code 503'), {
  response: { status: 503, data: { detail: 'trail store is down' } },
})
const onClose = vi.fn()
const ui = (open = true, runId: string | null = 'run-1') => (
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
    <DecisionTrailDrawer runId={runId} open={open} onClose={onClose} />
  </SWRConfig>
)
const search = () => screen.getByRole('searchbox', { name: 'Search decision trail' })
const stageNames = () => {
  const names = ['Triage', 'Cluster', 'Report']
  return within(screen.getByRole('region', { name: 'Decision trail' })).queryAllByText(
    (text, el) => el?.tagName === 'SPAN' && names.includes(text),
  ).map((el) => el.textContent)
}
const testRows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1).map((r) => r.textContent)

beforeEach(() => {
  vi.clearAllMocks()
  get.mockResolvedValue(trail())
})

describe('DecisionTrailDrawer', () => {
  it('closed: renders nothing and asks the server for nothing', () => {
    const { container } = render(ui(false))
    expect(container).toBeEmptyDOMElement()
    expect(get).not.toHaveBeenCalled()
  })

  it('a failed read says so with the reason, not an empty trail', async () => {
    get.mockRejectedValue(outage)
    render(ui())
    expect(await screen.findByText('Could not load decision trail')).toBeInTheDocument()
    expect(screen.getByText('trail store is down')).toBeInTheDocument()
    expect(screen.queryByText(/No pipeline has been executed/)).toBeNull()
  })

  it('Retry after a failed read shows the trail', async () => {
    get.mockRejectedValueOnce(outage)
    render(ui())
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('$0.0123')).toBeInTheDocument()
    expect(screen.queryByText('Could not load decision trail')).toBeNull()
  })

  it('shows the totals, the mode mix and each stage with its outcome', async () => {
    render(ui())
    expect(await screen.findByText('$0.0123')).toBeInTheDocument()
    expect(screen.getByText('12,345')).toBeInTheDocument()
    // Issue 998: the engine by its one name; the stored mode only in the title.
    expect(screen.getByTitle('2 tests answered by Rules-Based (rules)')).toHaveTextContent('Rules-Based×2')
    expect(stageNames()).toEqual(['Triage', 'Cluster', 'Report'])
    expect(screen.getByText('2.35s')).toBeInTheDocument()
    expect(screen.getByText('Confidence: 80%')).toBeInTheDocument()
    expect(screen.getByText('Error: Timeout')).toHaveAttribute('title', 'timeout')
    expect(screen.getByText('Fallback: reason not recorded')).toBeInTheDocument()
    expect(screen.getByText('Skipped: Nothing to report')).toBeInTheDocument()
    // A zero cost earns no badge; the one stage that spent money has it.
    expect(screen.getByText('$0.0020')).toBeInTheDocument()
    expect(screen.queryByText('$0.0000')).toBeNull()
    expect(screen.getByText('Rejected: Rules-Based, Machine Learning')).toBeInTheDocument()
    expect(screen.getByText('abcdefgh')).toBeInTheDocument()
  })

  // Issue 998 (the place PR 1003 left): the trail printed the engine as stored (`rules×2`, `mode: mixed`,
  // `path: fast`, a table cell `llm`, `Rejected: rules, ml`). Every engine the types and the label map declare,
  // in every place the drawer prints one, must read as its one name.
  it('issue 998: every engine reads as its one name in the mix, the stage pills, the choices and the table', async () => {
    const engines = [...STORED_VOCABULARIES.analysisEngines]
    get.mockResolvedValue(trail({
      mode_distribution: Object.fromEntries(engines.map((engine, index) => [engine, index + 1])),
      stages: engines.map((engine, index) => stage({
        stage_name: `Stage ${index + 1}`, analysis_mode: engine, execution_path: engines[(index + 1) % engines.length],
        decision_log: [{
          at: '', decision_point: 'Engine', chosen: engine, rationale: 'Chosen for this failure',
          alternatives: engines.filter((other) => other !== engine).slice(0, 3),
        }],
      })),
      workflow_events: engines.map((engine) => ({
        at: '', decision_point: 'Engine', chosen: engine, rationale: 'Chosen for this run', alternatives: [engines[0]],
      })),
      per_test: engines.map((engine, index) => row({
        test_case_id: `case-${index}`, test_name: `Checkout step ${index + 1}`, analysis_mode: engine,
        fallback_from: engines[(index + 2) % engines.length],
      })),
    }))
    render(ui())
    await screen.findByText('$0.0123')
    const drawer = screen.getByRole('region', { name: 'Decision trail' })
    // Positive controls: the names are on the page, the stored key one hover away.
    const count = engines.indexOf('rules') + 1
    expect(screen.getByTitle(`${count} ${count === 1 ? 'test' : 'tests'} answered by Rules-Based (rules)`)).toHaveTextContent(`Rules-Based×${count}`)
    expect(within(drawer).getAllByText('Engine: Machine Learning').length).toBeGreaterThan(0)
    expect(within(drawer).getAllByText('Path: Full investigation')[0]).toHaveAttribute('title', 'react_agent')
    expect(within(screen.getByRole('table')).getAllByText('LLM (AI Agent)').length).toBeGreaterThan(0)
    expect(testRows()).toHaveLength(engines.length)
    // No engine is printed as stored, anywhere in the drawer.
    const found = findStoredValues(drawer).filter((hit) => (STORED_VOCABULARIES.analysisEngines as readonly string[]).includes(hit.value))
    expect(found, found.map((hit) => `${hit.value} in "${hit.where}"`).join('\n')).toEqual([])
  })

  it('takes focus to the search box once the trail is there', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    expect(search()).toHaveFocus()
  })

  it('lists tests that fell back first, then the slowest', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    expect(testRows()).toEqual([
      expect.stringContaining('fallback cart'), expect.stringContaining('slow checkout'), expect.stringContaining('quick login'),
    ])
    expect(screen.getByText('LLM (AI Agent) → Rules-Based')).toBeInTheDocument()
    expect(screen.getByText(/1 test fell back from the requested engine/)).toBeInTheDocument()
  })

  it('caps the test table at 100 rows and says how many there are', async () => {
    get.mockResolvedValue(trail({
      per_test: Array.from({ length: 101 }, (_, i) => row({ test_case_id: `case-${i}`, test_name: `t${i}` })),
    }))
    render(ui())
    expect(await screen.findByText('Showing 100 of 101 tests.')).toBeInTheDocument()
    expect(testRows()).toHaveLength(100)
  })

  it('a run with no pipeline says so', async () => {
    get.mockResolvedValue(trail({ stages: [], workflow_events: [], per_test: [], mode_distribution: {}, workflow_type: null, pipeline_status: null }))
    render(ui())
    expect(await screen.findByText('No pipeline has been executed for this run yet.')).toBeInTheDocument()
    expect(screen.queryByText('Workflow routing')).toBeNull()
    expect(screen.queryByRole('table')).toBeNull()
  })
})

describe('DecisionTrailDrawer filters', () => {
  it('a query that hits one decision keeps that stage with only the matching decision', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    fireEvent.change(search(), { target: { value: '  NOVEL ' } })
    expect(stageNames()).toEqual(['Triage'])
    expect(screen.getByText('Stack trace is novel')).toBeInTheDocument()
    expect(screen.queryByText('Budget is low')).toBeNull()
    expect(screen.getByText(/1 stage · 0 workflow events · 0 per-test rows match the filter/)).toBeInTheDocument()
  })

  it('a query that hits the stage itself keeps its whole decision log', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    fireEvent.change(search(), { target: { value: 'enough evidence' } })
    expect(stageNames()).toEqual(['Triage'])
    expect(screen.getByText('Stack trace is novel')).toBeInTheDocument()
    expect(screen.getByText('Budget is low')).toBeInTheDocument()
  })

  it('a query searches rejected alternatives and test names too', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    fireEvent.change(search(), { target: { value: 'full_run' } })
    expect(screen.getByText('All failures known')).toBeInTheDocument()
    expect(stageNames()).toEqual([])
    fireEvent.change(search(), { target: { value: 'checkout' } })
    expect(testRows()).toEqual([expect.stringContaining('slow checkout')])
    expect(screen.queryByText('All failures known')).toBeNull()
  })

  it('the stage filter narrows the stages and leaves routing and tests alone', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    fireEvent.change(screen.getByRole('combobox', { name: 'Stage filter' }), { target: { value: 'cluster' } })
    expect(stageNames()).toEqual(['Cluster'])
    expect(screen.getByText(/1 stage · 1 workflow event · 3 per-test rows match the filter/)).toBeInTheDocument()
  })

  it('closing resets the filters, so the next run opens unfiltered', async () => {
    const { rerender } = render(ui())
    await screen.findByText('$0.0123')
    fireEvent.change(search(), { target: { value: 'novel' } })
    fireEvent.change(screen.getByRole('combobox', { name: 'Stage filter' }), { target: { value: 'cluster' } })
    rerender(ui(false))
    rerender(ui(true, 'run-2'))
    await waitFor(() => expect(search()).toHaveValue(''))
    expect(screen.getByRole('combobox', { name: 'Stage filter' })).toHaveValue('all')
    expect(get).toHaveBeenLastCalledWith('run-2')
  })

  it('a filter that matches no stage does not claim the pipeline never ran', async () => {
    render(ui())
    await screen.findByText('$0.0123')
    fireEvent.change(search(), { target: { value: 'checkout' } })
    expect(screen.queryByText('No pipeline has been executed for this run yet.')).toBeNull()
    expect(screen.getByText('No stage matches the filter.')).toBeInTheDocument()
  })
})

// Issue 1075: the trail's pills and choices printed what the pipeline stores: the status pill `completed`, the
// run kind `deep`, a decision point `triage_gate`, a choice `NO_GO` (as "No go"), a role `QA_LEAD` (as "Qa lead"),
// a category `PRODUCT_BUG`, and the pills `conf: 80`, `error: classification_error`, `fallback: no_log_context`.
describe('DecisionTrailDrawer: labels in place of stored values (issue 1075)', () => {
  it('the status, the run kind, each decision point and each choice read in words; the stored value is the title', async () => {
    get.mockResolvedValue(trail({
      pipeline_status: 'completed', workflow_type: 'deep',
      stages: [
        stage({
          stage_name: 'release_decision', confidence_score: 80, fallback_used: true, fallback_reason: 'no_log_context',
          error_category: 'classification_error', skipped_reason: 'skip_no_failures',
          decision_log: [
            { at: '', decision_point: 'triage_gate', chosen: 'NO_GO', rationale: 'Two blockers are open', alternatives: ['GO', 'CONDITIONAL_GO'] },
            { at: '', decision_point: 'sign_off_owner', chosen: 'QA_LEAD', rationale: 'Owns quality for the project', alternatives: ['RELEASE_MANAGER', 'auto'] },
            { at: '', decision_point: 'classification_hint', chosen: 'PRODUCT_BUG', rationale: 'A project rule matched', alternatives: ['INFRASTRUCTURE'] },
          ],
        }),
      ],
      workflow_events: [
        { at: '', decision_point: 'route_after_summary', chosen: 'CONDITIONAL_GO', rationale: 'Risk is moderate', alternatives: ['NO_GO'] },
      ],
      per_test: [],
    }))
    render(ui())
    await screen.findByText('$0.0123')
    const drawer = screen.getByRole('region', { name: 'Decision trail' })

    expect(within(drawer).getByTitle('completed')).toHaveTextContent(/^Done$/)
    expect(within(drawer).getByTitle('deep')).toHaveTextContent(/^Deep investigation$/)
    expect(within(drawer).getByTitle('release_decision')).toHaveTextContent(/^Release decision$/)
    expect(within(drawer).getByTitle('triage_gate')).toHaveTextContent(/^Triage gate$/)
    // The shared verdict words and role labels, with the stored value one hover away.
    expect(within(drawer).getByTitle('NO_GO')).toHaveTextContent(/^No-Go$/)
    expect(within(drawer).getByText('Rejected: Go, Conditional')).toBeInTheDocument()
    expect(within(drawer).getByTitle('QA_LEAD')).toHaveTextContent(/^QA Lead$/)
    expect(within(drawer).getByText('Rejected: Release Manager, Auto')).toBeInTheDocument()
    expect(within(drawer).getByTitle('PRODUCT_BUG')).toHaveTextContent(/^Product bug$/)
    expect(within(drawer).getByText('Rejected: Infrastructure')).toBeInTheDocument()
    expect(within(drawer).getByTitle('CONDITIONAL_GO')).toHaveTextContent(/^Conditional$/)
    expect(within(drawer).getByText('Rejected: No-Go')).toBeInTheDocument()
    // The pills.
    expect(within(drawer).getByText('Confidence: 80%')).toBeInTheDocument()
    expect(within(drawer).getByText('Error: Classification error')).toHaveAttribute('title', 'classification_error')
    expect(within(drawer).getByText('Fallback: No log context')).toHaveAttribute('title', 'no_log_context')
    expect(within(drawer).getByText('Skipped: Skip no failures')).toBeInTheDocument()
    // The stage filter lists the stage by the same words and still filters by the stored name.
    expect(within(screen.getByRole('combobox', { name: 'Stage filter' })).getByRole('option', { name: 'Release decision' })).toHaveValue('release_decision')
    // Nothing is printed as stored, anywhere in the trail.
    const found = findStoredValues(drawer, { also: ['completed', 'deep', 'triage_gate', 'release_decision', 'classification_error', 'no_log_context', 'No go', 'Qa lead'] })
    expect(found, found.map((hit) => `${hit.value} in "${hit.where}"`).join('\n')).toEqual([])
  })

  it('a reason written as a sentence is kept as written, and the search still finds a stored word', async () => {
    get.mockResolvedValue(trail({
      stages: [stage({ stage_name: 'ownership', fallback_used: true, fallback_reason: 'No ownership rule matched. Configure rules in the Ownership Editor.' })],
      workflow_events: [{ at: '', decision_point: 'triage_gate', chosen: 'NO_GO', rationale: 'Two blockers are open' }],
      per_test: [],
    }))
    render(ui())
    await screen.findByText('$0.0123')
    expect(screen.getByText('Fallback: No ownership rule matched. Configure rules in the Ownership Editor.')).toBeInTheDocument()
    fireEvent.change(search(), { target: { value: 'no_go' } })
    expect(screen.getByText('Two blockers are open')).toBeInTheDocument()
  })
})
