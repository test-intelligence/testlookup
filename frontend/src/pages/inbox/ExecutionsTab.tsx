/**
 * Inbox › My executions (TM-5 X5): the test cases of open test plan runs that
 * are assigned to the reader, the longest assigned first. The project chosen in
 * the top bar narrows the list; All Projects lists every project of the reader
 * and names it. The page offers the tab only where test plan runs are on.
 *
 * A row opens its run, and first switches to the run's project when another one
 * is active.
 */
import { useState } from 'react'
import { ClipboardCheck } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import { useMyExecutions } from '@/hooks/useMyExecutions'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import type { MyExecution } from '@/types/test-management'
import { fmtDateTime } from '@/pages/test-management/format'
import { RunStatusChip } from '@/pages/test-management/runUi'
import ChipFilter from './ChipFilter'
import { NOTHING_ASSIGNED, NOTHING_TO_RUN, runPath, whereText } from './executionsTabModel'

type Shown = 'to_do' | 'all'
const SHOWN = [{ id: 'to_do', label: 'To run' }, { id: 'all', label: 'All in open runs' }] as const

export default function ExecutionsTab() {
  const navigate = useNavigate()
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const projects = useProjectStore((s) => s.projects)
  const setActiveProject = useProjectStore((s) => s.setActiveProject)
  const projectId = activeProjectId && activeProjectId !== ALL_PROJECTS_ID ? activeProjectId : null
  const [shown, setShown] = useState<Shown>('to_do')
  const [page, setPage] = useState(1)
  const { data, error, isLoading, mutate } = useMyExecutions({ projectId, toDo: shown === 'to_do', page })
  // Recording the last result of a page takes the page away.
  if (data && data.pages > 0 && page > data.pages) setPage(data.pages)

  const open = (row: MyExecution) => {
    if (row.project_id !== activeProjectId) {
      const target = projects.find((project) => project.id === row.project_id)
      if (target) setActiveProject(target)
    }
    navigate(runPath(row.run_id), { state: { runItem: { run: row.run_id, item: row.run_item_id } } })
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <ChipFilter ariaLabel="Test cases shown" options={SHOWN} value={shown} onChange={(next) => { setShown(next); setPage(1) }} />
      </div>
      <section data-primary="" aria-label="My executions">
        {error && !data ? <DataUnavailable error={error} onRetry={() => void mutate()} />
          : isLoading && !data ? <div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>
            : !data || data.items.length === 0 ? (
              <EmptyState icon={<ClipboardCheck className="h-6 w-6" />} title={shown === 'to_do' ? NOTHING_TO_RUN : NOTHING_ASSIGNED} />
            ) : (
              <div className="card p-0">
                <Table density="dense" aria-label="Test cases assigned to me" data-my-executions="">
                  <thead>
                    <tr>
                      <Th>Test case</Th>
                      <Th>Test plan run</Th>
                      <Th>Environment</Th>
                      <Th>Status</Th>
                      <Th>Assigned</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((row) => (
                      <Tr key={row.run_item_id} className="cursor-pointer" onClick={() => open(row)}>
                        <Td className="max-w-md [overflow-wrap:anywhere]">
                          <button type="button" className="text-left font-medium text-[var(--color-text)] hover:underline" onClick={(e) => { e.stopPropagation(); open(row) }}>
                            {row.case_title}
                          </button>
                          {row.suite_name && <span className="block text-xs text-[var(--color-text-muted)]">{row.suite_name}</span>}
                        </Td>
                        <Td className="[overflow-wrap:anywhere]">
                          {row.plan_name}
                          <span className="block text-xs text-[var(--color-text-muted)]">{whereText(row, projectId === null)}</span>
                        </Td>
                        <Td className="[overflow-wrap:anywhere]">{row.environment_name ?? '—'}</Td>
                        <Td><RunStatusChip status={row.status} /></Td>
                        <Td className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">
                          {fmtDateTime(row.assigned_at ?? undefined)}
                          {row.assigned_by_name && <span className="block">by {row.assigned_by_name}</span>}
                        </Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
                <Pagination page={page} pages={data.pages} total={data.total} onChange={setPage} />
              </div>
            )}
      </section>
    </div>
  )
}
