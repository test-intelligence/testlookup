/**
 * The suite page, `/suites/:suiteId` (UX redesign P4: one page for one suite).
 *
 * It was two pages keyed differently — this catalog (by id) and the analytics
 * at `/coverage/suite?name=` (by name) — that a reader had to hop between to
 * answer "how is this suite doing, and which of its tests?". Now:
 *
 *   header (suite name, ?, ⋯) with the tabs Tests · Runs · Charts
 *   toolbar: the global window
 *   KPI strip: the window's tests, executions, pass rate, failed, avg duration
 *   Tests (default): the catalog, each test with its pass rate, executions,
 *     duration, latest result, flaky flag and last error — Move and the bulk
 *     move kept (`suite/SuiteTestsTable`)
 *   Runs: the suite's recent runs with this suite's counts in each, and
 *     (EXEC-04b) each run's wall clock for this suite, from the suite's
 *     execution history (asked only while the tab is open)
 *   Charts: the run history, per-day pass rate, test x run heatmap, test
 *     scatter and (EXEC-04b) "Suite execution time" — the former
 *     `/coverage/suite` charts (`SuiteChartsPanel`, lazy: the Tests tab loads
 *     no chart code)
 *
 * `/coverage/suite?name=X` redirects here (`?tab=charts`), keeping its other
 * parameters: an old link's `?days=` becomes the window (`useSuiteWindow`).
 */
import { Suspense, useEffect, useMemo, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowRightLeft } from 'lucide-react'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import { InlineRowSection } from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot, type InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { SuiteEditForm } from '@/components/suites/SuiteEditForm'
import KpiStrip from '@/components/ui/KpiStrip'
import MetricCard from '@/components/ui/MetricCard'
import Tabs, { type TabItem } from '@/components/ui/Tabs'
import WindowPicker, { DEFAULT_WINDOW_OPTIONS } from '@/components/ui/WindowPicker'
import { useTabParam } from '@/components/ui/useTabParam'
import { helpTopicParam } from '@/components/help/helpTopics'
import { usePermissions } from '@/hooks/usePermissions'
import {
  refreshSuites,
  useSuite,
  useSuites,
  useSuiteTestCases,
} from '@/hooks/useSuites'
import { useSuiteDetail } from '@/hooks/useMetrics'
import { useSuiteExecutionHistory } from '@/hooks/useExecutionMetrics'
import { useReleaseScope } from '@/hooks/useReleaseScope'
import { useActiveProjectId } from '@/hooks/useProjectScopedSWR'
import { serverReason } from '@/services/apiErrors'
import { suitesService } from '@/services/suitesService'
import { snapToAllowed, useTimeWindowStore } from '@/store/timeWindowStore'
import type { SuiteDetailTestCase } from '@/types/analytics'
import type { CanonicalTestCase, TestSuite } from '@/types/suites'
import { lazyWithRetry } from '@/utils/lazyWithRetry'
import { describeLoadError } from '@/utils/loadError'
import SuiteTestsTable from './suite/SuiteTestsTable'
import { RecentRunsTable, type RunWallClocks } from './suite/SuiteParts'
import { formatSuiteDuration } from './suite/format'

// The Charts tab's chart code (the kit's frames, the Wave 3 composite) loads
// when the tab is first opened, not with the catalog.
const SuiteChartsPanel = lazyWithRetry<{ suiteName: string; days: number; projectId?: string | null }>(() =>
  import('./SuiteDetailPage').then((m) => ({ default: m.SuiteChartsPanel })),
)

const SUITE_TABS = ['tests', 'runs', 'charts'] as const
type SuiteTab = (typeof SUITE_TABS)[number]

const TAB_LABEL: Record<SuiteTab, string> = { tests: 'Tests', runs: 'Runs', charts: 'Charts' }

/**
 * The analytics' per-test rows are capped (`analytics_service.get_suite_detail`,
 * `LIMIT 200`, most failures first): at the cap, a catalog row without a match
 * may have run but not made the cut, and the table says so.
 */
const SUITE_DETAIL_ROW_CAP = 200

/**
 * The page's window: the global one (`WindowPicker`). A link from the former
 * `/coverage/suite` page may carry `?days=`; a valid one is adopted into the
 * global window once and removed from the URL, so the picker and the data
 * never disagree (that page's URL pinned the window over the picker, the
 * 2026-05-19 bug). An invalid one (`?days=365`) is dropped.
 */
