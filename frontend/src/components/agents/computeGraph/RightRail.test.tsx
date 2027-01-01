import { render, screen, fireEvent } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import RightRail from './RightRail'
import type { ComputeStage, ComputeEdgeEvent } from './types'

/**
 * Minimal ``ComputeStage`` fixture — only the fields ``StageBody`` reads carry
 * meaningful values; the rest are inert placeholders.
 */
function makeStage(overrides: Partial<ComputeStage> = {}): ComputeStage {
  return {
    id: 'rca',
    name: 'Root-cause analysis',
    desc: 'Explains the failure.',
    status: 'done',
    dur: '12s',
    metrics: {},
    glyph: 'bot',
    ...overrides,
  }
}

function makeEvent(kind: ComputeEdgeEvent['kind'], at: string): ComputeEdgeEvent {
  return { kind, stage: 'rca', at, what: `${kind} event` }
}

/**
 * The Activity-tab event icons must use the per-theme status tokens rather than
 * raw Tailwind palette classes — those bypass the light-theme legibility system.
 * completed → --status-passed, failed → --status-failed, retry → --status-broken.
 */
/**
 * Issue 998: the routing decision printed the engine as stored (`llm`, `ml`, `rules`, `heuristic`). Each branch
 * reads as the engine's one name, the stored key in its title, and two spellings of one engine are one row.
 */
describe('RightRail routing decision (issue 998)', () => {
  it('names the engine taken and the engines not taken, one row per engine', () => {
    const { container } = render(
      <RightRail
        selectedId="route_analysis_mode"
        stages={[makeStage()]}
        events={[]}
        decision={{
          id: 'route_analysis_mode', label: 'Analysis engine', shortLabel: 'engine', chosen: 'rules',
          alternatives: ['llm', 'ml', 'rules', 'heuristic'], at: '10:00:01.20', rationale: 'No model is connected.',
        }}
      />,
    )
    expect(screen.getByRole('heading', { name: 'Analysis engine' })).toBeTruthy()
    const names = Array.from(container.querySelectorAll('span[title]'), (el) => [el.getAttribute('title'), el.textContent])
    expect(names).toEqual([
      ['rules', 'Rules-Based'], ['rules', 'Rules-Based'], ['llm', 'LLM (AI Agent)'], ['ml', 'Machine Learning'],
    ])
    expect(container.textContent).not.toMatch(/heuristic|\bllm\b|\bml\b|not taken\s*rules/)
  })
})

describe('RightRail activity icons', () => {
  function renderActivity() {
    const stage = makeStage()
    const events: ComputeEdgeEvent[] = [
      makeEvent('completed', '00:00:01'),
      makeEvent('failed', '00:00:02'),
      makeEvent('started', '00:00:03'),
      makeEvent('retry', '00:00:04'),
    ]
    const { container } = render(
      <RightRail selectedId="rca" stages={[stage]} decision={null} events={events} />,
    )
    fireEvent.click(screen.getByRole('button', { name: /activity/i }))
    return container
  }

  it('renders event icons with per-theme status/accent tokens', () => {
    const container = renderActivity()
    expect(container.querySelector('[class*="var(--status-passed-ink)"]')).not.toBeNull()
    expect(container.querySelector('[class*="var(--status-failed-ink)"]')).not.toBeNull()
    expect(container.querySelector('[class*="var(--status-broken-ink)"]')).not.toBeNull()
    expect(container.querySelector('[class*="var(--color-accent)"]')).not.toBeNull()
  })

  it('leaves no raw Tailwind palette classes on the event icons', () => {
    const container = renderActivity()
    // These raw palette strings are assertion guards (proving the classes are
    // absent), not UI — scoped-exempt from the design-audit token rule.
    // eslint-disable-next-line no-restricted-syntax
    for (const raw of ['text-emerald-400', 'text-red-400', 'text-amber-400']) {
      expect(container.querySelector(`[class~="${raw}"]`)).toBeNull()
    }
  })
})
