/**
 * One test plan run (TM-5), in place of the Plans tab: what it is, how far it
 * is, and its test cases with the newest result of each. A test case opens
 * beside the list, where its result is recorded (`RunExecution`).
 *
 * Every member reads. What changes the run is offered by the permission the
 * server asks for: `testplan.write` starts, edits, closes and adds test cases,
 * `testplan.execute` records results, `testplan.schedule` reopens. A closed run
 * takes no edit and no result until it is reopened, with a reason. While test
 * plan runs are off, a run's address says so and asks the server nothing.
 */
import { useId, useState, type ReactNode } from 'react'
import { ArrowLeft, Lock, LockOpen, Pencil, PlayCircle, Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { MasterDetail } from '@/components/ui/inPage/MasterDetail'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useFeatureFlagStatus } from '@/hooks/useFeatureFlags'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { refreshAfterPlanRunDelete, refreshPlanRuns, usePlanRun, usePlanRunItems } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { PlanRunItemStatus, TestPlanRunDetail } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import PlanRunForm from './PlanRunForm'
import RunExecution from './RunExecution'
import { fmtDateTime } from './format'
import {
  ALL_RECORDED,
  ITEM_STATUSES,
  ITEM_STATUS_LABELS,
  REASON_MIN,
  RUNS_OFF_TEXT,
  RUNS_OFF_TITLE,
  count,
  leftText,
  originText,
  progressText,
  versionText,
} from './planRunsModel'
import { RunCountsBar, RunStateChip, RunStatusChip } from './runUi'

const PAGE = 50

function ReopenWithReason({ run, onDone }: { run: TestPlanRunDetail; onDone: () => void }) {
  const id = useId()
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function reopen() {
    setBusy(true)
    setRefusal(null)
    try {
      await testManagementService.reopenPlanRun(run.id, reason.trim())
      toast.success(`${run.name} is open again`)
      void refreshPlanRuns()
      onDone()
    } catch (error) {
      setRefusal(errorSentence(error, 'The run could not be reopened. Try again.'))
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3" data-plan-run-reopen="">
      <label htmlFor={id} className="block text-sm text-[var(--color-text)]">
        Reopen <strong className="[overflow-wrap:anywhere]">{run.name}</strong>? Results can be recorded in it again. Say why: the audit log keeps the reason.
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <input id={id} className="input min-w-0 flex-1" maxLength={500} value={reason} autoFocus placeholder="Reason" onChange={(e) => setReason(e.target.value)} />
        <button type="button" className="btn-secondary text-xs" onClick={onDone} disabled={busy}>Cancel</button>
        <button
          type="button" className="btn-primary inline-flex items-center gap-1.5 text-xs"
          disabled={busy || reason.trim().length < REASON_MIN} onClick={() => void reopen()}
        >
          {busy && <LoadingSpinner size="sm" />} Reopen run
        </button>
      </div>
      {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]">{refusal}</p>}
    </div>
  )
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-[var(--color-text-muted)]">{label}</dt>
      <dd className="m-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">{children}</dd>
    </div>
  )
}

const stamp = (at?: string | null, by?: string | null): string => `${fmtDateTime(at ?? undefined)}${by ? ` by ${by}` : ''}`

type Asking = 'close' | 'delete' | 'edit' | 'reopen'

interface RunPageProps {
  runId: string
  /** Back to the plans; the plan's id once the run was read. */
  onBack: (planId: string | null) => void
}

