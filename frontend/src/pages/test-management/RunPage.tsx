/**
 * One test plan run (TM-5), in place of the Plans tab: what it is, how far it
 * is, and its test cases with the newest result of each. A test case opens
 * beside the list, where its result is recorded (`RunExecution`). The run's
 * report is its other view (`?view=report`).
 *
 * Every member reads. What changes the run is offered by the permission the
 * server asks for: `testplan.write` starts, edits, closes and adds test cases,
 * `testplan.execute` records results, `testplan.schedule` assigns and reopens.
 * A closed run takes no edit, no result and no assignment until it is
 * reopened, with a reason. The server says when test plan runs are off in the
 * run's project: a notification can lead to a project that is not the one
 * chosen in the top bar.
 */
import { Suspense, useId, useState, type ReactNode } from 'react'
import { clsx } from 'clsx'
import { ArrowLeft, Lock, LockOpen, Pencil, PlayCircle, Trash2, UserPlus } from 'lucide-react'
import toast from 'react-hot-toast'
import { useLocation } from 'react-router-dom'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { MasterDetail } from '@/components/ui/inPage/MasterDetail'
import { useDetailParam } from '@/components/ui/inPage/useDetailParam'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { refreshAfterPlanRunDelete, refreshPlanRuns, usePlanRun, usePlanRunItems } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { useProjectStore } from '@/store/projectStore'
import type { PlanRunItemStatus, TestPlanRunDetail } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import { lazyWithRetry } from '@/utils/lazyWithRetry'
import PlanRunForm from './PlanRunForm'
import RunAssignBar from './RunAssignBar'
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
  saysRunsAreOff,
  versionText,
} from './planRunsModel'
import { RunCountsBar, RunStateChip, RunStatusChip } from './runUi'

// The report brings the chart kit: read when it is opened.
const RunReport = lazyWithRetry(() => import('./RunReport'))

const PAGE = 50
const REPORT = 'report'
/** The run's second view, in the URL so a report can be shared. */
const REPORT_VIEW = { accept: (raw: string) => raw === REPORT }

/** Whose test cases the list shows: everyone's, mine, nobody's, or one person's (chosen in the report). */
type Whose = { id: '' | 'me' | 'none' } | { id: string; name: string }
const EVERYONE: Whose = { id: '' }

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
  /** Another run, of the ones started together with this one. */
  onOpenRun: (runId: string) => void
}

