import { Suspense, useEffect, useState } from 'react'
import { useNavigate, useParams, useSearchParams, Link } from 'react-router-dom'
import { isRestorableReleaseId } from '@/store/releaseStore'
import {
  AlertTriangle, CheckCircle, HelpCircle, Shield, XCircle, Zap,
  History, ExternalLink, FileDown, Share2,
} from 'lucide-react'
import toast from 'react-hot-toast'
import { clsx } from 'clsx'
import PageHeader from '@/components/ui/PageHeader'
import SuiteBadge from '@/components/ui/SuiteBadge'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import EmptyState from '@/components/ui/EmptyState'
import Tabs from '@/components/ui/Tabs'
import { useTabParam } from '@/components/ui/useTabParam'
import { SectionErrorBoundary } from '@/components/ui/SectionErrorBoundary'
import CriticalityMatrix from '@/components/ai/CriticalityMatrix'
import WorkflowTimeline from '@/components/workflow/WorkflowTimeline'
import Disclosure from '@/components/ui/Disclosure'
import { helpTopicParam } from '@/components/help/helpTopics'
import { useReleaseCouncil } from '@/hooks/useReleaseCouncil'
import OverrideDecisionForm from '@/components/release/OverrideDecisionForm'
import { noStoredDecisionReason } from '@/components/release/overridePrerequisite'
import ShareReportDialog from '@/components/reports/ShareReportDialog'
import { deepInvestigationAvailability, useAIConfig, isLLMAvailable } from '@/hooks/useAIConfig'
import { usePermissions } from '@/hooks/usePermissions'
import type { OverrideAuditEntry, ReleaseCouncilDecision } from '@/services/releaseCouncilService'
import { useRuns } from '@/hooks/useRuns'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { buildReleaseGateWorkflow } from '@/components/workflow/workflowPresets'
import { useProjectChangeRedirect } from '@/hooks/useProjectChange'
import { useReleaseChangeRedirect } from '@/hooks/useReleaseChangeRedirect'
import { useReleaseGate } from '@/hooks/useReleaseGate'
import { useReleaseScope } from '@/hooks/useReleaseScope'
import ReleaseVerdictStrip from '@/components/releaseGate/ReleaseVerdictStrip'
import { describeDowngrade } from '@/utils/passRateBands'
import { isRunInProgress } from '@/utils/runPassRate'
import RingGauge from '@/components/charts/RingGauge'
import { bandsTone, formatGaugeNumber, type GaugeBands } from '@/components/charts/gaugeBar.model'
import { RISK_SCORE_BANDS, riskBands, scoreDirectionText } from '@/components/charts/scoreScale'
import RunPicker from '@/components/runs/RunPicker'
import StatusBadge from '@/components/ui/StatusBadge'
import { GateContextPending } from '@/components/reports/catalogue/GateContextHeader'
import { lazyWithRetry } from '@/utils/lazyWithRetry'
import { formatCompactDateTime, formatDay } from '@/utils/formatters'
import { runName, runSeqLabel } from '@/utils/formatters'
import { DECISION_LABEL, decisionLabel } from '@/components/ui/statusVocabulary'
import { policyWordsIn } from '@/content/labels'
import {
  describeBandHold,
  describeDecidingRule,
  describeVerdictThresholds,
  rulesNotChecked,
  verdictThresholds,
  type AnalysisChanged,
  type BandFloor,
} from './releaseGateModel'

/**
 * The catalogue's "Context" group (VIZ-408), in its own chunk: it arrives
 * after the verdict it sits below. A stale chunk (a tab opened before a
 * deploy) reloads the page once, like a route's.
 */
const GateCatalogue = lazyWithRetry(() => import('@/components/reports/catalogue/GateCatalogue'))

const HELP_TOPIC = helpTopicParam('/release-gate')

type Recommendation = 'GO' | 'NO_GO' | 'CONDITIONAL_GO' | 'PENDING'

// The decided words are the one vocabulary's (W29a UIX-03): Go / Conditional / No-Go.
const REC_CONFIG: Record<Recommendation, { label: string; colour: string; bg: string; icon: React.ElementType }> = {
  GO:              { label: DECISION_LABEL.go,          colour: 'text-[var(--status-passed-ink)]', bg: 'bg-[var(--status-passed-bg)]/20 border-[var(--status-passed-bd)]/30', icon: CheckCircle },
  NO_GO:           { label: DECISION_LABEL.no_go,       colour: 'text-[var(--status-failed-ink)]',     bg: 'bg-[var(--status-failed-bg)]/20 border-[var(--status-failed-bd)]/30',         icon: XCircle     },
  CONDITIONAL_GO:  { label: DECISION_LABEL.conditional, colour: 'text-[var(--status-broken-ink)]',   bg: 'bg-[var(--status-broken-bg)]/20 border-[var(--status-broken-bd)]/30',     icon: AlertTriangle },
  // Used when the decision has no test evidence to grade — backend can still
  // return GO/NO_GO from policy defaults, but the UI shouldn't surface a
  // verdict against zero data.
  PENDING:         { label: 'Pending',         colour: 'text-[var(--color-text-secondary)]', bg: 'bg-[var(--color-bg-secondary)]/40 border-[var(--color-border)]', icon: HelpCircle },
}

