/**
 * What the pipeline timeline says: each event in words, its details as text,
 * how long a stage took, the stages in the order the work is done, and the
 * detail of the stage that is chosen.
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import WorkflowTimeline, { type WorkflowEventNode, type WorkflowStageNode } from './WorkflowTimeline'

const stage = (stage_name: string, status = 'completed', more: Partial<WorkflowStageNode> = {}): WorkflowStageNode => ({ stage_name, status, ...more })
const event = (event_type: string, detail: Record<string, unknown> = {}, stage_name: string | null = 'root_cause_analysis'): WorkflowEventNode =>
  ({ event_type, stage_name, timestamp: null, detail })
const feed = (...events: WorkflowEventNode[]) => render(<WorkflowTimeline showEventFeed stages={[stage('summary')]} events={events} />)
const stageNames = () => [...document.querySelectorAll('button p:first-child')].map((name) => name.textContent)

describe('the event feed', () => {
  it.each<[string, Record<string, unknown>, string]>([
    ['stage_started', {}, 'Root Cause Analysis started'],
    ['stage_completed', {}, 'Root Cause Analysis completed'],
    ['stage_failed', {}, 'Root Cause Analysis failed'],
    ['stage_skipped', {}, 'Root Cause Analysis skipped'],
    ['tool_invoked', { tool_name: 'splunk_search' }, 'splunk_search'],
    ['tool_invoked', { tool: 'get_logs' }, 'get_logs'],
    ['tool_invoked', {}, 'Tool invoked'],
    ['llm_called', {}, 'LLM call in Root Cause Analysis'],
    ['cache_hit', {}, 'Cache hit in Root Cause Analysis'],
    ['checkpoint_restored', {}, 'Checkpoint restored in Root Cause Analysis'],
    ['pipeline_completed', {}, 'Pipeline completed'],
    ['decision_overridden', {}, 'Decision overridden'],
    ['audit_recorded', { action: 'policy.update' }, 'policy.update'],
    ['audit_recorded', {}, 'Audit event'],
    ['subscription_created', {}, 'Subscription created'],
    ['baseline_created', {}, 'Baseline created'],
    ['model_registered', {}, 'Model version registered'],
    ['budget_limit_reached', {}, 'budget limit reached'],
  ])('%s with %j reads “%s”', (type, detail, words) => {
    feed(event(type, detail))
    expect(screen.getAllByText(words, { selector: 'p' })).toHaveLength(1)
  })

  it.each([['llm_called', 'LLM call in workflow'], ['cache_hit', 'Cache hit in workflow'], ['checkpoint_restored', 'Checkpoint restored in workflow'], ['stage_failed', 'Stage failed']])(
    '%s of no stage reads “%s”', (type, words) => {
      feed(event(type, {}, null))
      expect(screen.getByText(words, { selector: 'p' })).toBeInTheDocument()
    })

  it('names a stage of one test after the stage, and one it does not know after its own name', () => {
    feed(event('stage_completed', {}, 'root_cause_analysis:test-42'), event('stage_completed', {}, 'cost_guard:7'))
    expect(screen.getByText('Root Cause Analysis completed')).toBeInTheDocument()
    expect(screen.getByText('cost guard completed')).toBeInTheDocument()
  })

  it('shows the first three details as text, whatever they are', () => {
    feed(event('stage_completed', { tests: ['login', 'cart'], cached: false, model: null, cost: 3 }))
    const row = screen.getByText('Root Cause Analysis completed').closest('.rounded-xl') as HTMLElement
    expect(row).toHaveTextContent(/tests:\s*login, cart/)
    expect(row).toHaveTextContent(/cached:\s*false/)
    expect(row).toHaveTextContent(/model:\s*—/)
    expect(row).not.toHaveTextContent('cost')
  })

  it('says how many events there are, and that there are none yet', () => {
    feed()
    expect(screen.getByText('0 events')).toBeInTheDocument()
    expect(screen.getByText('No workflow events yet')).toBeInTheDocument()
  })

  // The Agent page passes the pipeline's log oldest first: the newest events, such as the stage that failed, come last.
  it('on a long run shows how it ended, or that there is more', () => {
    feed(...Array.from({ length: 29 }, () => event('tool_invoked', { tool: 'get_logs' })), event('stage_failed', {}, 'summary'))
    expect(screen.getByText('30 events')).toBeInTheDocument()
    expect(screen.queryByText('Summary failed') ?? screen.queryByText(/show (all|more)|24 of 30/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show all 30 events' }))
    expect(screen.getByText('Summary failed')).toBeInTheDocument()
    expect(screen.getAllByText('get_logs', { selector: 'p' })).toHaveLength(29)
    expect(screen.queryByRole('button', { name: /Show all/ })).not.toBeInTheDocument()
  })

  it('offers no more when all of them are shown', () => {
    feed(...Array.from({ length: 24 }, () => event('tool_invoked', { tool: 'get_logs' })))
    expect(screen.getAllByText('get_logs', { selector: 'p' })).toHaveLength(24)
    expect(screen.queryByRole('button', { name: /Show all/ })).not.toBeInTheDocument()
  })
})

describe('a stage', () => {
  const at = (seconds: number) => new Date(Date.UTC(2026, 7, 4, 10, 0, seconds)).toISOString()

  it.each<[string, string | null, string | null, string | null]>([
    ['59 seconds', at(0), at(59), '59s'],
    ['a minute or more', at(0), at(125), '2m 5s'],
    ['no time at all', at(0), at(0), '0s'],
    ['not finished', at(0), null, null],
    ['an end before its start', at(9), at(0), null],
    ['a time that is not one', 'soon', at(9), null],
  ])('that took %s', (_what, started_at, completed_at, shown) => {
    render(<WorkflowTimeline stages={[stage('summary', 'completed', { started_at, completed_at })]} />)
    const texts = [...document.querySelectorAll('.badge')].map((badge) => badge.textContent)
    expect(texts).toEqual(shown === null ? [] : [shown])
  })

  it('stands in the order of the work, or in the page’s own order; two of one rank keep theirs', () => {
    const stages = [stage('summary'), stage('zz', 'completed', { label: 'First of two' }), stage('yy', 'completed', { label: 'Second of two' }), stage('ingestion')]
    const { unmount } = render(<WorkflowTimeline stages={stages} />)
    expect(stageNames()).toEqual(['Ingestion', 'Summary', 'First of two', 'Second of two'])
    unmount()
    render(<WorkflowTimeline stageOrder={['yy', 'summary', 'zz', 'ingestion']} stages={stages} />)
    expect(stageNames()).toEqual(['Second of two', 'Summary', 'First of two', 'Ingestion'])
  })

  it('that failed is the one described until another is chosen', () => {
    render(<WorkflowTimeline showInspector stages={[
      stage('ingestion', 'completed', { result_data: { rows: 12, suites: ['Checkout', 'Login'], by: { ci: 'jenkins' } } }),
      stage('analysis', 'failed', { error: 'The model did not answer', skipped_reason: null, input_tokens: 40 }),
      stage('summary', 'skipped', { skipped_reason: 'Nothing failed' }),
    ]} />)
    const inspector = () => screen.getByText('Status').closest('.space-y-3') as HTMLElement
    expect(inspector()).toHaveTextContent('The model did not answer')
    expect(within(inspector()).getByText('40')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Ingestion/ }))
    expect(inspector()).not.toHaveTextContent('The model did not answer')
    expect(inspector()).toHaveTextContent('rows:12')
    expect(inspector()).toHaveTextContent('suites:Checkout, Login')
    expect(inspector()).toHaveTextContent('by:{"ci":"jenkins"}')

    fireEvent.click(screen.getByRole('button', { name: /^Summary/ }))
    expect(inspector()).toHaveTextContent('Skip reasonNothing failed')
  })

  it('is out of sight while the pipeline is collapsed', () => {
    render(<WorkflowTimeline stages={[stage('ingestion'), stage('summary')]} />)
    const toggle = screen.getByRole('button', { name: 'Collapse' })
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(toggle)
    expect(stageNames()).toEqual([])
    expect(screen.getByText('2 stages collapsed — expand to view the pipeline.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Expand' }))
    expect(stageNames()).toEqual(['Ingestion', 'Summary'])
  })
})
