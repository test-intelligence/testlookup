/**
 * The Run page (`/runs/:runId`) — one page for one run (UX redesign P4,
 * `02-design-spec.md` §5 "Run" row). It merges what used to be four pages:
 *
 *   Tests     (default) the run's counts as status chips and the test table,
 *             failed and broken first — the page's primary content.
 *   Analysis  Run Intelligence (verdict banner → What failed → evidence) and
 *             Deep Investigation's clusters with "Analyze failures".
 *             `/runs/:id/intelligence` and `/deep-investigate/:id` redirect here.
 *   Changes   the regression diff since the last good run, and Compare.
 *   Evidence  the verified decision report (claims, verification) and the
 *             agent pipeline's AI report. `/agents/run/:id` redirects here.
 *   Timing    (EXEC-04) how long the run took and where the time went: wall
 *             clock against summed test time, the waterfall by worker, the
 *             slowest tests and the duration regressions (`RunTimingTab`).
 *
 * One PageHeader: build, job · branch · date, the status pill, suite and
 * release chips. Its actions (issue 995; they were up to nine items in one ⋯
 * menu, with no primary action):
 *   - ONE primary button by the run's state: "Analyse failures" while the run
 *     has failures and no verdict yet (it opens the workflow picker, as
 *     the **Analyse** item does), "Open run gate" otherwise;
 *   - two named menus: **Analyse** (Analyse, Deep investigation,
 *     Refresh analysis, Compare to previous run, Release gate, Ask AI about
 *     this run) and **Export** (Export PDF, Download evidence bundle, Export
 *     analysis history). Every former ⋯ item is in one of the two.
 * The three sit at the right end of the tab bar's row (beside the header's
 * facts they wrapped onto a second line at 1280 and 1440 px).
 * The tab is `?tab=`; a tab that is not open is not rendered and asks for
 * nothing.
 * Deleted here (§5): the duplicated header buttons and counts (now the
 * chips), the "Run Intelligence" button (now a tab), the breadcrumb (the
 * Runs section tabs lead back to the list).
 */
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { Check, FileDown, GitCompare, MessageSquare, Package, PencilLine, RefreshCw, ShieldCheck, Stethoscope, X, Zap } from 'lucide-react'
import toast from 'react-hot-toast'
import { appMutate } from '@/utils/swrCacheMutate'
import EmptyState from '@/components/ui/EmptyState'
import PageHeader from '@/components/ui/PageHeader'
import Tabs, { type TabItem } from '@/components/ui/Tabs'
import { useTabParam } from '@/components/ui/useTabParam'
import OverflowMenu, { type OverflowItem } from '@/components/ui/OverflowMenu'
import StatusBadge from '@/components/ui/StatusBadge'
import SuiteBadge from '@/components/ui/SuiteBadge'
import { SectionErrorBoundary } from '@/components/ui/SectionErrorBoundary'
import { helpTopicParam } from '@/components/help/helpTopics'
import { useRun } from '@/hooks/useRuns'
import { usePreviousRun } from '@/hooks/useAIHistory'
import { useProjectChangeRedirect } from '@/hooks/useProjectChange'
import { usePermissions } from '@/hooks/usePermissions'
import { useFeatureEnabled } from '@/hooks/useFeatureFlags'
import { deepInvestigationAvailability, isLLMAvailable, useAIConfig } from '@/hooks/useAIConfig'
import { askAboutRunHref } from '@/components/chat/chatContent'
import RunTimingFigures from '@/components/runs/RunTimingFigures'
import { serverReason } from '@/services/apiErrors'
import { runsService } from '@/services/runsService'
import agentService from '@/services/agentService'
import WorkflowPicker from '@/components/agents/WorkflowPicker'
import { buildCompareWithPreviousHref } from '@/utils/runComparisons'
import { formatDateTime } from '@/utils/formatters'
import { runBuildLabel } from '@/utils/runOption'
import { RunDeepClusters } from './DeepInvestigationPage'
import { RunIntelligenceBody } from './RunIntelligencePage'
import RunTestsTab from './run/RunTestsTab'
import RunChangesTab from './run/RunChangesTab'
import RunEvidenceTab from './run/RunEvidenceTab'
import RunTimingTab from './run/RunTimingTab'
import { downloadAIHistory, downloadRunEvidenceBundle, downloadRunPdf, readReportVersion } from './run/runActions'

