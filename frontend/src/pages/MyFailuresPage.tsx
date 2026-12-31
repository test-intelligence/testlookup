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
import { Suspense, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, CheckSquare, Clock, ExternalLink, Inbox, UserCog } from 'lucide-react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import useSWR from 'swr'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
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
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import { useTabParam } from '@/components/ui/useTabParam'
import { helpTopicParam } from '@/components/help/helpTopics'
import { formatRunWhen } from '@/utils/formatters'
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
import ActivityTab from './inbox/ActivityTab'
import ApprovalsTab, { ApprovalsCountBadge } from './inbox/ApprovalsTab'
import ChipFilter from './inbox/ChipFilter'
import { executionsSubtitle } from './inbox/executionsTabModel'
import InsightsTab from './inbox/InsightsTab'
import { useMyExecutions } from '@/hooks/useMyExecutions'
import { insightsSubtitle } from '@/components/insights/insightsModel'
import { serverReason } from '@/services/apiErrors'

// Time-window chips. The backend allows 1-365; surface the most useful four
// (14d since WIN-01, so a fortnight picked on another page stays a fortnight).
const DAYS_OPTIONS = [1, 7, 14, 30] as const

// W23a FAIL-11: Insights is LAST, so the existing tabs keep their positions.
const INBOX_TABS = ['assigned', 'executions', 'approvals', 'activity', 'insights'] as const