function useSuiteWindow(): number {
  const [params, setParams] = useSearchParams()
  const stored = useTimeWindowStore((s) => s.days)
  const setStored = useTimeWindowStore((s) => s.setDays)
  const raw = params.get('days')
  const fromUrl = raw !== null && (DEFAULT_WINDOW_OPTIONS as readonly number[]).includes(Number(raw)) ? Number(raw) : null
  useEffect(() => {
    if (raw === null) return
    if (fromUrl !== null) setStored(fromUrl)
    setParams(
      (current) => {
        const out = new URLSearchParams(current)
        out.delete('days')
        return out
      },
      { replace: true },
    )
  }, [raw, fromUrl, setStored, setParams])
  return fromUrl ?? snapToAllowed(stored, DEFAULT_WINDOW_OPTIONS)
}

interface MoveModalProps {
  canonical: CanonicalTestCase
  currentSuiteId: string
  candidates: TestSuite[]
  /** What the list says when there is no suite to choose. */
  noTargets: string
  onClose: () => void
  onMoved: () => void
  /** The tests table's form slot (shared with the bulk Move). */
  slot?: InlineSlot
}

function MoveModal({ canonical, currentSuiteId, candidates, noTargets, onClose, onMoved, slot }: MoveModalProps) {
  const targets = candidates.filter((s) => s.id !== currentSuiteId)
  // D-56: no target is chosen for the user, so Enter alone cannot submit a move.
  const [targetId, setTargetId] = useState('')
  const targetName = targets.find((s) => s.id === targetId)?.name
  const [saving, setSaving] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!targetId) return
    setSaving(true)
    try {
      await suitesService.linkCanonicalToSuite(canonical.id, targetId)
      const target = candidates.find((s) => s.id === targetId)
      toast.success(`Moved "${canonical.test_name}" to ${target?.name ?? 'suite'}`)
      onMoved()
      onClose()
    } catch (err: unknown) {
      const message =
        serverReason(err) ||
        'Failed to move test case'
      toast.error(message)
    } finally {
      setSaving(false)
    }
  }

  // In the page (W27b PAN-05), under the test's row; its X is labelled `Close`.
  return (
    <InlineFormSection
      title="Move test case"
      titleId="move-test-case-title"
      onClose={onClose}
      slot={slot}
      description={(
        <span className="text-xs">
          {canonical.class_name ? `${canonical.class_name} :: ` : ''}
          {canonical.test_name}
        </span>
      )}
    >
        <form onSubmit={handleSubmit} className="max-w-md space-y-4">
          <div>
            <label htmlFor="suitecase-field-0" className="text-sm text-[var(--color-text-muted)]">Target suite</label>
            <select id="suitecase-field-0"
              value={targetId}
              onChange={(e) => setTargetId(e.target.value)}
              required
              className="mt-1 w-full rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)]"
            >
              {targets.length === 0 ? (
                <option value="">{noTargets}</option>
              ) : (
                [
                  <option key="" value="" disabled>Choose a suite</option>,
                  ...targets.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                    {s.is_default ? ' (default)' : ''}
                  </option>
                  )),
                ]
              )}
            </select>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded px-3 py-1.5 text-sm text-[var(--color-text-muted)] hover:bg-[var(--color-bg-secondary)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving || !targetId}
              className="btn-primary"
            >
              {saving ? 'Moving…' : targetName ? `Move to ${targetName}` : 'Move'}
            </button>
          </div>
        </form>
    </InlineFormSection>
  )
}

interface BulkMoveModalProps {
  selectedCount: number
  selectedIds: string[]
  currentSuiteId: string
  candidates: TestSuite[]
  /** What the list says when there is no suite to choose. */
  noTargets: string
  onClose: () => void
  onMoved: (movedCount: number, missingIds: string[]) => void
  /** The tests table's form slot (shared with a row's Move). */
  slot?: InlineSlot
}