const HELP_TOPIC = helpTopicParam('/runs')

const TAB_IDS = ['tests', 'analysis', 'changes', 'evidence', 'timing'] as const
type RunTab = (typeof TAB_IDS)[number]

const UNATTRIBUTED_TITLE =
  'No release claims this run: the attribution ladder did not link it. Set its release, or check the attribution rules.'

function ReleaseTag({ releaseName, onSet, canEdit, canOpen = true }: {
  releaseName?: string
  /** D-118: Releases opens for a QA engineer and above; below that the name is plain text. */
  canOpen?: boolean
  onSet: (name: string) => Promise<void>
  /** D-08a: changing a run's release is QA lead on the API (`POST /runs/{id}/release`). */
  canEdit: boolean
}) {
  const navigate = useNavigate()
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [saving, setSaving] = useState(false)

  async function handleSave() {
    const name = value.trim()
    if (!name) return
    setSaving(true)
    try {
      await onSet(name)
      setEditing(false)
      setValue('')
    } finally {
      setSaving(false)
    }
  }

  if (editing) {
    return (
      <div className="flex items-center gap-2" onClick={e => e.stopPropagation()}>
        <input
          autoFocus
          type="text"
          placeholder="Release name (e.g. v2.5.0)"
          value={value}
          onChange={e => setValue(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter') handleSave(); if (e.key === 'Escape') setEditing(false) }}
          className="bg-[var(--color-bg-hover)] border border-[var(--color-border-light)] rounded px-2 py-0.5 text-xs text-[var(--color-text)] placeholder-[var(--color-text-faint)] w-44 focus:outline-none focus:border-[var(--color-border)]"
        />
        <button onClick={handleSave} disabled={saving} aria-label="Save release" className="text-[var(--status-passed-ink)] hover:text-[var(--status-passed-ink)] disabled:opacity-50">
          <Check className="h-4 w-4" />
        </button>
        <button onClick={() => setEditing(false)} aria-label="Cancel" className="text-[var(--color-text-muted)] hover:text-[var(--color-text-secondary)]">
          <X className="h-4 w-4" />
        </button>
      </div>
    )
  }

  if (releaseName) {
    return (
      <div className="flex items-center gap-2">
        {canOpen ? (
          <button
            onClick={() => navigate('/releases')}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-[var(--status-flaky-bg)]/40 text-[var(--status-flaky-ink)] hover:bg-[var(--status-flaky-bg)]/50 transition-colors"
          >
            <Package className="h-3 w-3" />
            {releaseName}
          </button>
        ) : (
          <span data-release-name="" className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-[var(--status-flaky-bg)]/40 text-[var(--status-flaky-ink)]">
            <Package className="h-3 w-3" />
            {releaseName}
          </span>
        )}
        {canEdit && (
          <button onClick={() => setEditing(true)} title="Change release" aria-label="Change release" className="text-[var(--color-text-faint)] hover:text-[var(--color-text-muted)]">
            <PencilLine className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    )
  }

  // W11 REL-09 (D13): no release after the ladder is a read-time state, not a
  // link source — the run reads Unattributed (and still offers to set one). A
  // run no rule matches lands in the cutoff window or the active release, so in
  // a healthy system this chip is rare: the linker failed on this run.
  // Below QA lead it is the same chip as text: nothing to press.
  if (!canEdit) {
    return (
      <span
        title={UNATTRIBUTED_TITLE}
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border border-dashed border-[var(--color-border-light)] text-[var(--color-text-muted)]"
      >
        <Package className="h-3 w-3" />
        Unattributed
      </span>
    )
  }
  return (
    <button
      onClick={() => setEditing(true)}
      title={UNATTRIBUTED_TITLE}
      aria-label="Set release (Unattributed)"
      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border border-dashed border-[var(--color-border-light)] text-[var(--color-text-muted)] hover:text-[var(--color-text-secondary)] hover:border-[var(--color-border)] transition-colors"
    >
      <Package className="h-3 w-3" />
      Unattributed
    </button>
  )
}

export default function RunDetailPage() {
  const { runId } = useParams<{ runId: string }>()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const [tab, setTab] = useTabParam<RunTab>(TAB_IDS, 'tests')

  // P4-5: the Tests filters persist in the URL so they survive navigation.
  const [page, setPage] = useState(() => Number(searchParams.get('page')) || 1)
  const [statusFilter, setStatusFilter] = useState(() => searchParams.get('status') || '')
  const [suiteFilter, setSuiteFilter] = useState(() => searchParams.get('suite') || '')

  // Sync the filters back to the URL (replace, no history spam). Functional
  // and key-by-key: every other key (`tab`, `report_version`, a deep link's
  // report ids) stays — writing the three filters as the whole query used
  // to drop `?tab=` on arrival.
  // NOTE: setSearchParams is intentionally excluded from deps — including it
  // causes an infinite loop because react-router returns a new reference each render.
  useEffect(() => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current)
      const put = (key: string, value: string) => (value ? next.set(key, value) : next.delete(key))
      put('status', statusFilter)
      put('suite', suiteFilter)
      put('page', page > 1 ? String(page) : '')
      return next
    }, { replace: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, suiteFilter, page])

  // ...and the other way: a link into this page (the Analysis tab's "Open the
  // failed tests") changes the URL without remounting it, and the filters,
  // read from the URL only on mount, kept showing every test.
  // Render-phase sync: adopt the URL's filters when the URL itself changes.
  const urlStatus = searchParams.get('status') || ''
  const urlSuite = searchParams.get('suite') || ''
  const urlPage = Number(searchParams.get('page')) || 1
  const urlFilters = `${urlStatus}|${urlSuite}|${urlPage}`
  const [seenUrlFilters, setSeenUrlFilters] = useState(urlFilters)
  if (urlFilters !== seenUrlFilters) {
    setSeenUrlFilters(urlFilters)
    setStatusFilter(urlStatus)
    setSuiteFilter(urlSuite)
    setPage(urlPage)
  }

  const { data: run, error: runError } = useRun(runId)
  useProjectChangeRedirect('/runs', Boolean(runId), run?.project_id)
  // D-0023: the server answers a run that does not exist and a run in a project the user is not a member of with
  // the same 404 (no existence oracle). Such a run opens as Run not found: no tabs, no actions.
  // D-86 (2026-11-21): a 400 is a link that names the test runner's own id (`ci-build-42`), which the
  // older Live page linked to while a run streamed; it opened as an empty run page, not as "Run not found".
  const runErrorStatus = (runError as { response?: { status?: number } } | undefined)?.response?.status
  const runNotFound = !run && (runErrorStatus === 404 || runErrorStatus === 400)

  // "Compare to previous run" opens the SERVER's previous run (W03, D42: same
  // suite and branch, the newest that finished before this one) — the same
  // pair as the Analysis tab's "vs previous run" card, which reads the same
  // SWR entry. Idle for a run without suite attribution.
  const previousRun = usePreviousRun(run?.primary_suite_name ? runId : null)

  async function handleCompareWithPrevious() {
    if (!run) return
    if (!run.primary_suite_name) {
      toast('This run has no suite attribution — cannot pick a previous-of-same-suite.', { icon: '⚠️' })
      return
    }
    let answer = previousRun.data
    if (!answer) {
      try {
        answer = await previousRun.mutate()
      } catch {
        answer = undefined
      }
    }
    if (!answer) {
      toast.error('Could not look up the previous run — try again in a moment.')
      return
    }
    const baseline = answer.baseline
    const href = baseline
      ? buildCompareWithPreviousHref(run, { id: baseline.run_id, primary_suite_name: baseline.primary_suite_name })
      : null
    if (!href) {
      toast(
        answer.message || `No earlier run of "${run.primary_suite_name}" on this branch was found.`,
        { icon: '⚠️' },
      )
      return
    }
    navigate(href)
  }

  const { isQaEngineer, isQaLead, canReadReleases } = usePermissions()
  // The same gate as the sidebar's Ask AI entry (both reads are the shell's,
  // so this costs no request).
  const chatFlagEnabled = useFeatureEnabled('ask_ai_chat')
  const { data: aiConfig } = useAIConfig()
  // W14 AGT-08: the **Analyse** item (it read "Trigger pipeline") opens the in-page workflow
  // picker under the header (the same strip as /agents' Choose workflow);
  // queuing happens there.
  const [pickerOpen, setPickerOpen] = useState(false)
  // The picker opens only for a loaded run (D-0023), so it lists that run's project's workflows.
  const pickerProjectId = run?.project_id ?? null
  const [triggeringDeep, setTriggeringDeep] = useState(false)
  const [refreshing, setRefreshing] = useState(false)

  async function handleSetRelease(name: string) {
    if (!runId) return
    await runsService.setRelease(runId, name)
    appMutate(['run', runId])
  }

  async function handleTriggerDeep() {
    if (!runId) return
    setTriggeringDeep(true)
    try {
      await agentService.triggerDeepPipeline(runId)
      toast.success('Deep investigation queued — opening Analysis…')
      // The investigation's clusters live on this page's Analysis tab now
      // (it used to open `/deep-investigate/:id`, which redirects there).
      setTab('analysis')
    } catch (err: unknown) {
      const detail =
        serverReason(err) ??
        (err as Error)?.message ??
        'Failed to trigger deep investigation'
      toast.error(detail)
    } finally {
      setTriggeringDeep(false)
    }
  }

  async function handleRefreshAnalysis() {
    if (!runId) return
    setRefreshing(true)
    try {
      const { runIntelligenceService } = await import('@/services/runIntelligenceService')
      await runIntelligenceService.refreshIntelligence(runId)
      // Every version's cached analysis of this run (`useRunIntelligence` keys).
      await appMutate((key) => typeof key === 'string' && key.startsWith(`run-intelligence-${runId}-`))
      toast.success('Analysis refreshed')
    } catch {
      toast.error('Failed to refresh the analysis')
    } finally {
      setRefreshing(false)
    }
  }

  const busy = triggeringDeep
  const chatAvailable = chatFlagEnabled && !!aiConfig && isLLMAvailable(aiConfig)
  // W04 AIC-01: no "Deep investigation" item while Settings › AI has it off or
  // the mode is Rules (the server would answer 422). While the mode loads it is offered.
  const deepAvailable = deepInvestigationAvailability(aiConfig).available
  // Issue 995: the former ⋯ menu's items, in two named menus. Nothing was dropped: Analyse holds what
  // starts, refreshes or opens an analysis; Export holds the three downloads.
  const analyseItems: OverflowItem[] = [
    ...(isQaEngineer
      ? [
          {
            label: 'Analyse',
            icon: <Zap className="h-3.5 w-3.5" />,
            onClick: () => setPickerOpen(true),
            disabled: busy || !run,
          },
          ...(deepAvailable
            ? [{
                label: triggeringDeep ? 'Queuing investigation…' : 'Deep investigation',
                icon: <Stethoscope className="h-3.5 w-3.5" />,
                onClick: () => void handleTriggerDeep(),
                disabled: busy || !run,
              }]
            : []),
        ]
      : []),
    {
      label: refreshing ? 'Refreshing analysis…' : 'Refresh analysis',
      icon: <RefreshCw className="h-3.5 w-3.5" />,
      onClick: () => void handleRefreshAnalysis(),
      disabled: refreshing || !run,
    },
    {
      label: 'Compare to previous run',
      icon: <GitCompare className="h-3.5 w-3.5" />,
      onClick: () => void handleCompareWithPrevious(),
      disabled: !run?.primary_suite_name,
    },
    ...(run && runId
      ? [{ label: 'Run gate', icon: <ShieldCheck className="h-3.5 w-3.5" />, href: `/release-gate/${runId}` }]
      : []),
    // Ask AI, with the question about this run already written (the reader
    // sends it): what failed, why, and whether it is new.
    ...(run && chatAvailable
      ? [{
          label: 'Ask AI about this run',
          icon: <MessageSquare className="h-3.5 w-3.5" />,
          href: askAboutRunHref(run),
        }]
      : []),
  ]
  const exportItems: OverflowItem[] = [
    {
      label: 'Export PDF',
      icon: <FileDown className="h-3.5 w-3.5" />,
      onClick: () => { if (runId) void downloadRunPdf(runId) },
      disabled: !run,
    },
    {
      label: 'Download evidence bundle',
      icon: <Package className="h-3.5 w-3.5" />,
      onClick: () => { if (runId) void downloadRunEvidenceBundle(runId) },
      disabled: !run,
    },
    // W03 AIH-06: every stored AI version of the run, as one JSON file.
    {
      label: 'Export analysis history',
      icon: <FileDown className="h-3.5 w-3.5" />,
      onClick: () => { if (runId) void downloadAIHistory(runId, run?.build_number ?? null) },
      disabled: !run,
    },
  ]

  // The one primary button. "Analysed" is the run's stored verdict (`ai_recommendation`, the projection
  // of its analysis snapshot, sent with the run): a run with failures and no verdict is offered the
  // analysis; any other run (analysed, or with nothing failed to analyse) is offered its release gate.
  const failures = (run?.failed_tests ?? 0) + (run?.broken_tests ?? 0)
  const needsAnalysis = Boolean(run) && !run?.ai_recommendation && failures > 0
  const primaryAction = !run || !runId ? null : needsAnalysis ? (
    <button
      type="button"
      data-run-primary="analyse"
      className="btn-primary inline-flex items-center gap-1.5 disabled:opacity-50"
      onClick={() => setPickerOpen(true)}
      disabled={!isQaEngineer || busy}
      title={isQaEngineer
        ? 'Choose a workflow and queue the analysis of this run\'s failures'
        : 'QA Engineer role required'}
    >
      <Zap className="h-3.5 w-3.5" aria-hidden="true" />
      Analyse failures
    </button>
  ) : (
    <Link
      to={`/release-gate/${runId}`}
      data-run-primary="release-gate"
      className="btn-primary inline-flex items-center gap-1.5"
    >
      <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
      Open run gate
    </Link>
  )

  const tabs: TabItem<RunTab>[] = [
    { id: 'tests', label: 'Tests', count: run?.total_tests },
    { id: 'analysis', label: 'Analysis' },
    { id: 'changes', label: 'Changes' },
    { id: 'evidence', label: 'Evidence' },
    { id: 'timing', label: 'Timing' },
  ]

  const subtitle = run
    ? // The Jenkins job when there is one; never a guessed "Jenkins" (a GitLab or GitHub run said Jenkins, W19 demo).
      [run.jenkins_job, run.branch, formatDateTime(run.created_at)].filter(Boolean).join(' · ')
    : undefined

  if (runNotFound) {
    return (
      <div className="space-y-4">
        <PageHeader compact title="Run" helpTopic={HELP_TOPIC} />
        <EmptyState
          title="Run not found"
          description={
            runErrorStatus === 400
              ? 'This link does not name a saved run. Open the run from Runs or Live instead.'
              : 'It may have been deleted, or it belongs to a project you are not a member of.'
          }
        />
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        // D-67: the build label (`main-1865`, `Build 240`). It printed `Run #${build_number}`, the
        // same words the Runs list used for a different number (the per-suite rank).
        title={run ? runBuildLabel(run) : 'Run'}
        subtitle={subtitle}
        helpTopic={HELP_TOPIC}
        actions={
          run && (
            <div className="flex items-center gap-2 flex-wrap text-sm">
              <StatusBadge status={run.status} />
              <SuiteBadge primary={run.primary_suite_name} all={run.suite_names} />
              <ReleaseTag releaseName={run.release_name} onSet={handleSetRelease} canEdit={isQaLead} canOpen={canReadReleases} />
              {/* EXEC-04b: the run's two durations, labelled (the Timing tab has the breakdown). */}
              <RunTimingFigures run={run} />
            </div>
          )
        }
        // The two menus and the primary button share the tab bar's row, at its right end: beside the
        // facts above they wrapped onto a second line at 1280 and 1440 px and pushed the table down.
        // On a phone the three are wider than the page (339 px at 320), so they wrap inside its width.
        tabs={
          <div className="flex flex-wrap items-end justify-between gap-x-3 gap-y-2">
            <Tabs items={tabs} value={tab} onChange={setTab} ariaLabel="Run sections" className="min-w-0 flex-1" />
            <div className="flex max-w-full shrink-0 flex-wrap items-center gap-2 pb-1" data-run-actions="">
              <OverflowMenu items={analyseItems} text="Analyse" />
              <OverflowMenu items={exportItems} text="Export" />
              {primaryAction}
            </div>
          </div>
        }
      />

      {isQaEngineer && pickerOpen && runId && (
        <WorkflowPicker
          projectId={pickerProjectId}
          runId={runId}
          onClose={() => setPickerOpen(false)}
          onQueued={() => void appMutate(`/pipelines?run=${runId}`)}
          queuedMessage="Pipeline queued — its report appears under Evidence."
        />
      )}

      {runId && tab === 'tests' && (
        <RunTestsTab
          runId={runId}
          run={run}
          statusFilter={statusFilter}
          suiteFilter={suiteFilter}
          page={page}
          onStatusFilter={(status) => { setStatusFilter(status); setPage(1) }}
          onSuiteFilter={(suite) => { setSuiteFilter(suite); setPage(1) }}
          onPage={setPage}
        />
      )}
      {/* Each hosted body behind its own boundary: one section's bad answer
          (a clusters payload that is not a list) must not take the header,
          the tabs and the other sections down with it. */}
      {runId && tab === 'analysis' && (
        <SectionErrorBoundary message="The run's analysis failed to load">
          <RunIntelligenceBody
            runId={runId}
            reportVersion={readReportVersion(searchParams)}
            afterPrimary={
              <SectionErrorBoundary message="The deep investigation failed to load">
                <RunDeepClusters runId={runId} run={run ?? null} />
              </SectionErrorBoundary>
            }
          />
        </SectionErrorBoundary>
      )}
      {runId && tab === 'changes' && (
        <SectionErrorBoundary message="The run's changes failed to load">
          <RunChangesTab runId={runId} run={run} onCompareWithPrevious={handleCompareWithPrevious} />
        </SectionErrorBoundary>
      )}
      {runId && tab === 'evidence' && (
        <SectionErrorBoundary message="The run's evidence failed to load">
          <RunEvidenceTab runId={runId} />
        </SectionErrorBoundary>
      )}
      {runId && tab === 'timing' && (
        <SectionErrorBoundary message="The run's timing failed to load">
          <RunTimingTab runId={runId} />
        </SectionErrorBoundary>
      )}
    </div>
  )
}
