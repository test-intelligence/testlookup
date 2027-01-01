/**
 * Flaky tests (`/flaky`, UX redesign P4 item 4): one page for the flaky-test
 * job that was split over Flaky Coach (`/flaky-coach`) and Quarantine
 * (`/quarantine`), both of which now redirect here.
 *
 * Layout (`02-design-spec.md` §5 "Flaky tests"):
 *   Header  → `PageHeader` (compact, **?** = the `flaky` help topic, which
 *             owns the definition of a flaky test; Refresh re-runs the
 *             analysis) with the tabs, counts in their labels:
 *   Tabs    → Detected (default: the flaky-test list, `FlakyCoachBody`, with
 *             a recommendation column, the four-signal Flakiness score
 *             column and its Sort (W09 FLK-03), and the row action "Propose
 *             quarantine") · Proposed · Quarantined · History (the quarantine
 *             requests in each state, `QuarantineBody`; Quarantined warns
 *             past the policy's cap) · Policy (the project's quarantine
 *             lifecycle policy, `QuarantinePolicyCard`, W09 FLK-02; no count).
 * A detected test with a live request shows that state instead of the action,
 * linking to its tab. In the page (W27 PAN-04): a Detected row's details and
 * its proposal open UNDER the row (`?test=<fingerprint>` for the details),
 * and a request row's File Jira under its row. Flaky Coach's four recommendation tiles became the
 * Detected tab's filter chips; Quarantine's four stat tiles duplicated the tab
 * counts and are gone; its `window.prompt` notes are an inline form.
 *
 * Quarantine graduated in W09 (FLK-01): no Experimental badge, and the
 * `flaky_auto_quarantine` flag ships ON where nobody ever set it (migration
 * 0219). Where it is off for the project, Detected says so in one line.
 *
 * The page needs one project, as Flaky Coach did: in All Projects mode it says
 * so here (the route-scope registry declares `/flaky` single-project, and its
 * ratchet reads this page for the prompt).
 */
import { useEffect, useMemo, useState } from 'react'
import useSWR from 'swr'
import { HeartPulse, RefreshCw, ShieldAlert } from 'lucide-react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import Tabs from '@/components/ui/Tabs'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import DataUnavailable from '@/components/ui/DataUnavailable'
import AllReleasesBadge from '@/components/ui/AllReleasesBadge'
import ProjectRequiredEmptyState from '@/components/ui/ProjectRequiredEmptyState'
import { useTabParam } from '@/components/ui/useTabParam'
import { helpTopicParam } from '@/components/help/helpTopics'
import ProposeQuarantineModal from '@/components/quarantine/ProposeQuarantineModal'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { usePermissions } from '@/hooks/usePermissions'
import { useSlotCloser } from '@/hooks/useSlotCloser'
import { useFeatureFlagStatus } from '@/hooks/useFeatureFlags'
import { useQuarantineList, useQuarantineStats } from '@/hooks/useFlakyQuarantine'
import { testHealthService, type FlakyCoachEntry, type FlakyCoachResponse } from '@/services/testHealthService'
import type { FlakyQuarantineRead } from '@/services/flakyQuarantineService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { FlakyCoachBody } from './FlakyCoachPage'
import { QuarantineBody } from './QuarantinePage'
import QuarantinePolicyCard from './flaky/QuarantinePolicyCard'
import {
  QUARANTINE_VIEW_STATUSES,
  flakySubtitle,
  isLiveQuarantine,
  quarantineCounts,
  type QuarantineView,
} from './flaky/flakyModel'

const FLAKY_TABS = ['detected', 'proposed', 'quarantined', 'history', 'policy'] as const
type FlakyTab = (typeof FLAKY_TABS)[number]

const VIEW_OF_TAB: Record<Exclude<FlakyTab, 'detected' | 'policy'>, QuarantineView> = {
  proposed: 'proposals',
  quarantined: 'active',
  history: 'history',
}

/** The analysis window and list size Flaky Coach always used (`useFlakyCoach`'s defaults, and its SWR key). */
const COACH_DAYS = 30
const COACH_LIMIT = 50