function BulkMoveModal({
  selectedCount,
  selectedIds,
  currentSuiteId,
  candidates,
  noTargets,
  onClose,
  onMoved,
  slot,
}: BulkMoveModalProps) {
  const targets = candidates.filter((s) => s.id !== currentSuiteId)
  // D-56: no target is chosen for the user, so Enter alone cannot submit a move.
  const [targetId, setTargetId] = useState('')
  const targetName = targets.find((s) => s.id === targetId)?.name
  const [saving, setSaving] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!targetId) return
    setSaving(true)
    try {
      const result = await suitesService.bulkLinkCanonicals(targetId, selectedIds)
      const target = candidates.find((s) => s.id === targetId)
      const targetName = target?.name ?? 'suite'
      // Always surface "moved" first since that's the success metric.
      // The skipped/missing parts are diagnostic colour the user only
      // needs when the numbers don't match the selection.
      const parts = [`Moved ${result.moved} of ${selectedCount} to ${targetName}`]
      if (result.skipped_already_in_target > 0) {
        parts.push(`${result.skipped_already_in_target} already there`)
      }
      if (result.missing_ids.length > 0) {
        parts.push(`${result.missing_ids.length} not found`)
      }
      toast.success(parts.join(' · '))
      onMoved(result.moved, result.missing_ids)
      onClose()
    } catch (err: unknown) {
      const message =
        serverReason(err) ||
        'Failed to move test cases'
      toast.error(message)
    } finally {
      setSaving(false)
    }
  }

  // In the page (W27b PAN-05), right above the tests table; its X is labelled `Close`.
  return (
    <InlineFormSection
      title={`Move ${selectedCount} test case${selectedCount === 1 ? '' : 's'}`}
      titleId="move-test-cases-bulk-title"
      onClose={onClose}
      slot={slot}
      description={<span className="text-xs">All selected cases will be moved to the target suite within the same project.</span>}
    >
        <form onSubmit={handleSubmit} className="max-w-md space-y-4">
          <div>
            <label htmlFor="suitecase-field-1" className="text-sm text-[var(--color-text-muted)]">Target suite</label>
            <select id="suitecase-field-1"
              value={targetId}
              onChange={(e) => setTargetId(e.target.value)}
              required
              className="mt-1 w-full rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)]"
            >
              {targets.length === 0 ? (
                <option value="">{noTargets}</option>
              ) : (
                [
                  <option key="" value="" disabled>Choose a suite</option>,
                  ...targets.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                    {s.is_default ? ' (default)' : ''}
                  </option>
                  )),
                ]
              )}
            </select>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded px-3 py-1.5 text-sm text-[var(--color-text-muted)] hover:bg-[var(--color-bg-secondary)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving || !targetId}
              className="btn-primary"
            >
              {saving ? 'Moving…' : `Move ${selectedCount}${targetName ? ` to ${targetName}` : ''}`}
            </button>
          </div>
        </form>
    </InlineFormSection>
  )
}

