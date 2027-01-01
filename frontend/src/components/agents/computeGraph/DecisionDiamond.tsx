/**
 * DecisionDiamond — 88×88 square rotated 45° to look like a diamond, used to
 * represent a runtime branch (e.g. ``route_analysis_mode``). The inner content
 * un-rotates so the eyebrow + key read horizontally.
 */
import { clsx } from 'clsx'
import { CHART_FONT } from '@/components/charts/tokens'
import type { ComputeDecision } from './types'
import { DECISION_SIZE, POS } from './layout'

interface DecisionDiamondProps {
  decision: ComputeDecision
  selected: boolean
  onSelect: () => void
}

export default function DecisionDiamond({ decision, selected, onSelect }: DecisionDiamondProps) {
  const pos = POS[decision.id]
  // The decision's short word fits the diamond; its whole label is in the rail.
  const compactKey = decision.shortLabel ?? decision.label
  return (
    <button
      type="button"
      onClick={onSelect}
      title={decision.rationale ?? undefined}
      className={clsx(
        'absolute focus:outline-none focus:ring-2 focus:ring-[var(--color-purple,var(--status-flaky))]/50',
      )}
      style={{
        left: pos.x,
        top: pos.y,
        width: DECISION_SIZE,
        height: DECISION_SIZE,
        transform: 'rotate(45deg)',
        background: selected
          ? 'color-mix(in srgb, var(--status-flaky) 18%, transparent)'
          : 'color-mix(in srgb, var(--status-flaky) 8%, transparent)',
        border: '1.5px solid var(--color-purple, var(--status-flaky))',
        borderRadius: 8,
        boxShadow: selected ? '0 0 0 3px var(--color-purple-soft, color-mix(in srgb, var(--status-flaky) 14%, transparent))' : undefined,
        cursor: 'pointer',
      }}
      aria-label={`Decision: ${decision.label}`}
    >
      {/* Un-rotate so eyebrow + key sit horizontally inside the diamond. */}
      <div
        className="w-full h-full flex flex-col items-center justify-center gap-0.5"
        style={{ transform: 'rotate(-45deg)' }}
      >
        <div
          className="uppercase"
          style={{
            fontSize: CHART_FONT.tick,
            letterSpacing: '0.12em',
            color: 'var(--color-purple, var(--status-flaky))',
            opacity: 0.8,
          }}
        >
          decide
        </div>
        <div
          title={decision.id}
          className="font-mono"
          style={{ fontSize: CHART_FONT.tick, color: 'var(--color-purple, var(--status-flaky))' }}
        >
          {compactKey}
        </div>
      </div>
    </button>
  )
}