export default function FlakyTestsPage() {
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  if (activeProjectId === ALL_PROJECTS_ID || !activeProjectId) {
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Flaky tests"
          subtitle="Select a specific project to see its flaky tests"
          helpTopic={helpTopicParam('/flaky')}
        />
        <ProjectRequiredEmptyState
          icon={<HeartPulse className="h-10 w-10" />}
          description="Flaky tests are analysed one project's history at a time."
        />
      </div>
    )
  }
  return <FlakyTests projectId={activeProjectId} />
}

function FlakyTests({ projectId }: { projectId: string }) {
  const [tab, setTab] = useTabParam(FLAKY_TABS, 'detected')
  const { canAccessManagement: canPropose, isQaEngineer: canRefresh } = usePermissions()
  // Every quarantine endpoint answers 503 while this flag is off, so a
  // proposal is offered only when it can be made. It was offered on every row
  // and the dialog just stayed open on "Flaky auto-quarantine is disabled"
  // (browser E2E pass, 2026-10-08). Unknown (in flight) offers nothing yet.
  const quarantineOn = useFeatureFlagStatus('flaky_auto_quarantine')

  // The same key as `useFlakyCoach` (one cache entry), read here with its
  // `error`, so a failed analysis renders as unavailable, not as "no flaky tests".
  const {
    data: coach,
    error: coachError,
    isLoading,
    mutate: refreshCoach,
  } = useSWR<FlakyCoachResponse>(
    `flaky-coach-${projectId}-${COACH_DAYS}`,
    () => testHealthService.getFlakyCoach(projectId, COACH_DAYS, COACH_LIMIT),
    { revalidateOnFocus: false },
  )
  const { stats, refresh: refreshStats } = useQuarantineStats(projectId)
  // Live requests (the Proposed and Quarantined tabs' list, one cache entry):
  // a detected test that already has one shows its state, not the action.
  const { requests: live, refresh: refreshLive } = useQuarantineList({ projectId, liveOnly: true })
  const liveByFingerprint = useMemo(() => {
    const map = new Map<string, FlakyQuarantineRead>()
    for (const row of live) if (isLiveQuarantine(row.status)) map.set(row.test_fingerprint, row)
    return map
  }, [live])

  const [refreshing, setRefreshing] = useState(false)
  const [refreshedAt, setRefreshedAt] = useState<{ projectId: string; at: string } | null>(null)
  // W27 PAN-04: the proposal opens under its Detected row (`${fingerprint}:propose`), one per table;
  // opening another row's while a reason is typed asks first.
  const proposeSlot = useInlineSlot<string>()
  const closePropose = useSlotCloser(proposeSlot)
  // The form lives under its Detected row: another tab takes it away (as Cancel would).
  const closeAnyProposal = proposeSlot.close
  useEffect(() => {
    if (tab !== 'detected') closeAnyProposal()
  }, [tab, closeAnyProposal])

  const handleRefresh = async () => {
    setRefreshing(true)
    try {
      const result = await testHealthService.refreshFlakyCoach(projectId, COACH_DAYS)
      const found = result.flaky_tests_found
      toast.success(`Found ${found} flaky test${found === 1 ? '' : 's'}`)
      await refreshCoach()
      setRefreshedAt({ projectId, at: new Date().toISOString() })
    } catch {
      // The API client already toasted the server's reason; the old text here
      // blamed the role for every failure, a 500 included.
    } finally {
      setRefreshing(false)
    }
  }

  const counts = quarantineCounts(stats)
  const tabs = [
    { id: 'detected' as const, label: 'Detected', count: coach?.entries.length },
    { id: 'proposed' as const, label: 'Proposed', count: counts.proposals },
    { id: 'quarantined' as const, label: 'Quarantined', count: counts.active },
    { id: 'history' as const, label: 'History', count: counts.history },
    // W09 FLK-02: the project's quarantine policy (a setting, so no count).
    { id: 'policy' as const, label: 'Policy' },
  ]

  function rowAction(entry: FlakyCoachEntry) {
    const request = liveByFingerprint.get(entry.test_fingerprint)
    if (request) {
      const proposed = QUARANTINE_VIEW_STATUSES.proposals.includes(request.status)
      return (
        <button
          type="button"
          onClick={() => setTab(proposed ? 'proposed' : 'quarantined')}
          className="text-xs text-[var(--color-accent-ink)] hover:underline"
          title={`A quarantine request for this test is ${request.status.replace(/_/g, ' ').toLowerCase()}`}
        >
          {proposed ? 'Proposed' : 'Quarantined'} ›
        </button>
      )
    }
    if (!canPropose || quarantineOn !== true) return <span className="text-xs text-[var(--color-text-faint)]">—</span>
    return (
      <button
        type="button"
        onClick={() => proposeSlot.open(`${entry.test_fingerprint}:propose`)}
        className="btn-ghost inline-flex items-center gap-1 text-xs"
      >
        <ShieldAlert className="h-3.5 w-3.5" aria-hidden />
        Propose quarantine
      </button>
    )
  }

  function belowRow(entry: FlakyCoachEntry) {
    const key = `${entry.test_fingerprint}:propose`
    if (proposeSlot.openKey !== key) return null
    return (
      <ProposeQuarantineModal
        prefill={{
          project_id: projectId,
          test_fingerprint: entry.test_fingerprint,
          test_name: entry.test_name,
          suite_name: entry.suite_name,
          fail_count: entry.failed_runs,
        }}
        source="flaky-tests"
        slot={proposeSlot}
        onClose={() => {
          closePropose(key)
          // Closed after a proposal too: the row's state and the Proposed
          // count come from these two keys.
          void refreshLive()
          void refreshStats()
        }}
      />
    )
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Flaky tests"
        subtitle={flakySubtitle(coach)}
        // The quarantine tabs open the topic on its quarantine section.
        helpTopic={helpTopicParam(tab === 'detected' ? '/flaky' : '/quarantine')}
        actions={
          <>
            {/* Neither half is one release's: the analysis is the project's
                last 30 days, and a quarantine request is a standing decision
                about a test (the endpoints take no release). */}
            <AllReleasesBadge reason="Flaky tests are analysed over the project's last 30 days, and a quarantine request is a standing decision about a test, not about one release's runs." />
            {canRefresh && (
              <button
                type="button"
                onClick={() => void handleRefresh()}
                disabled={refreshing}
                className="btn-secondary text-sm flex items-center gap-2"
                title="Re-run the flaky-test analysis over the last 30 days"
              >
                <RefreshCw className={clsx('h-4 w-4', refreshing && 'animate-spin')} />
                {refreshing ? 'Refreshing…' : 'Refresh'}
              </button>
            )}
          </>
        }
        tabs={<Tabs ariaLabel="Flaky tests" items={tabs} value={tab} onChange={setTab} />}
      />

      {tab === 'detected' ? (
        coachError ? (
          <DataUnavailable error={coachError} onRetry={() => void refreshCoach()} />
        ) : isLoading && !coach ? (
          <div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>
        ) : (
          <>
            <div>
              <p data-flaky-freshness="" className="text-xs leading-tight text-[var(--color-text-muted)]" role="status">
                {refreshedAt?.projectId === projectId
                  ? `Analysis refreshed at ${refreshedAt.at}.`
                  : coach?.analysis_as_of
                    ? `Cached analysis as of ${coach.analysis_as_of}. Newer results may change this list.`
                    : 'Analysis timestamp unavailable. These results may be cached.'}
                {' '}{canRefresh ? 'Refresh re-evaluates the last 30 days.' : 'Ask a QA engineer to refresh the analysis.'}
              </p>
              {quarantineOn === false && canPropose && (
                // One line at 1280 and 1440 (11 px: the longer W09 copy measured
                // ~1010 px at 12 px in a Verdana-wide face, over the 976 px box
                // at 1280; the page has no height to spare for a second line).
                <p data-quarantine-off="" className="text-2xs text-[var(--color-text-muted)]">
                  Quarantine is off for this project, so no test can be proposed for it. Its flag,{' '}
                  <code className="font-mono">flaky_auto_quarantine</code> in Admin → System → Feature flags, is switched off
                  or limited to other projects.
                </p>
              )}
            </div>
            <FlakyCoachBody
              entries={coach?.entries ?? []}
              renderAction={rowAction}
              actionLabel="Quarantine"
              renderBelowRow={belowRow}
            />
          </>
        )
      ) : tab === 'policy' ? (
        <QuarantinePolicyCard projectId={projectId} canEdit={canPropose} activeCount={counts.active} />
      ) : (
        <QuarantineBody view={VIEW_OF_TAB[tab]} projectId={projectId} primary />
      )}
    </div>
  )
}
