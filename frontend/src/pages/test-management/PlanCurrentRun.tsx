/**
 * Above a plan's test cases, with test plan runs on (TM-5): which run the
 * results below belong to, with a link to it. A closed run takes no more
 * results, so the line says what to do instead.
 */
import type { TestPlanRunList } from '@/types/test-management'

export const NO_RUN_YET = 'No run yet. The first result you record starts one.'

/** Whether the plan's own list takes results: not while its newest run is closed. */
export const planTakesResults = (runs: TestPlanRunList | undefined): boolean => runs?.items[0]?.state !== 'closed'

export default function PlanCurrentRun({ runs, canWrite, onOpen, onRuns }: {
  runs: TestPlanRunList
  canWrite: boolean
  onOpen: (runId: string) => void
  /** Show the plan's runs, where the next one is started. */
  onRuns: () => void
}) {
  const run = runs.items[0]
  const link = 'text-[var(--color-accent-ink)] hover:underline'
  return (
    <p className="m-0 min-w-0 flex-1 text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]" data-plan-current-run={run?.state ?? 'none'}>
      {!run ? (canWrite ? NO_RUN_YET : 'No run yet.') : (
        <>
          Results of <button type="button" className={`${link} font-medium`} onClick={() => onOpen(run.id)}>{run.name}</button>
          {run.state === 'closed' && (canWrite
            ? <>, which is closed. To record more, <button type="button" className={link} onClick={onRuns}>start a new run</button>.</>
            : ', which is closed.')}
          {run.state === 'open' && (canWrite ? '. Open it to record results step by step.' : '.')}
        </>
      )}
    </p>
  )
}
