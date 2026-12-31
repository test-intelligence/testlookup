/**
 * The steps of a test case, to read (TM-6 L2). Shared steps among them stand
 * in a frame with their name and the version the test case has.
 */
import { Link } from 'react-router-dom'
import type { SharedStepUse } from '@/types/test-library'
import type { TestStep } from '@/types/test-management'
import { versionText } from './sharedStepsModel'
import { blocksOf } from './stepsModel'

/** `link`: the name opens the shared steps. A run says only what it runs. */
export function SharedStepsLabel({ use, link = false }: { use: SharedStepUse; link?: boolean }) {
  const name = link && !use.removed
    ? <Link className="font-medium text-[var(--color-accent-ink)] hover:underline" to={`/test-management?tab=shared-steps&shared=${use.id}`}>{use.name}</Link>
    : <span className="font-medium text-[var(--color-text)]">{use.name}</span>
  return (
    <p className="m-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]" data-shared-label="">
      {name} · {versionText(use.version)}
      {link && use.removed && ' · deleted'}
      {link && !use.removed && use.current_version > use.version && ` · version ${use.current_version} is available`}
    </p>
  )
}

function StepCard({ step }: { step: TestStep }) {
  return (
    <div className="bg-[var(--color-bg-secondary)] rounded-lg p-3">
      <div className="flex items-start gap-3">
        <span className="text-xs text-[var(--color-text-muted)] w-5 flex-shrink-0 mt-0.5">#{step.step_number}</span>
        <div className="flex-1 grid grid-cols-2 gap-3 text-sm">
          <div>
            <span className="text-xs text-[var(--color-text-muted)] block mb-0.5">Action</span>
            <span className="whitespace-pre-wrap text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{step.action}</span>
          </div>
          <div>
            <span className="text-xs text-[var(--color-text-muted)] block mb-0.5">Expected</span>
            <span className="whitespace-pre-wrap text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{step.expected_result}</span>
          </div>
        </div>
      </div>
    </div>
  )
}

export default function CaseSteps({ steps, uses }: { steps: readonly TestStep[]; uses?: readonly SharedStepUse[] | null }) {
  return (
    <div className="space-y-2">
      {blocksOf(steps, uses).flatMap((block) => {
        const cards = block.steps.map((step) => <StepCard key={step.step_number} step={step} />)
        if (!block.shared) return cards
        return [
          <div key={`shared-${block.start}`} className="flex flex-col gap-2 rounded-lg border border-[var(--color-border)] p-2" data-shared-steps={block.shared.name}>
            <SharedStepsLabel use={block.shared} link />
            {cards}
          </div>,
        ]
      })}
    </div>
  )
}
