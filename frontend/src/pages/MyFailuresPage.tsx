/**
 * Inbox (`/my-failures`, UX redesign P4 item 5, owner decision D4): what is
 * waiting on the reader, in tabs (`?tab=`):
 *
 *   Assigned to me (default) → the auto-assigned failures (migration 0080),
 *       from /api/v1/me/assigned-failures, polled every 30 s. Toolbar: the
 *       global `WindowPicker` (24h · 7d · 14d · 30d) and, for QA leads, the
 *       Mine/Team scope (`?scope=team` on the same endpoint). One table, the
 *       page's primary content (`data-primary`), two lines a row: test name
 *       over its error · failing step · assignment reason; suite; run number
 *       over its time and id; repeat count; age; Update status / Reassign.
 *       Row click → the backend-provided `navigation_url`. (The Status column
 *       and the static "Status: FAILED, BROKEN" chip are gone, §5.)
 *       Issue 994: a search box, a sort on Test Suite and Age, and a Show
 *       filter (`?view=triaged` lists the failures already triaged, each with
 *       its status, so one can be found again and changed or put back) — all
 *       three asked of the server. Each row has a checkbox: the bar above the
 *       table sets one status on every ticked row, after asking with the
 *       number of rows, through the single-row call a few at a time
 *       (`inbox/triageModel.ts`). Every change, a row's or a bulk one, then
 *       says how many rows changed and how many were refused, with Undo.
 *       "Defect created" opens the defect form with the failure filled in.
 *   My executions (TM-5 X5) → the test cases of open test plan runs that are
 *       assigned to the reader (`inbox/ExecutionsTab.tsx`); its count is what
 *       has no result yet. Offered only where test plan runs are on.
 *   Approvals → AI reports (the old `/reviews`, which redirects here),
 *       quarantine proposals and test-case approvals, filtered by source
 *       (`inbox/ApprovalsTab.tsx`). It needs one project; in All Projects
 *       mode it shows the project prompt. Its count is in the tab label.
 *   Activity (W21d ACT-02, every role) → what the reader did and what
 *       involves them across their projects (`inbox/ActivityTab.tsx`), read
 *       only while the tab is open; no count in the tab label.
 *   Insights (W23a FAIL-11, last) → the project's cross-run insights, the
 *       Overview card's rows in full (`inbox/InsightsTab.tsx`), read only while
 *       the tab is open; no count. One project only.
 *
 * Project scope is driven by the project store (ALL_PROJECTS_ID = "all").
 */
import { Suspense, useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { AlertTriangle, CheckSquare, Clock, ExternalLink, Inbox, Search, Undo2, UserCog, X } from 'lucide-react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import useSWR from 'swr'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import { InlineRowSection } from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot, type InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useSlotCloser } from '@/hooks/useSlotCloser'
import PageHeader from '@/components/ui/PageHeader'
import Tabs from '@/components/ui/Tabs'
import WindowPicker from '@/components/ui/WindowPicker'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import EmptyState from '@/components/ui/EmptyState'
import Pagination from '@/components/ui/Pagination'
import { Table, Td, Th, ThSort, Tr } from '@/components/ui/Table'
import { useTabParam } from '@/components/ui/useTabParam'
import { helpTopicParam } from '@/components/help/helpTopics'
import { formatRunWhen, shortAgo } from '@/utils/formatters'
import { lazyWithRetry } from '@/utils/lazyWithRetry'
import { runBuildLabel } from '@/utils/runOption'
import { SEVERITY_STYLE, severityLevel } from '@/components/ui/severity'
import { useMyFailures, useReassignOptions } from '@/hooks/useMyFailures'
import { useReleaseScope } from '@/hooks/useReleaseScope'
import { useProjectStore, ALL_PROJECTS_ID } from '@/store/projectStore'
import { snapToAllowed, useTimeWindowStore } from '@/store/timeWindowStore'
import { useAuthStore } from '@/store/authStore'
import { usePermissions } from '@/hooks/usePermissions'
import {
  myFailuresService,
  type ReassignmentOption,
} from '@/services/myFailuresService'
import { appMutate } from '@/utils/swrCacheMutate'
import type { MyFailureItem, TriageStatus } from '@/types/myFailures'
import type { SortDir } from '@/hooks/useTableSort'
import ActivityTab from './inbox/ActivityTab'
import ApprovalsTab, { ApprovalsCountBadge } from './inbox/ApprovalsTab'
import ChipFilter from './inbox/ChipFilter'
import { executionsSubtitle } from './inbox/executionsTabModel'
import InsightsTab from './inbox/InsightsTab'
import { useMyExecutions } from '@/hooks/useMyExecutions'
import { insightsSubtitle } from '@/components/insights/insightsModel'
import { serverReason } from '@/services/apiErrors'
import {
  BULK_CONCURRENCY, REOPEN_CHOICE, TRIAGE_CHOICES, bulkChoices, bulkQuestion, defectDraft, defectNote, reportParts,
  runLimited, sortParam, triageBefore, triageLabel,
  type InboxSortKey, type TriageBefore, type TriageReport,
} from './inbox/triageModel'

// Time-window chips. The backend allows 1-365; surface the most useful four
// (14d since WIN-01, so a fortnight picked on another page stays a fortnight).
const DAYS_OPTIONS = [1, 7, 14, 30] as const

// W23a FAIL-11: Insights is LAST, so the existing tabs keep their positions.
const INBOX_TABS = ['assigned', 'executions', 'approvals', 'activity', 'insights'] as const

// TM-5: the tab is offered to few, and brings the test plan run's own words.
const ExecutionsTab = lazyWithRetry(() => import('./inbox/ExecutionsTab'))
// Issue 994: the defect form is read only when a failure's status is set to "Defect created".
const DefectIntakeModal = lazyWithRetry(() => import('@/components/defects/DefectIntakeModal'))

// Which failures the list shows (`?view=`): the ones waiting for triage, or the ones already triaged.
const TRIAGE_VIEWS = ['pending', 'triaged'] as const

/** `value`, once it has stopped changing for `ms` (the search box: one request per pause, not per key). */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return settled
}

/** The three reads a triage change or a reassignment makes stale: the list, the sidebar badge, the other-projects line. */
function refreshInbox() {
  for (const name of ['my-failures', 'my-failures-count', 'my-failures-count-unscoped']) {
    void appMutate((key: unknown) => Array.isArray(key) && key[0] === name)
  }
}

const refusal = (error: unknown) => serverReason(error) || 'The server refused the change.'