// TM-5: the tab is offered to few, and brings the test plan run's own words.
const ExecutionsTab = lazyWithRetry(() => import('./inbox/ExecutionsTab'))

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

  // The page number belongs to one (project, window, scope): changing any of
  // them starts again at page 1. Derived rather than reset in an effect.
  const listKey = `${activeProjectId}:${days}:${askedScope}`
  const [paging, setPaging] = useState({ listKey, page: 1 })
  const page = paging.listKey === listKey ? paging.page : 1
  const setPage = (next: number) => setPaging({ listKey, page: next })

  const { data, isLoading, error } = useMyFailures({ days, page, size, scope: askedScope }, (answer) => {
    // The page asked for has emptied: show the page that is the last one now.
    if (page > Math.max(1, answer.pages)) setPage(Math.max(1, answer.pages))
  })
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
              className="text-xs text-[var(--color-accent)] hover:underline"
              title="Show your failures from every project"
            >
              {elsewhere} more in other projects
            </button>
          )}

          {/* Body: the page's primary content */}
          <section data-primary="" aria-label="Assigned failures" className="space-y-3">
            {isLoading && !data ? (
              <div className="flex items-center justify-center py-16"><LoadingSpinner size="lg" /></div>
            ) : error ? (
              <div className="flex items-center gap-2 text-sm text-[var(--status-broken-ink)] bg-[var(--status-broken-bg)]/20 border border-[var(--status-broken-bd)]/30 rounded px-3 py-3">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                Couldn’t load your failures. The inbox will retry automatically.
              </div>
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
                      <Th className="w-2 whitespace-nowrap">{/* severity dot */}</Th>
                      <Th className="whitespace-nowrap">Test</Th>
                      <Th className="whitespace-nowrap">Test Suite</Th>
                      <Th className="whitespace-nowrap">Run</Th>
                      <Th
                        numeric
                        className="whitespace-nowrap"
                        title={`Failures of this test in the last ${days === 1 ? '24 hours' : `${days} days`}`}
                      >
                        Failures
                      </Th>
                      <Th className="whitespace-nowrap">Age</Th>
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
                          onOpen={() => navigate(item.navigation_url)}
                          onReassign={() => formSlot.open(reassignKey)}
                          onTriage={() => formSlot.open(triageKey)}
                          below={
                            formSlot.openKey === triageKey ? (
                              <TriageStatusModal
                                failure={item}
                                slot={formSlot}
                                onClose={() => closeForm(triageKey)}
                                onUpdated={() => {
                                  closeForm(triageKey)
                                  // Any non-PENDING_REVIEW status drops the row off the
                                  // inbox — refetch so the count + page reflect that.
                                  void appMutate(
                                    (key: unknown) => Array.isArray(key) && key[0] === 'my-failures',
                                  )
                                  void appMutate(
                                    (key: unknown) => Array.isArray(key) && key[0] === 'my-failures-count',
                                  )
                                  void appMutate(
                                    (key: unknown) => Array.isArray(key) && key[0] === 'my-failures-count-unscoped',
                                  )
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
                                  void appMutate(
                                    (key: unknown) => Array.isArray(key) && key[0] === 'my-failures',
                                  )
                                  void appMutate(
                                    (key: unknown) => Array.isArray(key) && key[0] === 'my-failures-count',
                                  )
                                  void appMutate(
                                    (key: unknown) => Array.isArray(key) && key[0] === 'my-failures-count-unscoped',
                                  )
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
  onOpen,
  onReassign,
  onTriage,
  below,
}: {
  item: MyFailureItem
  windowDays: number
  canReassign: boolean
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
      <Td>
        <span
          data-testid="severity-dot"
          data-severity={dot ? (item.severity || '').toLowerCase() : 'unknown'}
          className="inline-block h-2 w-2 rounded-full"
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
        <div className="text-[var(--color-text)] font-medium truncate" title={item.test_name}>
          {item.test_name}
        </div>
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
      <Td className="text-right whitespace-nowrap">
        {/* Triage-status button — visible to anyone (the row is in their
            inbox, so they ARE the assignee). The backend independently
            enforces the assignee-or-manager rule. */}
        <button
          type="button"
          onClick={e => { e.stopPropagation(); onTriage() }}
          className="inline-flex items-center gap-1 text-2xs px-1.5 py-0.5 mr-1.5 rounded border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
          title="Update triage status (drops the row off your inbox)"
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
    {/* Across all seven columns; its content can never widen the table (InlineRowSection). */}
    {below ? <InlineRowSection colSpan={7}>{below}</InlineRowSection> : null}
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
            Add one under <strong>Settings → User Management → Project Members</strong> and try again.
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


const TRIAGE_CHOICES: Array<{
  value: TriageStatus
  label: string
  description: string
}> = [
  // ``PENDING_REVIEW`` is intentionally absent: this modal is for
  // resolving the row, not for rolling back. A QA Lead reassigning the
  // failure handles the "I'm not the right person" case.
  {
    value: 'REVIEWED_APPROVED',
    label: 'Reviewed & approved',
    description: "I looked at it — no action needed.",
  },
  {
    value: 'DEFECT_CREATED',
    label: 'Defect created',
    description: 'A defect/bug has been logged. Paste the link in the notes.',
  },
  {
    value: 'AUTOMATION_SCRIPT_ISSUE',
    label: 'Automation script issue',
    description: "Test code bug — not a product defect. Fix the test, not the product.",
  },
  {
    value: 'FLAKY_TEST',
    label: 'Flaky test',
    description: 'Nondeterministic — candidate for the quarantine workflow.',
  },
  {
    value: 'WONT_FIX',
    label: "Won't fix",
    description: 'Deprecated test or accepted failure. Note why.',
  },
]


/**
 * Update a failure's triage status: a form IN THE PAGE (W27 PAN-04), under
 * the failure's row, named by its heading "Update triage status".
 */
function TriageStatusModal({
  failure,
  onClose,
  onUpdated,
  slot,
}: {
  failure: MyFailureItem
  onClose: () => void
  onUpdated: () => void
  /** The table's slot: one row form open; a changed status or notes ask before it is replaced. */
  slot?: InlineSlot
}) {
  const [selected, setSelected] = useState<TriageStatus>('REVIEWED_APPROVED')
  const [notes, setNotes] = useState<string>('')
  const [submitting, setSubmitting] = useState(false)

  async function handleSubmit() {
    setSubmitting(true)
    try {
      await myFailuresService.updateTriageStatus(failure.id, {
        status: selected,
        notes: notes.trim() || null,
      })
      toast.success(`Status updated to ${selected.replace(/_/g, ' ').toLowerCase()}`)
      onUpdated()
    } catch (err: unknown) {
      const detail = serverReason(err)
      toast.error(detail || 'Failed to update status')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <InlineFormSection
      title="Update triage status"
      description={
        <>
          <p className="text-xs text-[var(--color-text-muted)] m-0 truncate">{failure.test_name}</p>
          <p className="text-2xs text-[var(--color-text-faint)] mt-0.5 mb-0">
            Anything other than &quot;Pending review&quot; removes this row from your inbox.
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
          <button
            type="button"
            onClick={handleSubmit}
            disabled={submitting}
            className="btn-primary btn-sm flex items-center gap-1.5"
          >
            {submitting && <LoadingSpinner size="sm" />}
            {submitting ? 'Saving…' : 'Update status'}
          </button>
        </>
      }
    >
      <div className="max-w-md">
        <div role="radiogroup" aria-label="New triage status" className="space-y-1 mb-3">
          {TRIAGE_CHOICES.map(choice => (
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