export default function SuiteCasesPage() {
  const { suiteId } = useParams<{ suiteId: string }>()
  const { hasRole } = usePermissions()
  const canEdit = hasRole('QA_ENGINEER')
  const [tab, setTab] = useTabParam(SUITE_TABS, 'tests')
  const days = useSuiteWindow()

  const { data: suite, isLoading: suiteLoading, error: suiteError, mutate: mutateSuite } = useSuite(suiteId)
  const { data: casesData, isLoading: casesLoading, error: casesError, mutate: mutateCases } = useSuiteTestCases(suiteId)
  const { data: allSuites, error: allSuitesError } = useSuites(suite?.project_id)
  // The window's analytics for this suite (release-scoped like every result
  // on the page): the KPI strip, the Tests tab's per-test columns and the
  // Runs tab read the one response. The Charts tab asks the same key, so SWR
  // sends it once.
  const { data: detail, isLoading: detailLoading, error: detailError } = useSuiteDetail(suite?.name ?? null, days, {
    projectId: suite?.project_id,
  })
  const cases = useMemo(() => casesData?.items ?? [], [casesData])
  // EXEC-04b: the Runs tab's Wall-clock column — this suite's execution per
  // run, from its execution history (asked only while that tab is open), in
  // the same window and release scope as the runs it sits beside. The release
  // belongs to the active project: it is sent only for a suite of that project.
  const activeProjectId = useActiveProjectId()
  const release = useReleaseScope()
  const wallHistory = useSuiteExecutionHistory({
    projectId: tab === 'runs' ? suite?.project_id ?? null : null,
    suiteName: suite?.name ?? null,
    days,
    releaseIds: release && suite?.project_id === activeProjectId ? [release] : undefined,
    limit: 500,
  })
  const wallClocks = useMemo<RunWallClocks>(
    () => ({
      byRun: new Map((wallHistory.data?.points ?? []).map((point) => [point.run_id, point])),
      loading: wallHistory.isLoading,
      failed: Boolean(wallHistory.error),
    }),
    [wallHistory.data, wallHistory.isLoading, wallHistory.error],
  )
  const catalogEmpty = casesData !== undefined && cases.length === 0
  // Run-level aggregates for the same suite so an EMPTY catalog can tell
  // "this suite has truly never ingested anything" from "runs landed but
  // per-test rows were not persisted" (the JUnit-XML run-summary /
  // live-buffer-eviction case). Mirrors the wording used by
  // ``/test-management?tab=Test+Suites``. Asked only when the catalog is
  // empty: a populated catalog needs no diagnosis.
  //
  // Deliberately NOT release-scoped. The comparison below is against an
  // unscoped list of test cases, and "did ingestion drop the per-test rows?"
  // is not a per-release question. Letting the global release filter zero
  // these totals would retract the warning whenever the reader happened to
  // have a release selected the suite has no runs in — the filter would hide
  // an ingestion bug instead of narrowing a result.
  const { data: suiteSummary } = useSuiteDetail(catalogEmpty ? suite?.name ?? null : null, 30, {
    releaseScoped: false,
    projectId: suite?.project_id,
  })
  const runLevelExecutions = suiteSummary?.summary?.total_executions ?? 0
  const runLevelUnique = suiteSummary?.summary?.unique_tests ?? 0
  const [moveTarget, setMoveTarget] = useState<CanonicalTestCase | null>(null)
  // Selection lives in a Set keyed by canonical id. Surface as an array
  // to the modal but a Set is the right shape for O(1) "is selected"
  // lookups in the row render.
  const [tickedIds, setSelectedIds] = useState<Set<string>>(new Set())
  // A tick counts only while its case is listed: one that was moved away must not be moved again with the rest.
  const selectedIds = useMemo(() => {
    const listed = new Set(cases.map((c) => c.id))
    return new Set(Array.from(tickedIds).filter((id) => listed.has(id)))
  }, [cases, tickedIds])
  const [bulkOpen, setBulkOpen] = useState(false)
  // W27b PAN-05: a row's Move opens under its row, the bulk Move right above
  // the tests table; one of them at a time (the table's slot asks before a
  // changed target is replaced).
  const moveSlot = useInlineSlot()
  // W13 TCL-07: Edit suite opens right under the page header (its own slot).
  const headerSlot = useInlineSlot()

  const siblingSuites = useMemo(() => {
    if (!suite || !allSuites?.items) return []
    return allSuites.items.filter((s) => s.project_id === suite.project_id)
  }, [allSuites, suite])
  const noTargets = allSuitesError && !allSuites ? 'Could not load the suites. Reload the page to try again.' : 'No other suites available'

  const stats = useMemo(() => {
    const byFingerprint = new Map<string, SuiteDetailTestCase>()
    for (const row of detail?.test_cases ?? []) byFingerprint.set(row.test_fingerprint, row)
    return byFingerprint
  }, [detail])

  if (suiteLoading) return <LoadingSpinner size="lg" />
  if (suiteError || !suite) {
    const gone = !suiteError || describeLoadError(suiteError).kind === 'not_found'
    if (gone) return <EmptyState title="Suite not found" description="It may have been deleted." />
    if (!suite) return <DataUnavailable error={suiteError} onRetry={() => mutateSuite()} />
  }

  const summary = detail?.summary
  const recentRuns = detail?.recent_runs ?? []
  const windowHasRuns = (summary?.total_executions ?? 0) > 0 || recentRuns.length > 0
  const statsCapped = (detail?.test_cases?.length ?? 0) >= SUITE_DETAIL_ROW_CAP
  const noRunTitle = `Not run in the last ${days} days`

  // Hard cap mirrors the backend's BULK_LINK_MAX_IDS so the action bar
  // can disable / warn before the user fires a doomed request. Users
  // who hit this should split the selection.
  const BULK_LINK_MAX = 200

  function toggleOne(id: string) {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
    // Nothing selected, nothing to move: the bulk form goes with the bar.
    if (selectedIds.size === 1 && selectedIds.has(id)) setBulkOpen(false)
  }

  function toggleAll() {
    const allSelected = cases.length > 0 && cases.every((c) => selectedIds.has(c.id))
    if (allSelected) {
      setSelectedIds(new Set())
      setBulkOpen(false)
    } else {
      setSelectedIds(new Set(cases.map((c) => c.id)))
    }
  }

  function clearSelection() {
    setSelectedIds(new Set())
    setBulkOpen(false)
  }

  function openMove(canonical: CanonicalTestCase) {
    if (moveTarget?.id === canonical.id) return
    moveSlot.guard(() => {
      setBulkOpen(false)
      setMoveTarget(canonical)
    })
  }

  function openBulkMove() {
    if (bulkOpen) return
    moveSlot.guard(() => {
      setMoveTarget(null)
      setBulkOpen(true)
    })
  }

  const tabs: TabItem<SuiteTab>[] = [
    { id: 'tests', label: TAB_LABEL.tests, count: casesData ? cases.length : undefined },
    { id: 'runs', label: TAB_LABEL.runs, count: detail ? recentRuns.length : undefined },
    { id: 'charts', label: TAB_LABEL.charts },
  ]

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title={suite.is_default ? `${suite.name} (default)` : suite.name}
        subtitle={suite.description || undefined}
        helpTopic={helpTopicParam('/suites')}
        overflow={[{ label: 'All suites', href: '/suites', icon: <ArrowLeft className="h-4 w-4" /> }]}
        tabs={<Tabs items={tabs} value={tab} onChange={setTab} ariaLabel="Suite sections" />}
        actions={canEdit ? (
          <button type="button" onClick={() => headerSlot.open('edit')} className="btn-secondary btn-sm">
            Edit suite
          </button>
        ) : undefined}
      />

      {canEdit && headerSlot.openKey === 'edit' && (
        <SuiteEditForm
          suite={suite}
          slot={headerSlot}
          onClose={() => headerSlot.close()}
          onSaved={() => headerSlot.close()}
        />
      )}

      {/* One toolbar row: the window every tab reads (the page is one suite, so no suite filter). */}
      <div data-toolbar="" className="flex flex-wrap items-center gap-3">
        <WindowPicker />
      </div>

      {/* The window's totals for the suite. Nothing ran in the window: no
          strip (a row of zeros would read as a measured 0 %). */}
      {(detailLoading || windowHasRuns) && (
        <KpiStrip>
          {[
            <MetricCard
              key="tests"
              title="Tests run"
              hint="Unique tests that ran in the window (the Tests tab counts the whole catalog)"
              loading={detailLoading}
              metric={{ value: summary?.unique_tests ?? 0 }}
            />,
            <MetricCard
              key="executions"
              title="Executions"
              loading={detailLoading}
              metric={{ value: summary?.total_executions ?? 0 }}
            />,
            <MetricCard
              key="pass-rate"
              title="Pass rate"
              hint="Passed over evaluated executions (skipped excluded)"
              loading={detailLoading}
              metric={{ value: summary?.pass_rate != null ? `${Number(summary.pass_rate).toFixed(1)}%` : '—' }}
            />,
            <MetricCard
              key="failed"
              title="Failed"
              hint="Executions that failed or broke"
              loading={detailLoading}
              metric={{ value: summary?.failed ?? 0 }}
            />,
            <MetricCard
              key="duration"
              title="Avg duration"
              loading={detailLoading}
              metric={{ value: formatSuiteDuration(summary?.avg_duration_ms) }}
            />,
          ]}
        </KpiStrip>
      )}

      <div role="tabpanel" aria-label={TAB_LABEL[tab]} data-tab-panel={tab} className="min-w-0">
        {tab === 'tests' && (
          casesLoading ? (
            <LoadingSpinner />
          ) : casesError && !casesData ? (
            <DataUnavailable error={casesError} onRetry={() => mutateCases()} />
          ) : cases.length === 0 && (runLevelExecutions > 0 || runLevelUnique > 0) ? (
            <div className="rounded border border-[var(--status-broken-bd)]/30 bg-[var(--status-broken-bg)]/5 px-4 py-3 text-sm text-[var(--status-broken-ink)]">
              <p className="font-medium">
                {runLevelUnique || runLevelExecutions} test{(runLevelUnique || runLevelExecutions) === 1 ? '' : 's'} reported by recent runs, but per-test rows are missing for this suite.
              </p>
              <p className="mt-1 text-xs text-[var(--status-broken-ink)]/80">
                This happens when the SDK doesn&apos;t emit <code className="font-mono">test_result</code> events,
                the upload was a run-level summary (e.g. JUnit XML with no <code className="font-mono">&lt;testcase&gt;</code> elements),
                or the live buffer evicted before persistence. Re-run the suite to populate detail rows, or
                {' '}
                <button
                  type="button"
                  onClick={() => setTab('charts')}
                  className="underline decoration-dotted underline-offset-2 hover:text-[var(--status-broken-ink)]"
                >
                  open the Charts tab
                </button>
                {' '}
                to see the run-level totals.
              </p>
            </div>
          ) : cases.length === 0 ? (
            <EmptyState
              title="No test cases in this suite"
              description="Ingest a run that tags tests with this suite name, or move existing cases here from another suite."
            />
          ) : (
            <div className="space-y-2">
              {/* The bulk Move, right above the tests table (the bar stays where it is). */}
              {canEdit && bulkOpen && selectedIds.size > 0 && (
                <BulkMoveModal
                  selectedCount={selectedIds.size}
                  selectedIds={Array.from(selectedIds)}
                  currentSuiteId={suite.id}
                  candidates={siblingSuites}
                  noTargets={noTargets}
                  slot={moveSlot}
                  onClose={() => setBulkOpen(false)}
                  onMoved={() => {
                    // Cases that resolved are gone from this suite now; missing
                    // ids never resolved on the server either. Clear the whole
                    // selection — re-selecting from the refreshed list is one
                    // click. Keeping stale ids in selection state is the
                    // worse-of-two-evils.
                    clearSelection()
                    refreshSuites()
                  }}
                />
              )}
              <SuiteTestsTable
                cases={cases}
                stats={stats}
                noRunTitle={noRunTitle}
                canEdit={canEdit}
                selectedIds={selectedIds}
                onToggleOne={toggleOne}
                onToggleAll={toggleAll}
                onMove={openMove}
                belowRow={(c) => moveTarget?.id === c.id ? (
                  <InlineRowSection colSpan={canEdit ? 9 : 8}>
                    <MoveModal
                      canonical={moveTarget}
                      currentSuiteId={suite.id}
                      candidates={siblingSuites}
                      noTargets={noTargets}
                      slot={moveSlot}
                      onClose={() => setMoveTarget((current) => (current?.id === c.id ? null : current))}
                      onMoved={() => refreshSuites()}
                    />
                  </InlineRowSection>
                ) : null}
              />
              {/* The run columns are the window's analytics: say when they
                  could not be read, or cover only part of the catalog. */}
              {detailError ? (
                <p data-stats-note="" className="text-xs text-[var(--status-failed-ink)]">
                  Run statistics could not be loaded: the pass rate, executions, duration and latest result columns are empty.
                </p>
              ) : statsCapped ? (
                <p data-stats-note="" className="text-xs text-[var(--color-text-muted)]">
                  Run statistics cover the {SUITE_DETAIL_ROW_CAP} tests with the most failures in the last {days} days.
                </p>
              ) : null}
            </div>
          )
        )}

        {tab === 'runs' && (
          detailLoading ? (
            <LoadingSpinner />
          ) : detailError ? (
            <EmptyState title="Could not load the suite's runs" description="Check the console for errors or try again" />
          ) : recentRuns.length === 0 ? (
            <EmptyState title="No runs in this window" description={`No run of this suite in the last ${days} days.`} />
          ) : (
            <RecentRunsTable runs={recentRuns} primary wallClocks={wallClocks} />
          )
        )}

        {tab === 'charts' && (
          <Suspense fallback={<div className="flex h-64 items-center justify-center"><LoadingSpinner size="lg" /></div>}>
            <SuiteChartsPanel suiteName={suite.name} days={days} projectId={suite.project_id} />
          </Suspense>
        )}
      </div>

      {/* Sticky bulk-action bar — visible only when the user has at least
          one row selected (on the Tests tab, where the rows are).
          Positioned at the bottom of the viewport so long lists keep both
          the selection counter + action button accessible without
          scrolling back up. */}
      {canEdit && tab === 'tests' && selectedIds.size > 0 && (
        <div
          role="region"
          aria-label="Bulk actions"
          className="fixed bottom-4 left-1/2 z-40 -translate-x-1/2 rounded-full bg-[var(--color-bg)] px-4 py-2 shadow-lg ring-1 ring-[var(--color-border)]"
        >
          <div className="flex items-center gap-3 text-sm">
            <span className="text-[var(--color-text)]">
              {selectedIds.size} selected
              {selectedIds.size > BULK_LINK_MAX && (
                <span className="ml-1 text-[var(--status-broken-ink)]">
                  (max {BULK_LINK_MAX} per move)
                </span>
              )}
            </span>
            <button
              type="button"
              onClick={openBulkMove}
              disabled={selectedIds.size > BULK_LINK_MAX}
              className="btn-primary btn-sm inline-flex items-center gap-1"
            >
              <ArrowRightLeft className="h-3 w-3" /> Move
            </button>
            <button
              type="button"
              onClick={clearSelection}
              className="rounded px-2 py-1 text-xs text-[var(--color-text-muted)] hover:bg-[var(--color-bg-secondary)] hover:text-[var(--color-text)]"
            >
              Clear
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