function relativeAge(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime()
  if (Number.isNaN(ms) || ms < 0) return '—'
  const m = Math.floor(ms / 60_000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  const d = Math.floor(h / 24)
  return `${d}d ago`
}

/** The one severity map's dot (W29a UIX-07: P0 danger, P1 warning, P2 info,
 *  P3 neutral). `null` = severity not known: drawn as a hollow, muted ring. It
 *  used to fall through to the passed green, which read as "this failure is fine". */
function severityDot(severity: string | null | undefined): string | null {
  const level = severityLevel(severity)
  return level ? SEVERITY_STYLE[level].dot : null
}

export default function MyFailuresPage() {
  const navigate = useNavigate()
  const [chosenTab, setTab] = useTabParam(INBOX_TABS, 'assigned')
  const user = useAuthStore(s => s.user)
  const { isQaLead } = usePermissions()
  const project = useProjectStore(s => s.activeProject)
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const setActiveProject = useProjectStore(s => s.setActiveProject)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID
  // The Approvals queues belong to one project: their count is only asked for
  // (and only shown) while one is active.
  const singleProjectId = !isAllProjects && activeProjectId ? activeProjectId : null
  // TM-5 X5: whether test plan runs are on here, and how many test cases wait for the reader.
  const { data: executions } = useMyExecutions({ projectId: singleProjectId })
  const tab = chosenTab === 'executions' && executions?.enabled === false ? 'assigned' : chosenTab
  // The row form open in the table (W27 PAN-04): Reassign (`${id}:reassign`)
  // or Update status (`${id}:triage`), in a full-width row under its row,
  // one at a time; another row's form while this one has a choice typed in
  // asks first. Only QA_LEAD+ ever sees the button that opens Reassign; the
  // backend enforces the same contract independently — clients can't pivot it.
  const formSlot = useInlineSlot<string>()
  const closeForm = useSlotCloser(formSlot)

  // Time window comes from the shared user-level preference (the toolbar's
  // `WindowPicker` writes it), so a selection made on any other page
  // (Summary, Live, Coverage, …) follows the user here. Snapped to this
  // page's allowed set.
  const storedDays = useTimeWindowStore(s => s.days)
  const days = snapToAllowed(storedDays, DAYS_OPTIONS)
  const size = 25

  // Mine = caller's own assignments only (default).
  // Team = every unresolved failure on the project (QA_LEAD/ADMIN only).
  //
  // Background: failures are auto-assigned at ingest time to the suite
  // owner — or to the project's default-QA-Lead user when no explicit
  // owner exists (see backend/services/default_qa_lead_service). A
  // project admin viewing /my-failures would otherwise see almost
  // nothing because the synthetic QA-Lead user owns the bulk. The
  // toggle gives leads/admins a one-click view of the whole project's
  // open inbox without reassigning rows.
  //
  // Team is the DEFAULT for anyone allowed to see it: the synthetic QA-Lead
  // owns the bulk of auto-assignments, so "Mine" opened almost empty for a
  // real lead or admin and looked like the page was broken.
  //
  // `null` means "hasn't chosen yet" rather than defaulting the state itself.
  // `isQaLead` reads from the auth store, which reports VIEWER until `user`
  // hydrates — a useState initialiser would latch that early `false` and strand
  // a lead on "Mine" depending on load timing. Deriving the scope on every
  // render instead means the default follows the permission as soon as it
  // arrives, while still respecting an explicit click.
  const [scopeChoice, setScopeChoice] = useState<'mine' | 'team' | null>(null)
  const askedScope: 'mine' | 'team' = isQaLead ? (scopeChoice ?? 'team') : 'mine'

  // Issue 994: which failures are listed, the search (sent once typing pauses) and the header sort.
  const [view, setView] = useTabParam(TRIAGE_VIEWS, 'pending', 'view')
  const triaged = view === 'triaged'
  const [searchText, setSearchText] = useState('')
  const q = useDebounced(searchText.trim(), 300)
  const [sort, setSort] = useState<{ key: InboxSortKey | null; dir: SortDir }>({ key: null, dir: 'asc' })
  const sortValue = sortParam(sort.key, sort.dir)
  // First click: suites A to Z, the oldest failure first (the list already opens newest first);
  // second: the other way; third: back to the list's own order.
  const onSort = (key: string) =>
    setSort((current) => {
      const first: SortDir = key === 'age' ? 'desc' : 'asc'
      if (current.key !== key) return { key: key as InboxSortKey, dir: first }
      if (current.dir === first) return { key: current.key, dir: first === 'asc' ? 'desc' : 'asc' }
      return { key: null, dir: 'asc' }
    })

  // The page number belongs to one (project, window, scope, view, search, order): changing any of
  // them starts again at page 1. Derived rather than reset in an effect.
  const listKey = `${activeProjectId}:${days}:${askedScope}:${view}:${q}:${sortValue ?? ''}`
  const [paging, setPaging] = useState({ listKey, page: 1 })
  const page = paging.listKey === listKey ? paging.page : 1
  const setPage = (next: number) => setPaging({ listKey, page: next })

  const { data, isLoading, error } = useMyFailures(
    { days, page, size, scope: askedScope, q: q || undefined, triage: view, sort: sortValue },
    (answer) => {
      // The page asked for has emptied: show the page that is the last one now.
      if (page > Math.max(1, answer.pages)) setPage(Math.max(1, answer.pages))
    },
  )

  // The ticked rows. Only rows on the page count: a tick for a row that has left it is ignored.
  const [picked, setPicked] = useState<ReadonlySet<string>>(() => new Set())
  const rows = data?.items ?? []
  const selectedRows = rows.filter((item) => picked.has(item.id))
  const allSelected = rows.length > 0 && selectedRows.length === rows.length
  const togglePicked = (id: string, on: boolean) =>
    setPicked((current) => {
      const next = new Set(rows.filter((item) => current.has(item.id)).map((item) => item.id))
      if (on) next.add(id)
      else next.delete(id)
      return next
    })

  // The bulk change: the status to set, the question asked before anything is sent (with the rows as
  // they were when Apply was pressed), and the outcome of the last change, a row's or a bulk one.
  const statusChoices = bulkChoices(triaged)
  const [bulkChoice, setBulkChoice] = useState<TriageStatus>('REVIEWED_APPROVED')
  const bulkStatus = statusChoices.some((choice) => choice.value === bulkChoice) ? bulkChoice : statusChoices[0].value
  const [pendingBulk, setPendingBulk] = useState<{ status: TriageStatus; rows: TriageBefore[] } | null>(null)
  const [bulkBusy, setBulkBusy] = useState(false)
  const [report, setReport] = useState<TriageReport | null>(null)
  const [undoBusy, setUndoBusy] = useState(false)

  /** Send one status for each row, a few at a time, and sort the answers into changed and refused. */
  async function sendEach(list: TriageBefore[], body: (row: TriageBefore) => { status: TriageStatus; notes: string | null }) {
    const settled = await runLimited(list, BULK_CONCURRENCY, (row) => myFailuresService.updateTriageStatus(row.id, body(row)))
    return {
      done: settled.filter((result) => result.ok).map((result) => result.item),
      failed: settled.flatMap((result) =>
        result.ok ? [] : [{ id: result.item.id, testName: result.item.testName, reason: refusal(result.error) }]),
    }
  }

  async function applyBulk() {
    if (!pendingBulk) return
    const { status, rows: asked } = pendingBulk
    setBulkBusy(true)
    // A triaged row keeps its notes under its new status; going back to pending clears them (the server's rule).
    const outcome = await sendEach(asked, (row) => ({ status, notes: status === 'PENDING_REVIEW' ? null : row.notes }))
    setReport({ kind: 'set', to: status, ...outcome })
    // What was refused stays ticked, to try again or to open one by one.
    setPicked(new Set(outcome.failed.map((row) => row.id)))
    setPendingBulk(null)
    setBulkBusy(false)
    refreshInbox()
  }

  async function undoLast() {
    if (!report || report.kind !== 'set' || report.done.length === 0) return
    setUndoBusy(true)
    const outcome = await sendEach(report.done, (row) => ({ status: row.status, notes: row.notes }))
    setReport({ kind: 'undo', ...outcome })
    setUndoBusy(false)
    refreshInbox()
  }
  // The role in the project decides whose failures a lead reads there, and the
  // answer says which it was: asked for the team's and answered with `mine`,
  // the page is a personal inbox and offers no team scope.
  const canSeeTeam = isQaLead && !(askedScope === 'team' && data?.scope === 'mine')
  const effectiveScope: 'mine' | 'team' = canSeeTeam ? askedScope : 'mine'

  // D-37: the sidebar badge counts your failures in EVERY project; this list
  // counts one. Asked over this page's window (not the badge's fixed 30 days)
  // so the difference is only the other projects. Not under a release: the
  // list is then narrowed by release too, and the difference would mix both.
  const release = useReleaseScope()
  // Asked only where the line can show. At the server's default 30 days the
  // key is the sidebar badge's own, so SWR answers both from one request.
  const askElsewhere = Boolean(singleProjectId && effectiveScope === 'mine' && !release)
  const elsewhereUserId = user?.id ?? null
  const elsewhereDays = days === 30 ? undefined : days
  const { data: everywhere } = useSWR(
    askElsewhere && elsewhereUserId ? ['my-failures-count-unscoped', elsewhereUserId, elsewhereDays] : null,
    () => myFailuresService.count({ days: elsewhereDays }),
    { refreshInterval: REFRESH_INTERVALS.POLLING },
  )
  const elsewhere =
    askElsewhere && data && everywhere
      ? Math.max(0, everywhere.count - data.unresolved_total)
      : 0

  const scopeLabel = isAllProjects ? 'all your projects' : (project?.name ?? 'the selected project')
  const windowText = days === 1 ? 'the last 24 hours' : `the last ${days} days`

  const subtitle =
    tab === 'insights'
      ? insightsSubtitle(singleProjectId ? (project?.name ?? 'the selected project') : null)
      : tab === 'executions'
      ? executionsSubtitle(scopeLabel)
      : tab === 'activity'
      ? `What you did and what involves you (mentions, your test cases, defects assigned to you) across ${scopeLabel}.`
      : tab === 'approvals'
      ? singleProjectId
        ? `Run reports, quarantine proposals and test-case reviews waiting for a decision in ${project?.name ?? 'the selected project'}.`
        : 'Approvals belong to one project: pick it to see what is waiting for a decision.'
      : user
        ? effectiveScope === 'team'
          // The tab reads "Assigned to me" but opens on the team inbox for
          // leads, so the subtitle has to say whose failures these are.
          ? data?.scope === 'mixed'
            ? `Every unresolved failure in the projects you lead, and yours in the others, in ${windowText}. Updated every 30 seconds.`
            : `Every unresolved failure across ${scopeLabel} in ${windowText}. Updated every 30 seconds.`
          : `Failures assigned to you across ${scopeLabel} in ${windowText}. Updated every 30 seconds.`
        : 'Sign in to see your assigned failures.'

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Inbox"
        subtitle={subtitle}
        // Approvals open the AI-report review section of the reports topic.
        helpTopic={helpTopicParam(tab === 'approvals' ? '/reviews' : '/my-failures')}
        tabs={
          <Tabs
            ariaLabel="Inbox"
            value={tab}
            onChange={setTab}
            items={[
              // Named for the list it counts. In the team scope (a lead's
              // default) it read "Assigned to me 62" while none were: the
              // count was the team's, and the sidebar badge said 0 (browser
              // E2E pass, 2026-10-08).
              { id: 'assigned', label: effectiveScope === 'team' ? 'Team failures' : 'Assigned to me', count: data?.unresolved_total },
              ...(executions?.enabled || tab === 'executions'
                ? [{ id: 'executions' as const, label: 'My executions', count: executions?.to_do }]
                : []),
              {
                id: 'approvals',
                label: 'Approvals',
                badge: singleProjectId ? (
                  <ApprovalsCountBadge projectId={singleProjectId} active={tab === 'approvals'} />
                ) : undefined,
              },
              // W21d ACT-02: no count — its read happens only while it is open.
              { id: 'activity', label: 'Activity' },
              // W23a FAIL-11: no count either — its read happens only while it is open.
              { id: 'insights', label: 'Insights' },
            ]}
          />
        }
      />

      {tab === 'executions' ? (
        <Suspense fallback={<div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>}><ExecutionsTab /></Suspense>
      ) : tab === 'approvals' ? (
        <ApprovalsTab />
      ) : tab === 'activity' ? (
        <ActivityTab daysOptions={DAYS_OPTIONS} />
      ) : tab === 'insights' ? (
        <InsightsTab />
      ) : (
        <>
          {/* Toolbar: one row */}
          <div className="flex items-center gap-3 flex-wrap">
            <WindowPicker options={DAYS_OPTIONS} />
            {canSeeTeam && (
              <>
                <span className="w-px h-4" style={{ background: 'var(--color-border)' }} aria-hidden />
                <ChipFilter
                  label="Scope"
                  value={effectiveScope}
                  onChange={setScopeChoice}
                  optionClassName="capitalize"
                  options={[
                    { id: 'mine', label: 'mine', title: 'Only failures assigned to you' },
                    { id: 'team', label: 'team', title: 'Every unresolved failure in the projects you lead' },
                  ]}
                />
              </>
            )}
            <span className="w-px h-4" style={{ background: 'var(--color-border)' }} aria-hidden />
            <ChipFilter
              label="Show"
              value={view}
              onChange={setView}
              options={[
                { id: 'pending', label: 'Pending review', title: 'Failures waiting for triage' },
                { id: 'triaged', label: 'Triaged', title: 'Failures that already have a triage status, the most recently triaged first' },
              ]}
            />
            <label className="relative inline-flex items-center">
              <Search className="pointer-events-none absolute left-2 h-3.5 w-3.5 text-[var(--color-text-faint)]" aria-hidden />
              <input
                type="search"
                aria-label="Search failures"
                value={searchText}
                onChange={(event) => setSearchText(event.target.value.slice(0, 100))}
                placeholder="Search test, suite or error"
                className="w-56 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] py-1 pl-7 pr-2 text-sm text-[var(--color-text)] placeholder:text-[var(--color-text-faint)] focus:border-[var(--color-accent)] focus:outline-none"
              />
            </label>
            {data?.unresolved_total !== undefined && (
              <span className="ml-auto text-xs text-[var(--color-text-muted)]">
                {data.unresolved_total === 0
                  ? (effectiveScope === 'team' ? 'Nothing unresolved' : 'Nothing assigned')
                  : <><strong className="text-[var(--color-text)] tabular-nums">{data.unresolved_total}</strong> {effectiveScope === 'team' ? 'unresolved' : 'assigned'}</>}
              </span>
            )}
          </div>

          {elsewhere > 0 && (
            <button
              type="button"
              data-testid="inbox-elsewhere"
              onClick={() => setActiveProject(null)}
              className="text-xs text-[var(--color-accent-ink)] hover:underline"
              title="Show your failures from every project"
            >
              {elsewhere} more in other projects
            </button>
          )}

          {/* Body: the page's primary content */}
          <section data-primary="" aria-label="Assigned failures" className="space-y-3">
            {report && (
              <TriageReportBar
                report={report}
                busy={undoBusy}
                onUndo={() => void undoLast()}
                onShowTriaged={!triaged && report.kind === 'set' && report.to !== 'PENDING_REVIEW' ? () => setView('triaged') : undefined}
                onDismiss={() => setReport(null)}
              />
            )}
            {pendingBulk ? (
              <InlineConfirm
                message={bulkQuestion(pendingBulk.rows.length, pendingBulk.status, triaged)}
                confirmLabel={`Update ${pendingBulk.rows.length} ${pendingBulk.rows.length === 1 ? 'failure' : 'failures'}`}
                busy={bulkBusy}
                onConfirm={() => void applyBulk()}
                onCancel={() => setPendingBulk(null)}
                testId="inbox-bulk-confirm"
              />
            ) : selectedRows.length > 0 ? (
              <div
                role="group"
                aria-label="Selected failures"
                data-testid="inbox-bulk-bar"
                className="flex flex-wrap items-center gap-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)]"
              >
                <span><strong className="tabular-nums">{selectedRows.length}</strong> selected</span>
                <label htmlFor="inbox-bulk-status" className="text-xs text-[var(--color-text-muted)]">Set status to</label>
                <select
                  id="inbox-bulk-status"
                  value={bulkStatus}
                  onChange={(event) => setBulkChoice(event.target.value as TriageStatus)}
                  className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-2 py-1 text-xs text-[var(--color-text)] focus:border-[var(--color-accent)] focus:outline-none"
                >
                  {statusChoices.map((choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
                </select>
                <button
                  type="button"
                  className="btn-primary btn-sm"
                  onClick={() => setPendingBulk({ status: bulkStatus, rows: selectedRows.map(triageBefore) })}
                >
                  Apply
                </button>
                <button type="button" className="btn-secondary text-xs" onClick={() => setPicked(new Set())}>Clear selection</button>
                <span className="basis-full text-2xs text-[var(--color-text-muted)]">
                  &quot;Defect created&quot; is set from a failure&apos;s own Update status: it opens the defect form.
                </span>
              </div>
            ) : null}
            {isLoading && !data ? (
              <div className="flex items-center justify-center py-16"><LoadingSpinner size="lg" /></div>
            ) : error ? (
              <div className="flex items-center gap-2 text-sm text-[var(--status-broken-ink)] bg-[var(--status-broken-bg)]/20 border border-[var(--status-broken-bd)]/30 rounded px-3 py-3">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                Couldn’t load your failures. The inbox will retry automatically.
              </div>
            ) : data && data.items.length === 0 && (q || triaged) ? (
              // A search or the Triaged list with nothing in it is not "caught up": say what was asked.
              <EmptyState
                title={q ? `No failures match "${q}"` : 'No triaged failures'}
                description={
                  q
                    ? `Nothing ${triaged ? 'triaged' : 'waiting for triage'} in ${windowText} has "${q}" in its test, suite or error. Clear the search to see the whole list.`
                    : `No failure from ${windowText} has a triage status yet. A failure shows here once its status is set.`
                }
                icon={<Inbox className="h-6 w-6" />}
              />
            ) : !data || data.items.length === 0 ? (
              <EmptyState
                title={effectiveScope === 'team' ? 'No open team failures' : 'You’re caught up'}
                description={
                  effectiveScope === 'team'
                    ? `No unresolved failures across ${scopeLabel} in the last ${
                        days === 1 ? '24 hours' : `${days} days`
                      }. New failures land here as soon as runs are ingested.`
                    : `No failed or broken tests assigned to you in the last ${
                        days === 1 ? '24 hours' : `${days} days`
                      }. New failures land here automatically when a test run is ingested.`
                }
                icon={<Inbox className="h-6 w-6" />}
              />
            ) : (
              <div className="rounded-xl border border-[var(--color-border)] overflow-hidden">
                {/* The ONE table at `dense` density (W29b UIX-06): 4 px less side padding per cell and a 4 px
                    shorter header than before; a two-line row stays under 56 px (fold-inbox). The header row's
                    sunken surface is the `.th` cells'. */}
                <Table density="dense" aria-label="Assigned failures">
                  <thead>
                    <tr>
                      {/* The row's tick and its severity dot share the first column (still seven columns). */}
                      <Th className="w-2 whitespace-nowrap">
                        <input
                          type="checkbox"
                          aria-label="Select all failures on this page"
                          checked={allSelected}
                          ref={(box) => { if (box) box.indeterminate = selectedRows.length > 0 && !allSelected }}
                          onChange={(event) => setPicked(event.target.checked ? new Set(rows.map((item) => item.id)) : new Set())}
                          className="h-3.5 w-3.5 align-middle"
                        />
                      </Th>
                      <Th className="whitespace-nowrap">Test</Th>
                      <ThSort label="Test Suite" sortKey="suite" currentKey={sort.key} dir={sort.dir} onSort={onSort} className="whitespace-nowrap" />
                      <Th className="whitespace-nowrap">Run</Th>
                      <Th
                        numeric
                        className="whitespace-nowrap"
                        title={`Failures of this test in the last ${days === 1 ? '24 hours' : `${days} days`}`}
                      >
                        Failures
                      </Th>
                      <ThSort
                        label="Age"
                        sortKey="age"
                        currentKey={sort.key}
                        dir={sort.dir}
                        onSort={onSort}
                        className="whitespace-nowrap"
                        title="How long ago the failure happened"
                      />
                      {triaged && <Th className="whitespace-nowrap">Status</Th>}
                      <Th className="w-4 whitespace-nowrap">{/* open */}</Th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--color-border)]">
                    {data.items.map(item => {
                      const triageKey = `${item.id}:triage`
                      const reassignKey = `${item.id}:reassign`
                      return (
                        <FailureRow
                          key={item.id}
                          item={item}
                          windowDays={days}
                          canReassign={isQaLead}
                          triaged={triaged}
                          selected={picked.has(item.id)}
                          onSelect={(on) => togglePicked(item.id, on)}
                          onOpen={() => navigate(item.navigation_url)}
                          onReassign={() => formSlot.open(reassignKey)}
                          onTriage={() => formSlot.open(triageKey)}
                          below={
                            formSlot.openKey === triageKey ? (
                              <TriageStatusModal
                                failure={item}
                                slot={formSlot}
                                triaged={triaged}
                                onClose={() => closeForm(triageKey)}
                                onUpdated={(outcome) => {
                                  closeForm(triageKey)
                                  // The bar above the table says what changed and offers Undo.
                                  setReport(outcome)
                                  // Any non-PENDING_REVIEW status drops the row off the
                                  // inbox — refetch so the count + page reflect that.
                                  refreshInbox()
                                }}
                              />
                            ) : formSlot.openKey === reassignKey ? (
                              <ReassignModal
                                failure={item}
                                slot={formSlot}
                                onClose={() => closeForm(reassignKey)}
                                onReassigned={() => {
                                  closeForm(reassignKey)
                                  // The reassigned row no longer belongs to the caller's
                                  // inbox — refetch instead of relying on optimistic
                                  // splice, since `failure_count` and pagination would
                                  // otherwise drift.
                                  refreshInbox()
                                }}
                              />
                            ) : null
                          }
                        />
                      )
                    })}
                  </tbody>
                </Table>
              </div>
            )}

            {data && data.pages > 1 && (
              <Pagination page={page} pages={data.pages} total={data.total} onChange={setPage} />
            )}
          </section>
        </>
      )}
    </div>
  )
}

function FailureRow({
  item,
  windowDays,
  canReassign,
  triaged,
  selected,
  onSelect,
  onOpen,
  onReassign,
  onTriage,
  below,
}: {
  item: MyFailureItem
  windowDays: number
  canReassign: boolean
  /** The Triaged list: the row also says its status, its notes and when it was set. */
  triaged: boolean
  selected: boolean
  onSelect: (on: boolean) => void
  onOpen: () => void
  onReassign: () => void
  onTriage: () => void
  /** W27 PAN-04: this row's open form (Reassign / Update status), in a full-width row under it. */
  below?: ReactNode
}) {
  const dot = severityDot(item.severity)
  const count = item.failure_count ?? 1
  // D-38: the count is every failure of this test in the window, whoever holds
  // it, so the lead and the assignee read the same number.
  const windowLabel = windowDays === 1 ? '24 hours' : `${windowDays} days`
  // Visual emphasis scales with repetition — a single failure stays neutral,
  // 2-4 is amber, 5+ is red so repeat offenders pop without screen-real-estate cost.
  // The count's words on its tint read the hue's -ink (>= 4.5:1 in every theme, W29a UIX-03).
  const countTone =
    count >= 5
      ? 'bg-[var(--status-failed-bg)]/40 text-[var(--status-failed-ink)]'
      : count >= 2
      ? 'bg-[var(--status-broken-bg)]/30 text-[var(--status-broken-ink)]'
      : 'bg-[var(--color-bg-hover)] text-[var(--color-text-secondary)]'
  // The second line: what failed, where, and why it is the reader's. Each
  // part keeps its own element (and the whole line its title) so a long
  // error cuts off at the cell's edge instead of growing the row.
  const detail = [
    item.error_message,
    item.last_failure_step ? `failed at: ${item.last_failure_step}` : null,
    item.assignment_reason,
  ].filter(Boolean).join(' · ')
  const when = formatRunWhen(item.created_at)
  return (
    <>
    {/* The rows' lines are the body's `divide-y` (none under the last row, inside the box's own edge). */}
    <Tr onClick={onOpen} className="border-b-0">
      <Td className="whitespace-nowrap">
        <input
          type="checkbox"
          aria-label={`Select ${item.test_name}`}
          checked={selected}
          // The row's own click opens the test: a tick must not.
          onClick={(event) => event.stopPropagation()}
          onChange={(event) => onSelect(event.target.checked)}
          className="mr-2 h-3.5 w-3.5 align-middle"
        />
        <span
          data-testid="severity-dot"
          data-severity={dot ? (item.severity || '').toLowerCase() : 'unknown'}
          className="inline-block h-2 w-2 rounded-full align-middle"
          style={dot
            ? { background: dot }
            : { background: 'transparent', border: '1px solid var(--color-text-faint)' }}
          title={dot ? `Severity: ${item.severity}` : 'Severity unknown'}
          aria-hidden
        />
      </Td>
      {/* The Test cell takes the room the other columns leave (`w-full`) and
          never asks for more (`max-w-0`), so its two lines cut off at the
          cell's edge. With a fixed 460 px cap the table was 1,168 px wide in a
          1,134 px card at 1440 (974 at 1280): the card's `overflow-hidden`
          cut off the row actions (P6 fold budget, `fold-budget.spec.ts`). */}
      <Td className="w-full max-w-0" data-col="test">
        {/* A real link with a hover style, so the row reads as something that opens (issue 1000). The
            whole row still opens the same address; the link's own click must not open it twice. */}
        <Link
          to={item.navigation_url}
          onClick={(event) => event.stopPropagation()}
          className="block truncate font-medium text-[var(--color-text)] hover:underline"
          title={item.test_name}
        >
          {item.test_name}
        </Link>
        {detail && (
          <div className="text-2xs text-[var(--color-text-muted)] truncate" title={detail} data-row-detail="">
            {item.error_message && <span className="font-mono">{item.error_message}</span>}
            {item.last_failure_step && (
              <span className="text-[var(--color-text-faint)]">
                {item.error_message ? ' · ' : ''}failed at:{' '}
                <span className="font-mono text-[var(--color-text-muted)]">{item.last_failure_step}</span>
              </span>
            )}
            {item.assignment_reason && (
              <span className="text-[var(--color-text-faint)]">
                {item.error_message || item.last_failure_step ? ' · ' : ''}
                <span className="text-[var(--color-text-muted)]">{item.assignment_reason}</span>
              </span>
            )}
          </div>
        )}
      </Td>
      <Td className="text-xs align-middle">
        {item.suite_name ? (
          <span className="truncate max-w-[200px] inline-block align-middle" title={item.suite_name}>{item.suite_name}</span>
        ) : (
          <span className="text-[var(--color-text-faint)]">—</span>
        )}
      </Td>
      <Td className="font-mono text-xs whitespace-nowrap">
        {/* Project name is omitted because the user selects it in the global
            project dropdown — surfacing it again per-row is redundant. D-67:
            the run is named by its build label (`runBuildLabel`, as on /runs),
            with the per-(project, suite) "Run #N" muted beside it (it repeats
            in every suite). Under it, on the same line: when the run was
            generated (S-E-3: the run id is the line's tooltip, never printed). */}
        {item.build_number || item.run_seq != null ? (
          <>
            {item.build_number && (
              <span className="text-[var(--color-text)]" data-run-build-label="">{runBuildLabel({ build_number: item.build_number })}</span>
            )}
            {item.run_seq != null && (
              <span className={item.build_number ? 'ml-1.5 text-[var(--color-text-muted)]' : 'text-[var(--color-text)]'}>Run #{item.run_seq}</span>
            )}
          </>
        ) : (
          <span className="text-[var(--color-text-faint)]">—</span>
        )}
        {when && (
          <div className="text-2xs text-[var(--color-text-faint)] tabular-nums" title={item.test_run_id || undefined}>
            <span>{when}</span>
          </div>
        )}
      </Td>
      <Td numeric>
        <span
          className={clsx('inline-flex items-center gap-1 px-2 py-0.5 rounded text-2xs font-medium tabular-nums', countTone)}
          title={`Failed ${count} time${count === 1 ? '' : 's'} in the last ${windowLabel}`}
        >
          × {count}
        </span>
      </Td>
      <Td className="text-[var(--color-text-muted)] text-xs whitespace-nowrap">
        <span className="inline-flex items-center gap-1">
          <Clock className="h-3 w-3" />
          {relativeAge(item.created_at)}
        </span>
      </Td>
      {triaged && (
        <Td className="text-xs" data-col="triage-status">
          <div className="whitespace-nowrap text-[var(--color-text)]">{triageLabel(item.triage_status)}</div>
          {(item.triage_updated_at || item.triage_notes) && (
            <div className="max-w-[220px] truncate text-2xs text-[var(--color-text-muted)]" title={item.triage_notes || undefined}>
              {[item.triage_updated_at ? shortAgo(item.triage_updated_at) : null, item.triage_notes].filter(Boolean).join(' · ')}
            </div>
          )}
        </Td>
      )}
      <Td className="text-right whitespace-nowrap">
        {/* Triage-status button — visible to anyone (the row is in their
            inbox, so they ARE the assignee). The backend independently
            enforces the assignee-or-manager rule. */}
        <button
          type="button"
          onClick={e => { e.stopPropagation(); onTriage() }}
          className="inline-flex items-center gap-1 text-2xs px-1.5 py-0.5 mr-1.5 rounded border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
          title={triaged ? 'Change the status, or put the failure back to pending review' : 'Update triage status (drops the row off your inbox)'}
        >
          <CheckSquare className="h-3 w-3" /> Update status
        </button>
        {canReassign && (
          <button
            type="button"
            // ``stopPropagation`` so the row's ``onOpen`` (which navigates
            // to the test-detail page) doesn't fire from the same click.
            onClick={e => { e.stopPropagation(); onReassign() }}
            className="inline-flex items-center gap-1 text-2xs px-1.5 py-0.5 mr-1.5 rounded border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
            title="Reassign to the suite owner or a QA Engineer"
          >
            <UserCog className="h-3 w-3" /> Reassign
          </button>
        )}
        <ExternalLink className="h-3.5 w-3.5 text-[var(--color-text-faint)] inline-block" />
      </Td>
    </Tr>
    {/* Across every column (seven; eight with the Triaged list's Status); its content can never widen the table (InlineRowSection). */}
    {below ? <InlineRowSection colSpan={triaged ? 8 : 7}>{below}</InlineRowSection> : null}
    </>
  )
}


/**
 * Reassign a failure (QA lead): a form IN THE PAGE (W27 PAN-04), under the
 * failure's row, named by its heading "Reassign failure". The options are
 * read only while it is open.
 */
function ReassignModal({
  failure,
  onClose,
  onReassigned,
  slot,
}: {
  failure: MyFailureItem
  onClose: () => void
  onReassigned: () => void
  /** The table's slot: one row form open; a changed choice asks before it is replaced. */
  slot?: InlineSlot
}) {
  // SWR owns the fetch/loading/error state declaratively — this was a
  // load-on-mount useEffect driving three setState calls (set-state-in-effect).
  // Keyed on the failure id, so reopening the modal for a different row
  // re-fetches exactly as the old `[failure.id]` dependency did.
  const { data, error: loadError, isLoading: loading } =
    useReassignOptions(failure.id)
  const options = data ?? null
  const error = loadError
    ? (serverReason(loadError) || 'Could not load reassignment options.')
    : null

  // Default selection: suite owner if present, otherwise the first QA
  // Engineer. Empty string when neither exists — the submit button stays
  // disabled in that case so the user can't fire an empty PUT. Derived during
  // render (no setState-on-load) with an explicit pick taking precedence, so
  // the picker behaves exactly as before without driving state from an effect.
  const defaultUserId = options
    ? (options.suite_owner?.user_id ?? options.qa_engineers[0]?.user_id ?? '')
    : ''
  const [picked, setPicked] = useState('')
  const selectedUserId = picked || defaultUserId

  const [submitting, setSubmitting] = useState(false)

  async function handleSubmit() {
    if (!selectedUserId) return
    setSubmitting(true)
    try {
      await myFailuresService.reassign(failure.id, selectedUserId)
      toast.success('Failure reassigned')
      onReassigned()
    } catch (err: unknown) {
      const detail = serverReason(err)
      toast.error(detail || 'Failed to reassign')
    } finally {
      setSubmitting(false)
    }
  }

  // Combined list for rendering — suite owner labelled, engineers grouped.
  // Capture suite_owner once so the onSelect closure narrows it to non-null
  // without a non-null assertion.
  const suiteOwner = options?.suite_owner
  const hasAny = options
    ? Boolean(suiteOwner) || options.qa_engineers.length > 0
    : false

  return (
    <InlineFormSection
      title="Reassign failure"
      description={
        <>
          <p className="text-xs text-[var(--color-text-muted)] m-0 truncate">{failure.test_name}</p>
          {failure.suite_name && (
            <p className="text-2xs text-[var(--color-text-faint)] mt-0.5 mb-0 truncate">
              Suite: {failure.suite_name}
            </p>
          )}
        </>
      }
      onClose={onClose}
      slot={slot}
      busy={submitting}
      footer={!loading && !error && hasAny ? (
        <>
          <button
            type="button"
            onClick={onClose}
            className="text-xs px-3 py-1.5 rounded border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            disabled={submitting || !selectedUserId}
            className="btn-primary btn-sm flex items-center gap-1.5"
          >
            {submitting && <LoadingSpinner size="sm" />}
            {submitting ? 'Reassigning…' : 'Reassign'}
          </button>
        </>
      ) : undefined}
    >
      <div className="max-w-md">
        {loading ? (
          <div className="py-8 flex justify-center"><LoadingSpinner /></div>
        ) : error ? (
          <div className="text-xs text-[var(--status-broken-ink)] bg-[var(--status-broken-bg)]/20 border border-[var(--status-broken-bd)]/30 rounded px-3 py-2">
            {error}
          </div>
        ) : !hasAny ? (
          <div className="text-xs text-[var(--color-text-muted)] bg-[var(--color-bg-secondary)] border border-[var(--color-border)] rounded px-3 py-3">
            No suite owner is configured and this project has no QA Engineer members.
            Add one under <strong>Admin → Project → Members &amp; access</strong> and try again.
          </div>
        ) : (
          <>
            <div role="radiogroup" aria-label="New assignee" className="space-y-1 max-h-[280px] overflow-y-auto">
              {suiteOwner && (
                <ReassignChoice
                  option={suiteOwner}
                  badge="Suite owner"
                  checked={selectedUserId === suiteOwner.user_id}
                  onSelect={() => setPicked(suiteOwner.user_id)}
                />
              )}
              {options?.qa_engineers.map(eng => (
                <ReassignChoice
                  key={eng.user_id}
                  option={eng}
                  badge="QA Engineer"
                  checked={selectedUserId === eng.user_id}
                  onSelect={() => setPicked(eng.user_id)}
                />
              ))}
            </div>
          </>
        )}
      </div>
    </InlineFormSection>
  )
}


/**
 * The outcome of the last triage change, above the table (issue 994): how many
 * failures changed and how many the server refused, with Undo (the same call,
 * with each failure's previous status and notes) and a way to the Triaged list.
 */
function TriageReportBar({
  report,
  busy,
  onUndo,
  onShowTriaged,
  onDismiss,
}: {
  report: TriageReport
  busy: boolean
  onUndo: () => void
  /** Absent in the Triaged list, and after a change that put failures back. */
  onShowTriaged?: () => void
  onDismiss: () => void
}) {
  const words = reportParts(report)
  const canUndo = report.kind === 'set' && report.done.length > 0
  return (
    <div
      role="status"
      data-testid="inbox-triage-report"
      className="flex flex-wrap items-center gap-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)]"
    >
      <p className="m-0 min-w-0 flex-1">
        {words.done}
        {words.failed && <span className="text-[var(--status-failed-ink)]" data-report-failed="">{words.done ? ' ' : ''}{words.failed}</span>}
        {words.note && <span className="text-[var(--color-text-muted)]"> {words.note}</span>}
      </p>
      {canUndo && (
        <button type="button" className="btn-secondary inline-flex items-center gap-1 text-xs" onClick={onUndo} disabled={busy}>
          {busy ? <LoadingSpinner size="sm" /> : <Undo2 className="h-3 w-3" aria-hidden />}
          Undo
        </button>
      )}
      {canUndo && onShowTriaged && (
        <button type="button" className="text-xs text-[var(--color-accent-ink)] hover:underline" onClick={onShowTriaged}>
          Show triaged
        </button>
      )}
      <button
        type="button"
        aria-label="Dismiss"
        onClick={onDismiss}
        className="inline-flex h-6 w-6 items-center justify-center rounded text-[var(--color-text-muted)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)]"
      >
        <X className="h-3.5 w-3.5" aria-hidden />
      </button>
    </div>
  )
}


/**
 * Update a failure's triage status: a form IN THE PAGE (W27 PAN-04), under
 * the failure's row, named by its heading "Update triage status".
 *
 * Issue 994: "Defect created" continues to the defect form with the failure
 * filled in (the status is set once the defect exists; "Set status only" is
 * for a defect already logged elsewhere). In the Triaged list the form opens
 * on the failure's status and notes, and also offers the way back to pending.
 */
function TriageStatusModal({
  failure,
  onClose,
  onUpdated,
  slot,
  triaged = false,
}: {
  failure: MyFailureItem
  onClose: () => void
  /** The status was set: what it was before (for Undo) and what it is now. */
  onUpdated: (outcome: TriageReport) => void
  /** The table's slot: one row form open; a changed status or notes ask before it is replaced. */
  slot?: InlineSlot
  /** Opened from the Triaged list. */
  triaged?: boolean
}) {
  const choices = triaged ? [REOPEN_CHOICE, ...TRIAGE_CHOICES] : TRIAGE_CHOICES
  const [selected, setSelected] = useState<TriageStatus>(
    triaged && failure.triage_status ? failure.triage_status : 'REVIEWED_APPROVED',
  )
  const [notes, setNotes] = useState<string>(triaged ? (failure.triage_notes ?? '') : '')
  const [submitting, setSubmitting] = useState(false)
  // 'defect': the defect form has replaced the status form, in the same row.
  const [step, setStep] = useState<'status' | 'defect'>('status')
  const before = triageBefore(failure)

  async function handleSubmit() {
    setSubmitting(true)
    try {
      await myFailuresService.updateTriageStatus(failure.id, {
        status: selected,
        notes: notes.trim() || null,
      })
      onUpdated({ kind: 'set', to: selected, done: [before], failed: [] })
    } catch (err: unknown) {
      const detail = serverReason(err)
      toast.error(detail || 'Failed to update status')
    } finally {
      setSubmitting(false)
    }
  }

  if (step === 'defect') {
    const draft = defectDraft(failure, window.location.origin)
    return (
      <Suspense fallback={<div className="flex justify-center py-6"><LoadingSpinner /></div>}>
        <DefectIntakeModal
          projectId={failure.project_id}
          prefillTitle={draft.title}
          prefillDescription={draft.description}
          prefillTestName={failure.test_name}
          prefillSuiteName={failure.suite_name}
          intro="This failure is filled in: check it, then create the defect. Its status becomes Defect created."
          slot={slot}
          onClose={onClose}
          onCreated={async (created) => {
            try {
              await myFailuresService.updateTriageStatus(failure.id, {
                status: 'DEFECT_CREATED',
                notes: defectNote(created, notes),
              })
              onUpdated({ kind: 'set', to: 'DEFECT_CREATED', done: [before], failed: [], defectCreated: true })
            } catch (err: unknown) {
              // The defect exists; only the failure's status is still what it was.
              toast.error(`The defect was created, but the failure's status was not changed: ${refusal(err)}`)
            }
          }}
        />
      </Suspense>
    )
  }

  const toDefectForm = selected === 'DEFECT_CREATED'
  return (
    <InlineFormSection
      title="Update triage status"
      description={
        <>
          <p className="text-xs text-[var(--color-text-muted)] m-0 truncate">{failure.test_name}</p>
          <p className="text-2xs text-[var(--color-text-faint)] mt-0.5 mb-0">
            {triaged
              ? '"Pending review" puts this failure back in your inbox.'
              : 'Anything other than "Pending review" removes this row from your inbox. You can undo it afterwards.'}
          </p>
        </>
      }
      onClose={onClose}
      slot={slot}
      busy={submitting}
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            className="text-xs px-3 py-1.5 rounded border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
          >
            Cancel
          </button>
          {toDefectForm ? (
            <>
              <button
                type="button"
                onClick={handleSubmit}
                disabled={submitting}
                title="For a defect that is already logged elsewhere: put its link in the notes"
                className="btn-secondary btn-sm flex items-center gap-1.5"
              >
                {submitting && <LoadingSpinner size="sm" />}
                {submitting ? 'Saving…' : 'Set status only'}
              </button>
              <button type="button" onClick={() => setStep('defect')} disabled={submitting} className="btn-primary btn-sm">
                Open defect form
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={handleSubmit}
              disabled={submitting}
              className="btn-primary btn-sm flex items-center gap-1.5"
            >
              {submitting && <LoadingSpinner size="sm" />}
              {submitting ? 'Saving…' : 'Update status'}
            </button>
          )}
        </>
      }
    >
      <div className="max-w-md">
        <div role="radiogroup" aria-label="New triage status" className="space-y-1 mb-3">
          {choices.map(choice => (
            <label
              key={choice.value}
              className={clsx(
                'flex items-start gap-3 px-3 py-2 rounded border cursor-pointer transition-colors',
                selected === choice.value
                  ? 'border-[var(--color-accent)] bg-[color-mix(in srgb, var(--color-accent) 8%, transparent)]'
                  : 'border-[var(--color-border)] hover:bg-[var(--color-bg-hover)]',
              )}
            >
              <input
                type="radio"
                name="triage-status"
                checked={selected === choice.value}
                onChange={() => setSelected(choice.value)}
                className="h-3.5 w-3.5 mt-0.5"
              />
              <div className="flex-1 min-w-0">
                <div className="text-xs text-[var(--color-text)]">{choice.label}</div>
                <div className="text-2xs text-[var(--color-text-muted)]">{choice.description}</div>
              </div>
            </label>
          ))}
        </div>

        <label htmlFor="myfail-field-0" className="block text-2xs text-[var(--color-text-muted)] mb-1">
          Notes <span className="text-[var(--color-text-faint)]">(optional — defect link, rationale)</span>
        </label>
        <textarea id="myfail-field-0"
          value={notes}
          onChange={e => setNotes(e.target.value.slice(0, 2000))}
          rows={3}
          placeholder={
            selected === 'DEFECT_CREATED'
              ? 'https://your-jira/BUG-1234'
              : selected === 'WONT_FIX'
              ? 'Why this won’t be fixed…'
              : 'Optional context'
          }
          className="w-full text-xs px-2 py-1.5 rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] text-[var(--color-text)] focus:outline-none focus:border-[var(--color-accent)]"
        />
      </div>
    </InlineFormSection>
  )
}


function ReassignChoice({
  option,
  badge,
  checked,
  onSelect,
}: {
  option: ReassignmentOption
  badge: string
  checked: boolean
  onSelect: () => void
}) {
  return (
    <label
      className={clsx(
        'flex items-center gap-3 px-3 py-2 rounded border cursor-pointer transition-colors',
        checked
          ? 'border-[var(--color-accent)] bg-[color-mix(in srgb, var(--color-accent) 8%, transparent)]'
          : 'border-[var(--color-border)] hover:bg-[var(--color-bg-hover)]',
      )}
    >
      <input
        type="radio"
        name="reassign-target"
        checked={checked}
        onChange={onSelect}
        className="h-3.5 w-3.5"
      />
      <div className="flex-1 min-w-0">
        <div className="text-xs text-[var(--color-text)] truncate">
          {option.full_name || option.username}
        </div>
        <div className="text-2xs text-[var(--color-text-muted)] truncate">{option.email}</div>
      </div>
      <span className="eyebrow uppercase text-[var(--color-text-muted)] px-1.5 py-0.5 rounded bg-[var(--color-bg-secondary)] border border-[var(--color-border)]">
        {badge}
      </span>
    </label>
  )
}