function RunView({ runId, onBack }: RunPageProps) {
  const { data: run, error, mutate } = usePlanRun(runId)
  const { can } = useMyPermissions(run?.project_id)
  const slot = useInlineSlot()
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState<PlanRunItemStatus | ''>('')
  const [search, setSearch] = useState('')
  const [asked, setAsked] = useState('')
  const [openItem, setOpenItem] = useState<string | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [asking, setAsking] = useState<Asking | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const items = usePlanRunItems(runId, { page, size: PAGE, status: status || undefined, search: asked || undefined })
  // A recorded result can take the last test case off the last page of a filter.
  if (items.data && items.data.pages > 0 && page > items.data.pages) setPage(items.data.pages)

  const back = (
    <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={() => slot.guard(() => onBack(run?.plan_id ?? null))}>
      <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All plans
    </button>
  )
  if (error && !run) return <div className="space-y-3">{back}<DataUnavailable error={error} onRetry={() => void mutate()} /></div>
  if (!run) return <div className="space-y-3">{back}<div className="flex justify-center py-12"><LoadingSpinner /></div></div>

  const open = run.state === 'open'
  const canWrite = can('testplan.write')
  const rows = items.data?.items ?? []
  const at = rows.findIndex((row) => row.id === openItem)
  const show = (id: string | null) => { slot.close(); setOpenItem(id) }
  const filter = (patch: () => void) => { patch(); setPage(1) }

  /** One write of the header, its refusal in the server's sentence. */
  async function act(key: string, send: () => Promise<unknown>, done: (answer: unknown) => void, failed: string) {
    setBusy(key)
    try {
      done(await send())
      setAsking(null)
    } catch (err) {
      toast.error(errorSentence(err, failed))
      void mutate()
    } finally {
      setBusy(null)
    }
  }
  const close = () => act('close', () => testManagementService.closePlanRun(run.id), () => {
    toast.success(`${run.name} closed`)
    show(null)
    void refreshPlanRuns()
  }, 'The run could not be closed. Try again.')
  const addCases = () => act('add', () => testManagementService.addNewCasesToPlanRun(run.id), (answer) => {
    toast.success(`${count((answer as { added: number }).added, 'test case')} added to ${run.name}`)
    void refreshPlanRuns()
  }, 'The test cases could not be added. Try again.')
  const remove = () => act('delete', () => testManagementService.deletePlanRun(run.id), () => {
    toast.success(`${run.name} deleted`)
    onBack(run.plan_id)
    void refreshAfterPlanRunDelete(run.id)
  }, 'The run could not be deleted. Try again.')

  const headerButton = 'btn-secondary flex items-center gap-1.5 text-xs'
  const narrow = openItem !== null && !expanded

  return (
    <div className="space-y-4" data-plan-run={run.id}>
      {back}
      <section className="card flex flex-col gap-4 p-4" aria-label={run.name}>
        <div className="flex flex-wrap items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="m-0 text-base font-semibold text-[var(--color-text)] [overflow-wrap:anywhere]">{run.name}</h2>
              <RunStateChip state={run.state} />
            </div>
            <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
              {run.current ? `The newest run of ${run.plan_name}: the plan shows its results.` : `An earlier run of ${run.plan_name}.`}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {canWrite && open && (
              <button type="button" className={headerButton} disabled={asking === 'edit'} onClick={() => setAsking('edit')}>
                <Pencil aria-hidden="true" className="h-3.5 w-3.5" /> Edit
              </button>
            )}
            {canWrite && open && (
              <button type="button" className={headerButton} disabled={asking === 'close'} onClick={() => slot.guard(() => setAsking('close'))}>
                <Lock aria-hidden="true" className="h-3.5 w-3.5" /> Close run
              </button>
            )}
            {can('testplan.schedule') && !open && (
              <button type="button" className={headerButton} disabled={asking === 'reopen'} onClick={() => setAsking('reopen')}>
                <LockOpen aria-hidden="true" className="h-3.5 w-3.5" /> Reopen
              </button>
            )}
            {canWrite && run.result_count === 0 && (
              <button type="button" className={headerButton} disabled={asking === 'delete'} onClick={() => setAsking('delete')}>
                <Trash2 aria-hidden="true" className="h-3.5 w-3.5" /> Delete
              </button>
            )}
          </div>
        </div>
        {asking === 'edit' && open && (
          <PlanRunForm projectId={run.project_id} planId={run.plan_id} run={run} onClose={() => setAsking(null)} onSaved={() => setAsking(null)} />
        )}
        {asking === 'close' && open && (
          <InlineConfirm
            message={<>Close <strong className="[overflow-wrap:anywhere]">{run.name}</strong>? {leftText(run.counts)} Its results cannot change after that, unless it is reopened.</>}
            confirmLabel="Close run" busy={busy === 'close'} onConfirm={() => void close()} onCancel={() => setAsking(null)} testId="plan-run-close"
          />
        )}
        {asking === 'delete' && (
          <InlineConfirm
            message={<>Delete <strong className="[overflow-wrap:anywhere]">{run.name}</strong>? Nothing was recorded in it. The plan and its test cases stay.</>}
            confirmLabel="Delete run" tone="danger" busy={busy === 'delete'} onConfirm={() => void remove()} onCancel={() => setAsking(null)} testId="plan-run-delete"
          />
        )}
        {asking === 'reopen' && !open && <ReopenWithReason run={run} onDone={() => setAsking(null)} />}
        <div>
          <RunCountsBar counts={run.counts} />
          <p className="m-0 mt-1.5 text-sm text-[var(--color-text)]" data-plan-run-progress="">{progressText(run.counts)}</p>
        </div>
        <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3 lg:grid-cols-5">
          <Fact label="Release">{run.release_name ?? 'None'}</Fact>
          <Fact label="Build">{run.build ?? 'None'}</Fact>
          <Fact label="Plan version">{run.plan_version ? `v${run.plan_version}` : 'Not recorded'}</Fact>
          <Fact label="Started">
            {stamp(run.created_at, run.created_by_name)}
            {originText(run) && <span className="block text-xs text-[var(--color-text-muted)]">{originText(run)}</span>}
          </Fact>
          <Fact label="Closed">{open ? 'Not yet' : stamp(run.closed_at, run.closed_by_name)}</Fact>
        </dl>
        {open && run.new_cases > 0 && (
          <div className="flex flex-wrap items-center gap-3 border-t border-[var(--color-border)] pt-3" data-plan-run-new-cases={run.new_cases}>
            <p className="m-0 min-w-0 flex-1 text-sm text-[var(--color-text-secondary)]">
              {count(run.new_cases, 'test case was', 'test cases were')} added to the plan after this run was started.
            </p>
            {canWrite && (
              <button type="button" className="btn-secondary btn-sm inline-flex items-center gap-1.5" disabled={busy !== null} onClick={() => void addCases()}>
                {busy === 'add' && <LoadingSpinner size="sm" />} Add to this run
              </button>
            )}
          </div>
        )}
      </section>

      <div className="flex flex-wrap items-center gap-2" data-plan-run-filters="">
        <button
          type="button" aria-pressed={status === ''} onClick={() => filter(() => setStatus(''))}
          className={status === '' ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm'}
        >
          All {formatNumber(run.counts.total)}
        </button>
        {ITEM_STATUSES.filter((name) => run.counts[name] > 0 || name === status).map((name) => (
          <button
            key={name} type="button" aria-pressed={status === name} data-plan-run-filter={name}
            className={status === name ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm'}
            onClick={() => filter(() => setStatus(name))}
          >
            {ITEM_STATUS_LABELS[name]} {formatNumber(run.counts[name])}
          </button>
        ))}
        <form className="ml-auto flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); filter(() => setAsked(search.trim())) }}>
          <input
            type="search" className="input w-64" aria-label="Search this run" placeholder="Search title or suite" maxLength={200} value={search}
            onChange={(e) => { setSearch(e.target.value); if (!e.target.value) filter(() => setAsked('')) }}
          />
          <button type="submit" className="btn-secondary btn-sm">Search</button>
        </form>
      </div>

      <MasterDetail
        expanded={expanded}
        detail={openItem ? (
          <RunExecution
            key={openItem} runId={run.id} itemId={openItem} canExecute={can('testplan.execute')} slot={slot} title={rows[at]?.case_title ?? 'Test case'}
            onClose={() => { setExpanded(false); show(null) }} onNext={show} expanded={expanded} onToggleExpand={() => setExpanded((value) => !value)}
            position={at >= 0 ? { index: at + 1, total: rows.length } : undefined}
            onStepBack={at > 0 ? () => show(rows[at - 1].id) : undefined}
            onStepForward={at >= 0 && at < rows.length - 1 ? () => show(rows[at + 1].id) : undefined}
          />
        ) : null}
        list={(
          <div className="card overflow-x-auto p-0">
            {items.error && !items.data ? (
              <DataUnavailable error={items.error} onRetry={() => void items.mutate()} />
            ) : !items.data ? (
              <div className="flex justify-center py-8"><LoadingSpinner /></div>
            ) : rows.length === 0 ? (
              <p className="m-0 py-8 text-center text-sm text-[var(--color-text-muted)]">{status === 'not_run' && !asked ? ALL_RECORDED : 'No test case matches.'}</p>
            ) : (
              <Table density="dense" data-plan-run-items="">
                <thead>
                  <tr>
                    <Th>Test case</Th>
                    {!narrow && <><Th>Suite</Th><Th>Version</Th></>}
                    <Th>Result</Th>
                    {!narrow && <><Th>Tester</Th><Th>Recorded</Th></>}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr
                      key={row.id} className="table-row cursor-pointer" data-plan-run-item={row.id} data-selected={row.id === openItem ? '' : undefined}
                      onClick={() => { if (row.id !== openItem) slot.guard(() => show(row.id)) }}
                    >
                      <td className="td max-w-md [overflow-wrap:anywhere]">
                        <button
                          type="button" className="text-left text-[var(--color-text)] hover:underline"
                          onClick={(e) => { e.stopPropagation(); if (row.id !== openItem) slot.guard(() => show(row.id)) }}
                        >
                          {row.case_title}
                        </button>
                        {!row.plan_item_id && <span className="block text-xs text-[var(--color-text-muted)]">Taken out of the plan since</span>}
                      </td>
                      {!narrow && (
                        <>
                          <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{row.suite_name || '—'}</td>
                          <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{versionText(row)}</td>
                        </>
                      )}
                      <td className="td whitespace-nowrap">
                        <RunStatusChip status={row.status} />
                        {!narrow && row.result_count > 1 && (
                          <span className="ml-2 text-xs text-[var(--color-text-muted)]">{count(row.result_count, 'result')}</span>
                        )}
                      </td>
                      {!narrow && (
                        <>
                          <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{row.executed_by_name ?? '—'}</td>
                          <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{fmtDateTime(row.executed_at ?? undefined)}</td>
                        </>
                      )}
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
            {items.data && <Pagination page={items.data.page} pages={items.data.pages} total={items.data.total} onChange={setPage} />}
          </div>
        )}
      />
    </div>
  )
}

export default function RunPage(props: RunPageProps) {
  const on = useFeatureFlagStatus('test_plan_runs')
  if (on === undefined) return <div className="flex justify-center py-12"><LoadingSpinner /></div>
  if (on) return <RunView {...props} />
  return (
    <EmptyState
      icon={<PlayCircle className="h-10 w-10" />} title={RUNS_OFF_TITLE} description={RUNS_OFF_TEXT}
      action={<button type="button" className="btn-secondary" onClick={() => props.onBack(null)}>All plans</button>}
    />
  )
}