export default function RunPage({ runId, onBack, onOpenRun }: RunPageProps) {
  const { data: run, error, mutate } = usePlanRun(runId)
  const { can } = useMyPermissions(run?.project_id)
  const slot = useInlineSlot()
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState<PlanRunItemStatus | ''>('')
  const [search, setSearch] = useState('')
  const [asked, setAsked] = useState('')
  // My executions opens a run at one of its test cases.
  const asks = useLocation().state as { runItem?: { run: string; item: string } } | null
  const [openItem, setOpenItem] = useState<string | null>(asks?.runItem?.run === runId ? asks.runItem.item : null)
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const projects = useProjectStore((s) => s.projects)
  const [expanded, setExpanded] = useState(false)
  const [asking, setAsking] = useState<Asking | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const view = useDetailParam('view', REPORT_VIEW)
  const report = view.id === REPORT
  const [whose, setWhose] = useState<Whose>(EVERYONE)
  const [assigning, setAssigning] = useState(false)
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set())
  const items = usePlanRunItems(runId, {
    page, size: PAGE, status: status || undefined, search: asked || undefined, ...(whose.id ? { assigned_to: whose.id } : {}),
  })
  // A recorded result can take the last test case off the last page of a filter.
  if (items.data && items.data.pages > 0 && page > items.data.pages) setPage(items.data.pages)

  const back = (
    <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={() => slot.guard(() => onBack(run?.plan_id ?? null))}>
      <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All plans
    </button>
  )
  if (error && !run && saysRunsAreOff(error)) {
    return (
      <EmptyState
        icon={<PlayCircle className="h-10 w-10" />} title={RUNS_OFF_TITLE} description={RUNS_OFF_TEXT}
        action={<button type="button" className="btn-secondary" onClick={() => onBack(null)}>All plans</button>}
      />
    )
  }
  if (error && !run) return <div className="space-y-3">{back}<DataUnavailable error={error} onRetry={() => void mutate()} /></div>
  if (!run) return <div className="space-y-3">{back}<div className="flex justify-center py-12"><LoadingSpinner /></div></div>

  const open = run.state === 'open'
  // A notification can open a run of a project that is not the one in the top bar: then its project is named.
  const elsewhere = run.project_id === activeProjectId ? null : (projects ?? []).find((project) => project.id === run.project_id)?.name
  const canWrite = can('testplan.write')
  const rows = items.data?.items ?? []
  const at = rows.findIndex((row) => row.id === openItem)
  const show = (id: string | null) => { slot.close(); setOpenItem(id) }
  const filter = (patch: () => void) => { patch(); setPage(1) }
  const mayAssign = can('testplan.schedule') && open
  const ticking = assigning && mayAssign && !report
  const stopAssigning = () => { setAssigning(false); setTicked(new Set()) }
  /** Closed by someone else meanwhile: the assign bar goes, so what it said is said in a toast. */
  const refused = async (sentence: string) => {
    const now = await mutate()
    void refreshPlanRuns()
    if (now?.state !== 'closed') return
    stopAssigning()
    toast.error(sentence)
  }
  const tick = (ids: string[], on: boolean) => setTicked((before) => {
    const after = new Set(before)
    ids.forEach((id) => (on ? after.add(id) : after.delete(id)))
    return after
  })
  const allTicked = rows.length > 0 && rows.every((row) => ticked.has(row.id))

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
    stopAssigning()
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
              {elsewhere && ` Project: ${elsewhere}.`}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {mayAssign && !report && (
              <button type="button" className={headerButton} disabled={assigning} onClick={() => setAssigning(true)}>
                <UserPlus aria-hidden="true" className="h-3.5 w-3.5" /> Assign
              </button>
            )}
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
        <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3 lg:grid-cols-6">
          <Fact label="Environment">{run.environment_name ?? 'None'}</Fact>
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

      <div className="flex gap-1 border-b border-[var(--color-border)]" data-plan-run-views="">
        {([['cases', 'Test cases'], [REPORT, 'Report']] as const).map(([name, label]) => {
          const shown = (name === REPORT) === report
          return (
            <button
              key={name} type="button" aria-pressed={shown}
              onClick={() => { if (!shown) slot.guard(() => { show(null); if (name === REPORT) view.open(REPORT); else view.close() }) }}
              className={clsx(
                'px-3 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap',
                shown
                  ? 'border-[var(--color-accent)] text-[var(--color-text)]'
                  : 'border-transparent text-[var(--color-text-muted)] hover:text-[var(--color-text-secondary)]',
              )}
            >
              {label}
            </button>
          )
        })}
      </div>

      {report ? (
        <Suspense fallback={<div className="flex justify-center py-12"><LoadingSpinner /></div>}>
          <RunReport
            runId={run.id} onOpenRun={onOpenRun}
            onOpenCase={(id) => { show(id); view.close() }}
            onOpenPerson={(person) => { show(null); filter(() => { setStatus(''); setWhose(person) }); view.close() }}
          />
        </Suspense>
      ) : (
        <>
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
            <select
              className="input ml-auto w-auto max-w-56" aria-label="Assigned to" value={whose.id} data-plan-run-whose=""
              onChange={(e) => { const next = e.target.value; filter(() => setWhose({ id: next as '' | 'me' | 'none' })) }}
            >
              <option value="">Assigned to anyone</option>
              {can('testplan.execute') && <option value="me">Assigned to me</option>}
              <option value="none">Assigned to nobody</option>
              {'name' in whose && <option value={whose.id}>Assigned to {whose.name}</option>}
            </select>
            <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); filter(() => setAsked(search.trim())) }}>
              <input
                type="search" className="input w-64" aria-label="Search this run" placeholder="Search title or suite" maxLength={200} value={search}
                onChange={(e) => { setSearch(e.target.value); if (!e.target.value) filter(() => setAsked('')) }}
              />
              <button type="submit" className="btn-secondary btn-sm">Search</button>
            </form>
          </div>

          {ticking && (
            <RunAssignBar
              runId={run.id} chosen={ticked} total={run.counts.total} onClose={stopAssigning}
              onAssigned={() => setTicked(new Set())} onRefused={(sentence) => void refused(sentence)}
            />
          )}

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
                        {ticking && (
                          <Th className="w-8">
                            <input type="checkbox" aria-label="Tick every test case on this page" checked={allTicked} onChange={(e) => tick(rows.map((row) => row.id), e.target.checked)} />
                          </Th>
                        )}
                        <Th>Test case</Th>
                        {!narrow && <><Th className="min-w-[7.5rem]">Suite</Th><Th>Version</Th><Th>Assigned to</Th></>}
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
                          {ticking && (
                            <td className="td w-8" onClick={(e) => e.stopPropagation()}>
                              <input type="checkbox" aria-label={`Tick ${row.case_title}`} checked={ticked.has(row.id)} onChange={(e) => tick([row.id], e.target.checked)} />
                            </td>
                          )}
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
                              <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{row.assigned_to_name ?? '—'}</td>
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
        </>
      )}
    </div>
  )
}