/** The verdict card lists this many blockers; the rest are one click away in Why. */
export const TOP_BLOCKERS = 3

/** The gate's sections below the verdict (UX redesign P4 item 6), `?tab=`. */
const GATE_TABS = ['why', 'context', 'history'] as const
type GateTab = (typeof GATE_TABS)[number]

/**
 * The risk arc's bands follow the verdict's own thresholds: under 20 is Go, 55 and up is No-Go, between is
 * Conditional (`criticality_service._GO_THRESHOLD` / `_NO_GO_THRESHOLD`). They were 40 and 70, so a
 * Conditional risk of 30 drew green and a No-Go risk of 60 drew amber (S-B-1). LOWER is better — the reverse
 * of a pass rate — and the direction is printed under the ring (issue 992). The edges are the one risk
 * scale's (`components/charts/scoreScale.ts`); a policy that moved the two lines passes its own.
 */
export { RISK_SCORE_BANDS }

/**
 * The kit's ring (OD-6). It replaced a hand-drawn semicircle whose track was
 * a fixed slate (`#334155`) and whose number was literally white, so on the
 * light theme the score was white on a white card. Every colour is a token
 * now, and the ring is a named meter.
 */
function RiskGauge({ score, bands = RISK_SCORE_BANDS }: { score: number; bands?: GaugeBands }) {
  return (
    <div data-risk-gauge="" data-score-edges={bands.thresholds.join(',')} className="flex shrink-0 flex-col items-center">
      <RingGauge
        value={score}
        caption="Risk score"
        format={formatGaugeNumber}
        tone={bandsTone(bands)}
        size={120}
      />
      <span data-score-direction="lower-is-better" className="text-xs text-[var(--color-text-muted)]">
        {scoreDirectionText('risk')}
      </span>
    </div>
  )
}

/** The History tab: every override of this decision, newest as the backend orders them. */
function OverrideHistory({ entries }: { entries: OverrideAuditEntry[] }) {
  if (entries.length === 0) {
    return (
      <div className="card text-sm text-[var(--color-text-muted)]">
        No overrides recorded for this decision — the recommendation above is the gate&apos;s own.
      </div>
    )
  }
  return (
    <div className="card border border-[var(--color-border)]">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--color-text)]">
        <History className="w-4 h-4 text-[var(--color-text-muted)]" />
        Override History ({entries.length})
      </h3>
      <div className="mt-3 space-y-2">
        {entries.map((entry, i) => (
          <div key={i} className="bg-[var(--color-bg-secondary)]/60 rounded-lg px-3 py-2 text-sm">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-[var(--color-text-muted)] text-xs">
                {formatCompactDateTime(entry.timestamp)}
              </span>
              <span className="text-[var(--color-text-muted)] text-xs">by {entry.actor_name ?? 'Unknown'}</span>
            </div>
            <div className="flex items-center gap-2">
              {/* D-101: "Go → No-Go", not the raw "GO → NO_GO". */}
              <span className={clsx('text-xs font-medium', REC_CONFIG[entry.before_recommendation as Recommendation]?.colour ?? 'text-[var(--color-text-muted)]')}>
                {REC_CONFIG[entry.before_recommendation as Recommendation]?.label ?? decisionLabel(entry.before_recommendation)}
              </span>
              <span className="text-[var(--color-text-faint)]">→</span>
              <span className={clsx('text-xs font-medium', REC_CONFIG[entry.after_recommendation as Recommendation]?.colour ?? 'text-[var(--color-text-muted)]')}>
                {REC_CONFIG[entry.after_recommendation as Recommendation]?.label ?? decisionLabel(entry.after_recommendation)}
              </span>
            </div>
            <p className="text-xs text-[var(--color-text-muted)] mt-1">{entry.reason}</p>
          </div>
        ))}
      </div>
    </div>
  )
}

function policyLabel(decision: ReleaseCouncilDecision): string {
  const level =
    decision.policy_level === 'hardcoded' ? 'system defaults'
      : decision.policy_level === 'system' ? 'system policy'
        : 'project policy'
  return decision.policy_version != null ? `${level} v${decision.policy_version}` : level
}

/**
 * W11 GATE-04: the council applies the pass-rate bands of the policy in force
 * NOW (`band_policy_*`, read-time), which may differ from the stored decision's
 * policy (`policy_*`) and may have moved the verdict. The response has always
 * carried both; the page names the band policy beside the stored one.
 */
type BandProvenance = {
  band_policy_id?: string | null
  band_policy_level?: string | null
  band_policy_version?: number | null
  band_downgrades?: string[] | null
}

/**
 * D-142: the quick look now evaluates with the same policy whose bands it applies. The footer still says the
 * bands applied (review F1: they can decide the verdict), as "including its pass-rate bands" when they came
 * from the policy the verdict was evaluated with, and by name when they came from another one.
 */
