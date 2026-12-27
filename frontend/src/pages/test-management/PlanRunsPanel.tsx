/**
 * The Runs view of a test plan (TM-5): its runs, newest first, with what was
 * recorded in each, and the form that starts the next one. The newest run is
 * the one the plan's own results and counts show. A run opens in the page
 * (`RunPage`, `?planRun=<id>`).
 */
import { useState } from 'react'
import { Play, PlayCircle } from 'lucide-react'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { usePlanRuns } from '@/hooks/useTestManagement'
import type { TestPlan } from '@/types/test-management'
import PlanRunForm from './PlanRunForm'
import { fmtDateTime } from './format'
import { RUNS_EMPTY_TEXT, RUNS_EMPTY_TITLE, RUNS_INTRO, RUNS_OLDER_RESULTS, originText, progressText } from './planRunsModel'
import { RunCountsBar, RunStateChip } from './runUi'

const PAGE = 20

interface PlanRunsPanelProps {
  plan: Pick<TestPlan, 'id' | 'project_id'>
  onOpen: (runId: string) => void
}

export default function PlanRunsPanel({ plan, onOpen }: PlanRunsPanelProps) {
  const { can } = useMyPermissions(plan.project_id)
  const [page, setPage] = useState(1)
  const [starting, setStarting] = useState(false)
  const { data, error, mutate } = usePlanRuns(plan.id, page, PAGE)

  if (error && !data) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!data) return <div className="flex justify-center py-8"><LoadingSpinner /></div>

  const start = can('testplan.write') && !starting ? (
    <button type="button" className="btn-primary btn-sm inline-flex items-center gap-1.5" onClick={() => setStarting(true)}>
      <Play aria-hidden="true" className="h-3.5 w-3.5" /> Start a run
    </button>
  ) : undefined
  const newest = page === 1 ? data.items[0] ?? null : null

  return (
    <div className="flex flex-col gap-3" data-plan-runs={plan.id}>
      {starting && (
        <PlanRunForm
          projectId={plan.project_id} planId={plan.id} before={newest} onClose={() => setStarting(false)}
          // Several were started: they are the first rows of this list.
          onSaved={(run, started = 1) => { setStarting(false); if (started === 1) onOpen(run.id) }}
        />
      )}
      {data.older_results && (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]" data-plan-runs-older="">{RUNS_OLDER_RESULTS}</p>
      )}
      {data.total === 0 ? (
        !starting && <EmptyState icon={<PlayCircle className="h-10 w-10" />} title={RUNS_EMPTY_TITLE} description={RUNS_EMPTY_TEXT} action={start} />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <p className="m-0 min-w-0 flex-1 text-xs text-[var(--color-text-muted)]">{RUNS_INTRO}</p>
            {/* The form names the run it follows, so it starts from the first page. */}
            {page === 1 && start}
          </div>
          <div className="overflow-x-auto">
            <Table density="dense">
              <thead>
                <tr><Th>Run</Th><Th>State</Th><Th>Environment</Th><Th>Release</Th><Th>Build</Th><Th>Results</Th><Th>Started</Th></tr>
              </thead>
              <tbody>
                {data.items.map((run) => (
                  <tr key={run.id} className="table-row cursor-pointer" data-plan-run-row={run.id} onClick={() => onOpen(run.id)}>
                    <td className="td max-w-xs [overflow-wrap:anywhere]">
                      <button
                        type="button" className="text-left font-medium text-[var(--color-text)] hover:underline"
                        onClick={(e) => { e.stopPropagation(); onOpen(run.id) }}
                      >
                        {run.name}
                      </button>
                      {run.current && <span className="ml-2 text-xs text-[var(--color-text-muted)]">shown in the plan</span>}
                      {originText(run) && <span className="block text-xs text-[var(--color-text-muted)]">{originText(run)}</span>}
                    </td>
                    <td className="td"><RunStateChip state={run.state} /></td>
                    <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{run.environment_name ?? '—'}</td>
                    <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{run.release_name ?? '—'}</td>
                    <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{run.build ?? '—'}</td>
                    <td className="td min-w-56">
                      <RunCountsBar counts={run.counts} />
                      <span className="mt-1 block text-xs text-[var(--color-text-secondary)]">{progressText(run.counts)}</span>
                    </td>
                    <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">
                      {fmtDateTime(run.created_at)}{run.created_by_name ? ` by ${run.created_by_name}` : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={data.page} pages={data.pages} total={data.total} onChange={(next) => { setPage(next); setStarting(false) }} />
          </div>
        </>
      )}
    </div>
  )
}