function bandsFromEvaluatedPolicy(decision: ReleaseCouncilDecision & BandProvenance): boolean {
  if (!decision.band_policy_level || decision.band_policy_level !== decision.policy_level) return false
  if ((decision.band_policy_version ?? null) !== (decision.policy_version ?? null)) return false
  return !decision.policy_id || !decision.band_policy_id || decision.policy_id === decision.band_policy_id
}

function bandPolicyLabel(decision: BandProvenance): string | null {
  if (!decision.band_policy_level) return null
  const level = decision.band_policy_level === 'system' ? 'system policy' : 'project policy'
  return decision.band_policy_version != null ? `${level} v${decision.band_policy_version}` : level
}

export default function ReleaseGatePage() {
  const { runId } = useParams<{ runId: string }>()
  const navigate = useNavigate()
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID
  const { council: decision, isLoading, isError, refresh } = useReleaseCouncil(runId ?? null)
  const { data: aiConfig } = useAIConfig()
  const llmMode = isLLMAvailable(aiConfig)
  const [tab, setTab] = useTabParam<GateTab>(GATE_TABS, 'why')
  // Overriding the decision is QA lead on the API
  // (`POST /release-readiness/{run}/override`); every role was offered it.
  const { isQaLead } = usePermissions()
  const canOverride = isQaLead
  const [overrideMode, setOverrideMode] = useState(false)
  // D-0007: an override needs a STORED decision (the API answers 404 without one); a quick-look
  // (synthesized) view has none, so the control is withheld and says why, as on the Analysis tab.
  // D-129: the sentence follows deep-investigation availability, so it never points at a turned-off feature.
  const overrideBlocked = decision?.synthesized ? noStoredDecisionReason(deepInvestigationAvailability(aiConfig)) : null
  // GATE-06: Share opens a dialog (layout, expiry, the run's links, revoke).
  const [shareOpen, setShareOpen] = useState(false)
  const workflow = decision ? buildReleaseGateWorkflow(decision) : null

  // D-102: landing on /release-gate/<id> in All Projects and then picking that
  // run's own project used to jump to the project's newest run. The open run
  // already belongs to the new project, so it stays.
  useProjectChangeRedirect('/release-gate', Boolean(runId), decision?.project_id)
  // W11 GATE-08a: another release in the top bar (or All releases) re-opens
  // the gate on that scope's newest finished run (the effect below picks it).
  useReleaseChangeRedirect('/release-gate', Boolean(runId))
  // The top bar's release and its recorded release-level verdict (no read
  // while no release is selected: the key is null).
  // `?release=`: a link to a release, followed by someone who cannot open the Releases page (App's RoleGuard).
  const [searchParams] = useSearchParams()
  const linked = searchParams.get('release')
  const linkedRelease = isRestorableReleaseId(linked) && linked !== 'unattributed' ? linked : null
  const scopedRelease = useReleaseScope()
  const releaseId = linkedRelease ?? scopedRelease
  // The top bar keeps its own release in `?release=` too: that one is not a link's.
  const fromLink = linkedRelease !== null && linkedRelease !== scopedRelease
  const { data: releaseGate, error: releaseGateError } = useReleaseGate(releaseId)
  const releaseStrip = releaseId ? (
    <ReleaseVerdictStrip releaseId={releaseId} linked={fromLink} gate={releaseGate} error={releaseGateError} />
  ) : null

  const { data: recentRunsData } = useRuns({ page: 1, size: 10 })

  // Issue 992: this gate is about ONE run. The page opens on the newest finished run by itself (the effect
  // below), so the header names the run and offers another one, from the same picker Run Compare uses.
  // The name is the one the subtitle prints (the decision's build, else the recent list's): the picker makes
  // no read of its own for it (the page's "no run read before Context is opened" budget, fold-release-gate).
  const openRunName = decision?.build_number
    ? `Build ${decision.build_number}`
    : runName(recentRunsData?.items.find((r) => r.id === runId), 'This run')
  const runPicker = runId ? (
    <div className="w-72" data-run-gate-picker="">
      <RunPicker
        label="Run"
        value={runId}
        onChange={(picked) => { if (picked && picked !== runId) navigate(`/release-gate/${picked}`) }}
        testId="run-gate-run"
        align="right"
        selectedLabel={openRunName}
      />
    </div>
  ) : null

  useEffect(() => {
    if (runId || isAllProjects) return
    const recent = recentRunsData?.items ?? []
    // The newest FINISHED run: the newest is often still running, and a run in
    // flight has nothing to grade (browser E2E pass: the gate opened on one at
    // "NO GO, pass rate 0.0%"). All of them running: the newest, which waits.
    const target = recent.find(run => !isRunInProgress(run.status)) ?? recent[0]
    if (target?.id) navigate({ pathname: `/release-gate/${target.id}`, search: linkedRelease ? `?release=${linkedRelease}` : '' }, { replace: true })
  }, [runId, isAllProjects, recentRunsData, navigate, linkedRelease])

  // All Projects overview
  if (!runId && isAllProjects) {
    const runs = recentRunsData?.items ?? []
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Run gate"
          subtitle="Recent runs across all projects: pick a run to see its gate decision"
          helpTopic={HELP_TOPIC}
        />
        {releaseStrip}
        {runs.length === 0 ? (
          <EmptyState
            icon={<Shield className="h-10 w-10" />}
            title="No runs found"
            description="Upload test results to generate release gate assessments."
          />
        ) : (
          <div className="card" data-primary="">
            <table className="w-full text-sm">
              <thead>
                <tr>
                  <th className="th text-left">Run</th>
                  <th className="th text-left">Build</th>
                  <th className="th text-left">Project</th>
                  <th className="th text-left">Date</th>
                  <th className="th text-left">Status</th>
                  <th className="th text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr key={run.id} className="table-row">
                    {/* S-E-3: the run's ordinal, never a slice of its id (the row links by id). */}
                    <td className="td text-[var(--color-text)] text-xs" title={run.id}>{runSeqLabel(run) ?? '—'}</td>
                    <td className="td text-[var(--color-text-secondary)] text-xs">{run.build_number ?? '—'}</td>
                    <td className="td text-[var(--color-text-muted)] text-xs">{run.project_name ?? '—'}</td>
                    <td className="td text-[var(--color-text-muted)] text-xs">
                      {run.created_at ? formatDay(run.created_at) : '—'}
                    </td>
                    <td className="td">
                      {/* Issue 992: the standard status pill and its words, never the stored value in capitals. */}
                      <StatusBadge status={run.status ?? 'unknown'} />
                    </td>
                    <td className="td text-right">
                      <button
                        onClick={() => navigate(`/release-gate/${run.id}`)}
                        className="text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] transition-colors"
                      >
                        Open run gate →
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    )
  }

  if (!runId) {
    return (
      <EmptyState
        icon={<Shield className="h-10 w-10" />}
        title="No run selected"
        description="Pick a run to see its gate decision."
      />
    )
  }

  if (isLoading) {
    return <div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>
  }

  // The run's analysis (Run Intelligence + Deep Investigation's clusters) is
  // the run page's Analysis tab since UX redesign P4.
  const analysisHref = `/runs/${runId}?tab=analysis`

  if (isError || !decision) {
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Run gate"
          subtitle={runName(recentRunsData?.items.find((r) => r.id === runId), 'this run')}
          helpTopic={HELP_TOPIC}
          actions={runPicker}
        />
        {releaseStrip}
        <EmptyState
          icon={<Shield className="h-10 w-10" />}
          title="No release decision found"
          description="Deep investigation has not been triggered for this run yet."
          action={
            <button
              onClick={() => navigate(analysisHref)}
              className="btn-primary flex items-center gap-2"
            >
              <Zap className="h-4 w-4" /> Go to Deep Investigation
            </button>
          }
        />
      </div>
    )
  }

  // A decision computed against an empty dataset (no pass_rate and no
  // dimension scores) typically falls through to GO/NO_GO from policy
  // defaults — both misleading without evidence. Render a neutral Pending
  // banner instead so the user sees "we can't grade this yet" rather than
  // a verdict that came from defaults applied to zero data.
  const hasEvidence =
    decision.pass_rate != null ||
    (decision.dimension_scores?.length ?? 0) > 0 ||
    (decision.rule_evaluations?.length ?? 0) > 0

  // The backend records WHICH input decided the verdict; "pass_rate_floor"
  // means the composite was floored rather than computed from the dimensions.
  const snapshot = (decision.input_snapshot ?? {}) as Record<string, unknown>
  const floorApplied = snapshot.verdict_driver === 'pass_rate_floor'
  // S-B-4: when the risk model raised, the agent stores a stand-in verdict at
  // risk 50 with no dimension scores. That 50 was never measured, so no ring.
  const scorerFailed = snapshot.verdict_driver === 'scorer_failed'
  const floorPct =
    typeof snapshot.no_go_floor_pct === 'number' ? snapshot.no_go_floor_pct : null
  const cfg = hasEvidence
    ? (REC_CONFIG[decision.recommendation as Recommendation] ?? REC_CONFIG.CONDITIONAL_GO)
    : REC_CONFIG.PENDING
  const Icon = cfg.icon

  // The verdict card's short list: the stored blocking issues, or — for a
  // conditional verdict with none — the conditions that stand between it and
  // a GO. Every item is the decision's own text; the full lists are in Why.
  const blockers = decision.blocking_issues
  const conditions = decision.conditions_for_go
  const cardList = blockers.length > 0
    ? { label: 'Top blockers', items: blockers }
    : conditions.length > 0 ? { label: `Conditions for ${DECISION_LABEL.go}`, items: conditions } : null

  // W11 GATE-04: the read-time band policy (no server change: the council
  // response has carried these fields since TL-2026-09-19-01-008).
  const bandProvenance = decision as ReleaseCouncilDecision & BandProvenance
  const bandLabel = bandPolicyLabel(bandProvenance)
  const bandsSamePolicy = bandsFromEvaluatedPolicy(bandProvenance)
  const bandDowngrades = Array.isArray(bandProvenance.band_downgrades) ? bandProvenance.band_downgrades : []
  // D-104: the numbers the verdict used, from the decision's own snapshot (a missing one is left out), plus
  // the pass-rate bands the gate applied at read time (review F1: they can floor the verdict).
  const bandFloor = decision as ReleaseCouncilDecision & BandFloor
  const appliedBands = bandFloor.pass_rate_bands ?? null
  const thresholdsLine = describeVerdictThresholds(decision.input_snapshot, appliedBands)
  // Issue 992: the ring's two edges are the lines this verdict was decided with (the defaults without a policy).
  const lines = verdictThresholds(decision.input_snapshot)
  const decidingRule = describeDecidingRule({ ...decision, ...bandFloor, band_downgrades: bandDowngrades })
  const bandHold = bandFloor.band_held_back
    ? describeBandHold(decision.pass_rate, bandFloor.release_readiness_band, appliedBands)
    : null
  // D-142: the policy rules a quick look had no input for.
  const uncheckedRules = decision.synthesized ? rulesNotChecked(decision.input_snapshot) : []
  // D-97: a category was corrected in this run after the stored decision read it (read-time; never on a
  // quick look, which is computed from today's categories).
  const changed = decision as ReleaseCouncilDecision & AnalysisChanged
  const analysisChanged = !decision.synthesized && changed.analysis_changed_since === true

  // Linked cluster insights, placed under the Context group whose share chart
  // summarises them.
  const clustersCard = decision.cluster_insights.length > 0 && (
    <div className="card">
      <h3 className="text-sm font-semibold text-[var(--color-text)] mb-3">Linked Failure Clusters</h3>
      <div className="space-y-2">
        {decision.cluster_insights.map((c) => (
          <div key={c.cluster_id} className="flex items-center justify-between bg-[var(--color-bg-secondary)]/60 rounded-lg px-3 py-2">
            <div className="flex-1 min-w-0">
              <p className="text-sm text-[var(--color-text-secondary)] truncate">{c.label}</p>
              <p className="text-xs text-[var(--color-text-muted)]">{c.size} tests · {c.criticality_level ?? 'unclassified'}</p>
            </div>
            <Link
              to={analysisHref}
              className="text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] shrink-0"
            >
              Details →
            </Link>
          </div>
        ))}
      </div>
    </div>
  )

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Run gate"
        subtitle={`${decision.build_number ? `Build ${decision.build_number}` : runName(recentRunsData?.items.find((r) => r.id === runId), 'this run')} — ${decision.synthesized ? "quick look from this run's results" : 'release decision'}`}
        helpTopic={HELP_TOPIC}
        actions={
          <>
            {runPicker}
            <SuiteBadge
              primary={(decision as unknown as { primary_suite_name?: string | null; suite_names?: string[] | null }).primary_suite_name}
              all={(decision as unknown as { suite_names?: string[] | null }).suite_names}
            />
            <Link
              to={analysisHref}
              className="btn-secondary text-sm flex items-center gap-2"
            >
              Run analysis <ExternalLink className="h-3.5 w-3.5" />
            </Link>
          </>
        }
        overflow={[
          {
            label: 'Export PDF',
            icon: <FileDown className="h-3.5 w-3.5" />,
            onClick: async () => {
              const { downloadPdf } = await import('@/services/reportExportService')
              downloadPdf(runId, 'executive').catch(() => toast.error('PDF export failed'))
            },
          },
          {
            label: 'Share report',
            icon: <Share2 className="h-3.5 w-3.5" />,
            onClick: () => setShareOpen(true),
            // The link is public, so the server asks for a QA lead.
            disabled: !isQaLead,
            title: isQaLead ? undefined : 'QA Lead role required',
          },
        ]}
      />

      {releaseStrip}

      {shareOpen && <ShareReportDialog runId={runId} open onClose={() => setShareOpen(false)} />}

      {decision.synthesized && (
        // Quick-look notice — the backend synthesised this view from
        // the run's aggregates because no persisted ReleaseDecision
        // exists yet (deep investigation has not run). The page is
        // still useful at a glance, but cluster insights / defect
        // breakdown / LLM narrative are blank, so we surface a CTA.
        <div
          role="status"
          className="flex items-start justify-between gap-3 rounded-lg border border-[var(--status-broken-bd)]/40 bg-[var(--status-broken-bg)]/10 px-4 py-2.5"
        >
          <div className="flex items-start gap-2 text-sm text-[var(--status-broken-ink)]">
            <Shield className="mt-0.5 h-4 w-4 flex-shrink-0 text-[var(--status-broken-ink)]" />
            <div>
              <strong className="font-semibold">Quick-look decision.</strong>{' '}
              Derived from this run&apos;s aggregates because deep investigation
              has not run yet. Cluster insights, defect breakdown, and the written
              narrative require a deep investigation pass.
            </div>
          </div>
          <button
            onClick={() => navigate(analysisHref)}
            className="btn-secondary flex-shrink-0 text-xs"
          >
            Run deep investigation
          </button>
        </div>
      )}

      {/* The verdict, first (UX redesign P4 item 6): the recommendation, the
          pass rate, the ring, the top blockers and Override — everything a
          reader needs to act, on the first screen. Why it is so is in the
          tabs below; the pipeline that produced it at the very bottom. */}
      <div data-primary="" className={clsx('card border rounded-xl p-5', cfg.bg)}>
        {/* Stacked below `sm` (VIZ-106): a 120 px ring beside the verdict does
            not fit a phone. From `sm` up it is the row it always was. */}
        <div data-verdict-row="" className="flex flex-col items-start sm:flex-row sm:items-center gap-5">
          <Icon className={clsx('w-14 h-14 shrink-0', cfg.colour)} />
          <div className="flex-1 min-w-0">
            {/* An h2: the card is the page's first section, and the sections
                below it (each tab's h3s, the Context group's) follow it in
                the outline instead of jumping from the h1. */}
            <h2 className="text-xs font-normal text-[var(--color-text-muted)] uppercase tracking-wider mb-1">Recommendation</h2>
            <p className={clsx('text-4xl font-black tracking-tight', cfg.colour)}>{cfg.label}</p>
            {!hasEvidence && (
              <p className="text-sm text-[var(--color-text-muted)] mt-1">
                No test evidence yet — verdict will compute once results land for this run.
              </p>
            )}
            {hasEvidence && decision.pass_rate != null && (
              <p className="text-sm text-[var(--color-text-muted)] mt-1">Pass rate: {decision.pass_rate.toFixed(1)}%</p>
            )}
            {/* Issue 992: the ONE rule that decided, before the list of every line the gate has. When the
                pass-rate band or a hard cap decided, this sentence is the band-hold line (it was a second
                paragraph, "Held back by the pass-rate band: …", under the thresholds). */}
            {hasEvidence && decidingRule && (
              <p
                data-deciding-rule=""
                data-band-hold={bandFloor.band_held_back ? '' : undefined}
                className="text-sm font-medium text-[var(--color-text)] mt-1"
              >
                {decidingRule}
              </p>
            )}
            {hasEvidence && thresholdsLine && (
              <p data-verdict-thresholds="" className="text-xs text-[var(--color-text-muted)] mt-1">
                {decidingRule ? 'All the lines: ' : ''}{thresholdsLine}
              </p>
            )}
            {hasEvidence && bandHold && !decidingRule && (
              <p data-band-hold="" className="text-xs text-[var(--ui-warning-ink)] mt-1">{bandHold}</p>
            )}
            {analysisChanged && (
              <p data-analysis-changed="" className="text-xs text-[var(--ui-warning-ink)] mt-1">
                A test&apos;s category was corrected after this decision
                {changed.analysis_changed_at ? ` (${formatCompactDateTime(changed.analysis_changed_at)})` : ''}.{' '}
                <Link to={analysisHref} className="underline hover:no-underline">Re-evaluate</Link> to include it.
              </p>
            )}
            {hasEvidence && decision.original_recommendation && decision.original_recommendation !== decision.recommendation && (
              <p className="text-xs text-[var(--status-broken-ink)] mt-1">
                {/* Issue 992: the verdict's word, never the stored "NO_GO (score: 35)". */}
                Before the override: {decisionLabel(decision.original_recommendation)}
                {decision.original_risk_score != null && ` (risk score ${decision.original_risk_score}, ${scoreDirectionText('risk')})`}
              </p>
            )}
            {decision.human_override && (
              <p className="text-xs text-[var(--status-broken-ink)] mt-1">
                <span className="uppercase tracking-wider">Human override applied:</span>{' '}
                <span className="text-[var(--color-text-secondary)]">{decision.human_override}</span>
              </p>
            )}
          </div>
          {hasEvidence && !scorerFailed && <RiskGauge score={decision.risk_score} bands={riskBands(lines.go, lines.noGo)} />}
          {hasEvidence && scorerFailed && (
            <p
              data-risk-not-scored=""
              className="max-w-[12rem] text-right text-sm font-medium text-[var(--ui-warning-ink)]"
            >
              Not scored: the risk model failed
            </p>
          )}
        </div>

        {/* Why the gauge can disagree with the dimension breakdown in Why.
            A run under `no_go_floor_pct` has its composite raised to the NO_GO
            floor without any dimension changing, so the page showed "60" beside
            a weighted total of 17 with nothing connecting them. The backend has
            published `verdict_driver` in `input_snapshot` all along and no code
            read it — the value-nothing-consumes pattern. */}
        {hasEvidence && floorApplied && (
          <p className="text-xs text-[var(--ui-warning-ink)] mt-3">
            Risk score raised to the No-Go floor because the pass rate is below{' '}
            {floorPct != null ? `${floorPct}%` : 'the floor'} — not derived from the
            dimension breakdown in Why.
          </p>
        )}

        {cardList && (
          <div className="mt-4">
            <p className="text-xs text-[var(--color-text-muted)] uppercase tracking-wider mb-1.5">{cardList.label}</p>
            <ul aria-label={cardList.label} className="space-y-1">
              {cardList.items.slice(0, TOP_BLOCKERS).map((item, i) => (
                <li key={i} className="flex items-start gap-2 text-sm text-[var(--color-text-secondary)]">
                  <span className={clsx('mt-0.5 shrink-0', blockers.length > 0 ? 'text-[var(--status-failed-ink)]' : 'text-[var(--status-broken-ink)]')}>
                    {blockers.length > 0 ? '✕' : '→'}
                  </span>
                  {item}
                </li>
              ))}
            </ul>
            {cardList.items.length > TOP_BLOCKERS && (
              <button
                type="button"
                onClick={() => setTab('why')}
                className="mt-1 text-xs text-[var(--color-accent-ink)] hover:underline"
              >
                {cardList.items.length - TOP_BLOCKERS} more in Why →
              </button>
            )}
          </div>
        )}

        <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-[var(--color-border)] pt-3 text-xs">
          {decision.policy_level && (
            <span className="inline-flex items-center gap-1.5 text-[var(--color-text-muted)]">
              <Shield className="w-3.5 h-3.5" />
              Evaluated with{' '}
              <span className="text-[var(--color-text)] font-medium">{policyLabel(decision)}</span>
              {bandLabel && bandsSamePolicy && (
                <span data-band-policy="">· including its pass-rate bands</span>
              )}
              {bandLabel && !bandsSamePolicy && (
                <span data-band-policy="">
                  · pass-rate bands:{' '}
                  <span className="text-[var(--color-text)] font-medium">{bandLabel}</span>
                </span>
              )}
            </span>
          )}
          {!decision.policy_level && bandLabel && (
            <span data-band-policy="" className="inline-flex items-center gap-1.5 text-[var(--color-text-muted)]">
              <Shield className="w-3.5 h-3.5" />
              Pass-rate bands:{' '}
              <span className="text-[var(--color-text)] font-medium">{bandLabel}</span>
            </span>
          )}
          {uncheckedRules.length > 0 && (
            <span data-rules-not-checked="" className="text-[var(--color-text-muted)]">
              Not checked until deep investigation runs: {uncheckedRules.join(', ')}
            </span>
          )}
          {!overrideMode && (
            <button
              type="button"
              onClick={() => setOverrideMode(true)}
              disabled={!canOverride || overrideBlocked !== null}
              title={!canOverride ? 'QA Lead role required' : overrideBlocked ?? undefined}
              className="btn-secondary ml-auto text-xs disabled:opacity-50 disabled:cursor-not-allowed"
            >
              Override decision
            </button>
          )}
          {/* D-0007: the prerequisite in words for a QA lead, as the run's Analysis tab says it. */}
          {!overrideMode && canOverride && overrideBlocked && (
            <span data-gate-blocked="" className="text-xs text-[var(--color-text-muted)]">{overrideBlocked}</span>
          )}
        </div>

        {/* W11 GATE-04: the hard caps the band policy applied (each a sentence). */}
        {bandDowngrades.length > 0 && (
          <ul data-band-downgrades="" aria-label="Pass-rate band downgrades" className="mt-2 space-y-0.5 text-xs text-[var(--color-text-secondary)]">
            {bandDowngrades.map((token) => (
              <li key={token}>{describeDowngrade(token)}</li>
            ))}
          </ul>
        )}

        {/* The shared override control (GATE-01): the run page's Analysis
            banner renders the same form, through the same endpoint. */}
        {overrideMode && canOverride && !overrideBlocked && (
          <OverrideDecisionForm
            className="mt-3"
            runId={runId}
            onApplied={async () => {
              setOverrideMode(false)
              await refresh()
            }}
            onCancel={() => setOverrideMode(false)}
          />
        )}
      </div>

      <Tabs
        ariaLabel="Release gate sections"
        value={tab}
        onChange={setTab}
        items={[
          { id: 'why', label: 'Why' },
          { id: 'context', label: 'Context' },
          { id: 'history', label: 'History', count: decision.override_audit.length },
        ]}
      />

      {tab === 'why' && (
        <div data-tab-panel="why" className="space-y-4">
          {(blockers.length > 0 || conditions.length > 0) && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* Blocking issues, in full (the card above lists the first few) */}
              {blockers.length > 0 && (
                <div className="card">
                  <h3 className="text-sm font-semibold text-[var(--color-text)] mb-3 flex items-center gap-2">
                    <XCircle className="w-4 h-4 text-[var(--status-failed-ink)]" />
                    Blocking Issues
                  </h3>
                  <ul className="space-y-2">
                    {blockers.map((issue, i) => (
                      <li key={i} className="flex items-start gap-2 text-sm text-[var(--color-text-secondary)]">
                        <span className="text-[var(--status-failed-ink)] mt-0.5 shrink-0">✕</span>
                        {issue}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Conditions for go */}
              {conditions.length > 0 && (
                <div className="card">
                  <h3 className="text-sm font-semibold text-[var(--color-text)] mb-3 flex items-center gap-2">
                    <Zap className="w-4 h-4 text-[var(--status-broken-ink)]" />
                    Conditions for {DECISION_LABEL.go}
                  </h3>
                  <ul className="space-y-2">
                    {conditions.map((cond, i) => (
                      <li key={i} className="flex items-start gap-2 text-sm text-[var(--color-text-secondary)]">
                        <span className="text-[var(--status-broken-ink)] mt-0.5 shrink-0">→</span>
                        {cond}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}

          {/* Policy rule evaluations (ENT-02) */}
          {decision.rule_evaluations && decision.rule_evaluations.length > 0 && (
            <div className="card">
              <h3 className="text-sm font-semibold text-[var(--color-text)] mb-3 flex items-center gap-2">
                <Shield className="w-4 h-4 text-[var(--color-text-muted)]" />
                Policy Rules Evaluated
              </h3>
              <div className="space-y-1.5">
                {decision.rule_evaluations.map((ev: { rule_id: string; rule_name: string; passed: boolean; action: string; message: string }) => (
                  <div key={ev.rule_id} className="flex items-center justify-between bg-[var(--color-bg-secondary)]/60 rounded-lg px-3 py-2 text-sm">
                    <div className="flex items-center gap-2">
                      <span aria-hidden="true" className={clsx('w-2 h-2 shrink-0 rounded-full', ev.passed ? 'bg-[var(--ui-success)]' : ev.action === 'BLOCK' ? 'bg-[var(--ui-danger)]' : 'bg-[var(--ui-warning)]')} />
                      <span className="text-xs text-[var(--color-text-muted)]">{ev.passed ? 'Passed' : ev.action === 'BLOCK' ? 'Blocked' : 'Warning'}</span>
                      <span className="text-[var(--color-text-secondary)]">{ev.rule_name}</span>
                    </div>
                    <span className={clsx('text-xs', ev.passed ? 'text-[var(--color-text-muted)]' : 'text-[var(--status-failed-ink)]')}>{policyWordsIn(ev.message)}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Reasoning */}
          {decision.reasoning && (
            <div className="card">
              <h3 className="text-sm font-semibold text-[var(--color-text)] mb-2">{llmMode ? 'AI Reasoning' : 'Decision Rationale'}</h3>
              <p className="text-sm text-[var(--color-text-secondary)] leading-relaxed">{decision.reasoning}</p>
            </div>
          )}

          {/* Open defects by component */}
          {decision.open_defects_by_component.length > 0 && (
            <div className="card">
              <h3 className="text-sm font-semibold text-[var(--color-text)] mb-3">Open Defects by Component</h3>
              <div className="space-y-1.5">
                {decision.open_defects_by_component.map((d) => (
                  <div key={d.component} className="flex items-center justify-between bg-[var(--color-bg-secondary)]/60 rounded-lg px-3 py-2">
                    <span className="text-sm text-[var(--color-text-secondary)]">{d.component}</span>
                    <span className="text-sm font-mono text-[var(--status-failed-ink)]">{d.count}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Risk dimensions */}
          {decision.dimension_scores.length > 0 && (
            <CriticalityMatrix
              dimensionScores={decision.dimension_scores}
              title="Risk Dimension Breakdown"
              defaultExpanded={false}
              // The decision's own run (GATE-05): "Why this score?" reads
              // that run's project policy weights, even when the URL has
              // no :runId to fall back on.
              runId={decision.run_id}
            />
          )}
        </div>
      )}

      {tab === 'context' && (
        <div data-tab-panel="context" className="space-y-4">
          {/* The catalogue's "Context" group (VIZ-408, plan 2.5): in its own
              tab below the recommendation card, directly above the cluster
              list its share chart summarises (R2-8). It is handed the run, the
              build label and the STORED clusters — never the recommendation,
              the risk score or an override — so it cannot restyle itself by
              verdict. Its own boundary: a chunk that fails to load or a
              section that throws is one error card, never the route's error
              page over the stored verdict (rule 6). Until the chunk arrives,
              its heading, note and height hold the place (R1-7). */}
          <SectionErrorBoundary message="Could not load charts">
            <Suspense
              fallback={<GateContextPending build={decision.build_number ?? runId} clusters={decision.cluster_insights} />}
            >
              <GateCatalogue runId={runId} build={decision.build_number ?? runId} clusters={decision.cluster_insights} />
            </Suspense>
          </SectionErrorBoundary>
          {clustersCard}
        </div>
      )}

      {tab === 'history' && (
        <div data-tab-panel="history">
          <OverrideHistory entries={decision.override_audit} />
        </div>
      )}

      {/* The decision flow (policy rules → cluster review → evidence → gate)
          is the mechanism behind the verdict above: collapsed, at the end. */}
      <Disclosure title="How this was decided" defaultOpen={false}>
        <WorkflowTimeline
          title="Release decision flow"
          subtitle="Policy rules, cluster review, evidence synthesis, and the final gate recommendation"
          stages={workflow?.stages ?? []}
          events={workflow?.events ?? []}
          stageOrder={workflow?.stageOrder ?? []}
          showInspector
          showEventFeed
        />
      </Disclosure>
    </div>
  )
}
