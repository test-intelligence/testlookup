/**
 * Test Runs — the page template (UX redesign P3, `02-design-spec.md` §2, §5).
 *
 * Top to bottom at 1440 x 900:
 *   Header  → title, ONE primary action (Upload report, behind the
 *             `manual_upload` flag; `/runs?upload=1` still opens it: the
 *             upload form opens IN THE PAGE right under the header, W27a
 *             PAN-03), ONE secondary (Failure signatures → the section above
 *             the table), and ⋯ (Trigger all failed, Deep all failed).
 *   Toolbar → the global WindowPicker, the status filter, the suite filter,
 *             and (FAIL-05) a search box (build, branch, CI job; a commit
 *             prefix), a branch select (one project only) and an AI-verdict
 *             select. `?q=&branch=&verdict=` carry them, so a reload or a
 *             shared link restores the view (and `/intelligence?branch=main`
 *             lands filtered: the redirect forwards its query string).
 *   Banner  → the pipeline verdict in one line (`StatusBanner`): failing
 *             builds, last green, red streak, average pass rate, and Bisect
 *             from last green.
 *   Table   → the runs table, the page's primary content (`data-primary`):
 *             selectable, each run's AI verdict (P4, D2: the retired
 *             `/intelligence` list's job; the verdict opens the run's
 *             Analysis tab), per-row Trigger / Deep / Compare, bulk actions;
 *             a failed row's signature opens the signatures section.
 *   Below   → two collapsed Disclosures: "How this score is computed" (the
 *             composite pipeline-health gauge and its four weighted dimensions:
 *             Build success 40 % / Signature diversity 15 % / Fix velocity
 *             25 % / Metadata coverage 20 %; a dimension that is not measured
 *             reads "—" and the composite re-weights the others) and "Build
 *             history" (the 14-build velocity strip, the per-build pass rate,
 *             the last green build).
 *   Signatures → the failure signatures (FAIL-03), a read-only section in
 *             the page between the banner and the table (W27a PAN-03: it was
 *             an edge side panel; the table keeps its full card width): the
 *             window's failed builds grouped by the error most of their
 *             failing tests share (`runsList/runSignatures.ts`), each group
 *             titled by that error's first line, paginated.
 *
 * Data: every section derives from one useRuns(...) window, plus two batch
 * reads (`hooks/useRunListInsights`): ONE `GET /runs/ai-verdicts` for the
 * runs on screen (the stored verdicts, never computed by the list;
 * `runsList/aiVerdict.ts`), and ONE `GET /runs/failure-signatures` for up to
 * 50 failed builds (the visible ones first, then the newest). Bisect
 * navigates to /runs/compare; per-row Trigger / Deep use the agentService
 * calls. W14 AGT-12: every bulk action (selection, all failed, deep, and
 * "Re-trigger all matching" — the list's own filter, resolved on the server)
 * is ONE server request whose job is tracked in `BulkJobProgress` above the
 * table (`?bulk_job=`). UX redesign P2: a control renders only when it does
 * something real.
 */
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  GitBranch, GitCompare, Layers, RotateCcw, Search, Stethoscope, Upload, Zap,
} from 'lucide-react'
import toast from 'react-hot-toast'
import { clsx } from 'clsx'
import EmptyState from '@/components/ui/EmptyState'
import DataUnavailable from '@/components/ui/DataUnavailable'
import PageShell from '@/components/layout/PageShell'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import PageHeader from '@/components/ui/PageHeader'
import type { OverflowItem } from '@/components/ui/OverflowMenu'
import StatusBanner, { type BannerFact, type BannerState } from '@/components/ui/StatusBanner'
import { DECISION_LABEL } from '@/components/ui/statusVocabulary'
import Disclosure from '@/components/ui/Disclosure'
import MetricCard from '@/components/ui/MetricCard'
import { Panel } from '@/components/ui/PanelHeader'
import { Table, Td, Th, ThSort, Tr } from '@/components/ui/Table'
import InlineFormSection from '@/components/ui/inPage/InlineFormSection'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { isUuid } from '@/components/ui/inPage/ids'
import BulkJobProgress from '@/components/agents/BulkJobProgress'
import {
  BULK_FILTER_CAP, bulkOutcome, confirmSentence, filterFromPage, matchingLabel,
} from '@/components/agents/bulkJobModel'
import WindowPicker, { DEFAULT_WINDOW_OPTIONS } from '@/components/ui/WindowPicker'
import SuiteBadge from '@/components/ui/SuiteBadge'
import SuiteFilterSelect from '@/components/ui/SuiteFilterSelect'
import { TimingCell } from '@/components/ui/TimingCell'
import { helpTopicParam } from '@/components/help/helpTopics'
import UploadReportModal from '@/components/runs/UploadReportModal'
import AiVerdictCell from './runsList/AiVerdictCell'
import type { AiVerdict } from './runsList/aiVerdict'
import {
  buildSignatureModel, isFailedRun, signatureCellOf, signatureRunIds,
  type SignatureGroup, type SignatureModel, type SignatureRequestState,
} from './runsList/runSignatures'
import DayStrip from '@/components/charts/DayStrip'
import GaugeBar from '@/components/charts/GaugeBar'
import Sparkline from '@/components/charts/Sparkline'
import { buildSparklineModel } from '@/components/charts/Sparkline.model'
import { countTones, type DayStripCell } from '@/components/charts/dayStrip.model'
import type { GaugeTone } from '@/components/charts/gaugeBar.model'
import ScoreMeter from '@/components/charts/ScoreMeter'
import { healthBand, scoreBandName } from '@/components/charts/scoreScale'
import { useDataFreshness } from '@/hooks/useDataFreshness'
import { useRuns } from '@/hooks/useRuns'
import { useReleaseScope } from '@/hooks/useReleaseScope'
import { useRunAiVerdicts, useRunBranches, useRunSignatures } from '@/hooks/useRunListInsights'
import { useSuiteOptions } from '@/hooks/useSuiteOptions'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { usePageSuiteFilter } from '@/hooks/usePageSuiteFilter'
import { snapToAllowed, useTimeWindowStore } from '@/store/timeWindowStore'
import { usePermissions } from '@/hooks/usePermissions'
import { deepInvestigationAvailability, useAIConfig, type DeepInvestigationAvailability } from '@/hooks/useAIConfig'
import { useFeatureEnabled } from '@/hooks/useFeatureFlags'
import agentService, { newClientToken } from '@/services/agentService'
import { pipelineActionError } from '@/services/pipelineActions'
import type { RunListFilters, TestRun, TestRunListResponse } from '@/types/runs'
import { formatNumber, shortAgo } from '@/utils/formatters'
import { runBuildLabel, runSeqLabel } from '@/utils/runOption'
import { buildCompareWithPreviousHref } from '@/utils/runComparisons'
import { aiHistoryService } from '@/services/aiHistoryService'
import { isRunInProgress, measuredRunPassRate, noPassRateReason } from '@/utils/runPassRate'

/** The page's help topic (the header's **?**). */
const HELP_TOPIC = helpTopicParam('/runs')

// ── Filters ────────────────────────────────────────────────────────────────
// The window is the toolbar's WindowPicker, bound to the global store
// (24h / 7d / 14d / 30d / 90d). "All time" (0) was a Runs-only option of the
// page's own select; the shared picker has no such window, and a stored 0
// snaps to 24h like on every other page.
const STATUS_FILTERS = ['', 'FAILED', 'PASSED', 'IN_PROGRESS'] as const
type StatusFilter = (typeof STATUS_FILTERS)[number]
const STATUS_LABELS: Record<StatusFilter, string> = {
  '':            'All statuses',
  FAILED:        'Failed',
  PASSED:        'Passed',
  IN_PROGRESS:   'In progress',
}

// FAIL-05: the AI-verdict filter (`GET /runs?recommendation=`). `none` = the
// runs whose row reads "—" (no current snapshot, or no recommendation).
const VERDICT_FILTERS = ['', 'GO', 'CONDITIONAL_GO', 'NO_GO', 'none'] as const
type VerdictFilter = (typeof VERDICT_FILTERS)[number]
const VERDICT_FILTER_LABELS: Record<VerdictFilter, string> = {
  '':             'Any verdict',
  GO:             DECISION_LABEL.go,
  CONDITIONAL_GO: DECISION_LABEL.conditional,
  NO_GO:          DECISION_LABEL.no_go,
  none:           'No verdict',
}
const isVerdictFilter = (value: string): value is VerdictFilter =>
  (VERDICT_FILTERS as readonly string[]).includes(value)

/**
 * D-30: the status filter lives in the URL too (`?status=failed`), so a reload
 * or a shared link keeps it. Read case-insensitively; an unknown value reads
 * as "All statuses".
 */
function readStatusFilter(params: URLSearchParams): StatusFilter {
  const raw = (params.get('status') ?? '').trim().toUpperCase()
  return (STATUS_FILTERS as readonly string[]).includes(raw) ? (raw as StatusFilter) : ''
}

/** The search box waits this long after the last key before it asks. */
export const SEARCH_DEBOUNCE_MS = 300

/**
 * The toolbar's URL-synced filters (`?q=&branch=&verdict=`). An unknown
 * `verdict` reads as no filter (and is dropped from the URL by the page).
 */
function readRunListFilters(params: URLSearchParams): Required<RunListFilters> {
  const verdict = params.get('verdict') ?? ''
  return {
    q: (params.get('q') ?? '').trim(),
    branch: (params.get('branch') ?? '').trim(),
    verdict: isVerdictFilter(verdict) ? verdict : '',
  }
}

// ── Verdict ────────────────────────────────────────────────────────────────
type Verdict = 'BROKEN' | 'MIXED' | 'HEALTHY' | 'PENDING'

/**
 * Issue 992: this banner describes the recent runs; it is not a release decision. It reads as a status (the
 * banner's own OK / Warning / Failing pill) and one plain sentence of counts ("12 of 20 runs failed"). Its
 * titles "Pipeline broken", "Mixed" and "Pipeline healthy" read as a second set of verdict words beside
 * Go / Conditional / No-Go, and "Pending" is what a release with no decision is called.
 */
interface VerdictTheme {
  /** The StatusBanner state that carries this state above the table. */
  banner: BannerState
  /** The pill's words where the state's own word is a verdict word ("Pending"). */
  pill?: string
  pillBg: string
  pillBd: string
  pillFg: string
  meter: string
}

const VERDICT_THEME: Record<Verdict, VerdictTheme> = {
  BROKEN: {
    banner: 'fail',
    pillBg: 'color-mix(in srgb, var(--status-failed) 16%, transparent)',
    pillBd: 'color-mix(in srgb, var(--status-failed) 30%, transparent)',
    pillFg: 'var(--status-failed-ink)',
    meter:  'var(--status-failed)',
  },
  MIXED: {
    banner: 'warn',
    pillBg: 'color-mix(in srgb, var(--status-broken) 12%, transparent)',
    pillBd: 'color-mix(in srgb, var(--status-broken) 30%, transparent)',
    pillFg: 'var(--status-broken-ink)',
    meter:  'var(--status-broken)',
  },
  HEALTHY: {
    banner: 'ok',
    pillBg: 'color-mix(in srgb, var(--status-passed) 12%, transparent)',
    pillBd: 'color-mix(in srgb, var(--status-passed) 30%, transparent)',
    pillFg: 'var(--status-passed-ink)',
    meter:  'var(--status-passed)',
  },
  PENDING: {
    banner: 'pending',
    pill:   'No runs',
    pillBg: 'var(--color-bg-secondary)',
    pillBd: 'var(--color-border)',
    pillFg: 'var(--color-text-muted)',
    meter:  'var(--color-text-muted)',
  },
}

// ── Pipeline health model ────────────────────────────────────────────────
type DimensionId = 'build_success' | 'signature_diversity' | 'fix_velocity' | 'metadata_coverage'
const WEIGHTS: Record<DimensionId, number> = {
  build_success:       0.40,
  signature_diversity: 0.15,
  fix_velocity:        0.25,
  metadata_coverage:   0.20,
}

interface DimensionScore {
  id: DimensionId
  label: string
  /** `null` = not measured: the tile reads "—" and the composite leaves it out. */
  score: number | null
  measured: boolean
  weight: number
  tone: 'good' | 'warn' | 'bad'
}

interface PipelineModel {
  composite: number
  dimensions: DimensionScore[]
  totalRuns: number
  failedRuns: number
  passedRuns: number
  inProgressRuns: number
  /** Mean pass rate over MEASURED builds; `null` when none has a result ("—", never 0 %). */
  avgPassRate: number | null
  /** Builds with a pass rate (the sparkline's points). */
  measuredRuns: number
  redStreak: number                  // consecutive failures from newest backwards
  lastGreen: TestRun | null
  /** Most recent failed run. Paired with ``lastGreen`` to populate the
   *  bisect modal (``/runs/compare?left=<green>&right=<failed>``). */
  latestFailedRun: TestRun | null
  hoursSinceLastGreen: number | null
  /** The failed builds grouped by their dominant error (FAIL-03). */
  signatures: SignatureModel
  hasMissingMetadata: boolean
  metadataCoveragePct: number
  velocityCells: DayStripCell[]      // 14 cells for the velocity strip, oldest first
  /** Per-build pass rate, OLDEST first; `null` for a build with no result yet. */
  passRateSeries: (number | null)[]
}

const isFailed = isFailedRun
function isPassed(s: string): boolean {
  return /^pass(ed)?$/i.test(s) || /success/i.test(s)
}
// One rule for "in flight" and "has a pass rate yet", shared with the
// Intelligence Hub (OD-18, `utils/runPassRate`).
const isInProgress = isRunInProgress

function buildVelocityCells(runs: TestRun[]): DayStripCell[] {
  // Take the most-recent 14 runs, oldest first. The newest build carries the
  // strip's "latest" marker: the cell a reader looks for first. With fewer
  // than 14 runs, the "no build" cells pad the OLDEST end, before the first
  // build: padded at the end they sat under "Now", newer than the newest
  // build, and End read "no build" (R2 F2).
  const recent = [...runs]
    .sort((a, b) => +new Date(b.created_at) - +new Date(a.created_at))
    .slice(0, 14)
    .reverse()
  const cells: DayStripCell[] = recent.map((r, i) => {
    const tone = isFailed(r.status) ? 'fail' : isPassed(r.status) ? 'pass' : 'none'
    return {
      key: r.id,
      label: `#${r.build_number} · ${tone === 'none' ? 'no result' : tone}`,
      tone,
      marker: i === recent.length - 1 ? 'today' : undefined,
    }
  })
  const padding: DayStripCell[] = Array.from({ length: 14 - cells.length }, (_, i) => ({
    key: `empty ${i}`,
    label: 'no build',
    tone: 'none',
  }))
  return [...padding, ...cells]
}

/**
 * The "Avg pass rate" sparkline's series: one point per build, OLDEST first
 * (the API lists runs newest first, and a sparkline reads left to right). A
 * build still running, or one that ran no tests, has no pass rate yet: it is
 * `null`, a gap in the line — never a 0 that would draw a crash nobody had.
 */
function buildPassRateSeries(runs: readonly TestRun[]): (number | null)[] {
  return [...runs]
    .sort((a, b) => +new Date(a.created_at) - +new Date(b.created_at))
    .map(measuredRunPassRate)
}

function computeRedStreak(runs: TestRun[]): number {
  // Walk newest → oldest, count consecutive failures. A build still in
  // progress has no result yet: it neither extends nor breaks the streak (it
  // broke it, and a broken pipeline read "Red streak 0 in a row" while its
  // next build ran — the UX redesign's browser E2E pass).
  const sorted = [...runs].sort((a, b) => +new Date(b.created_at) - +new Date(a.created_at))
  let streak = 0
  for (const r of sorted) {
    if (isRunInProgress(r.status)) continue
    if (isFailed(r.status)) streak++
    else break
  }
  return streak
}

function findLastGreen(runs: TestRun[]): TestRun | null {
  const sorted = [...runs].sort((a, b) => +new Date(b.created_at) - +new Date(a.created_at))
  return sorted.find(r => isPassed(r.status)) ?? null
}

function findLatestFailed(runs: TestRun[]): TestRun | null {
  // The bisect TARGET — the most recent failing run. Paired with
  // ``findLastGreen`` (the BASELINE) to form the left/right of the
  // ``/runs/compare`` query that the Bisect CTA navigates to.
  const sorted = [...runs].sort((a, b) => +new Date(b.created_at) - +new Date(a.created_at))
  return sorted.find(r => isFailed(r.status)) ?? null
}

/** Why an ``?upload=1`` deep link could not open the upload panel.
 *
 *  Originally this also reported a 'scope' reason: the panel refused to open
 *  under All Projects, and the page explained why. That explanation was not
 *  the fix it looked like — a user who clicks "Upload Report" wants to upload,
 *  and being told to go and change a selector first is still a dead end. The
 *  modal now asks for the project itself, so scope no longer blocks anything.
 *
 *  Role remains a genuine block: the backend rejects the upload with 403, so
 *  opening the panel would only lead to a failure at submit time. */
export function resolveUploadBlockedReason(input: {
  /** ``?upload=1`` present *and* the manual_upload flag on. */
  uploadRequested: boolean
  isQaEngineer: boolean
}): 'role' | null {
  if (!input.uploadRequested) return null
  if (!input.isQaEngineer) return 'role'
  return null
}

/** The Bisect CTA's target (W23b FAIL-12, D-7): the latest failing run's
 *  Changes tab with the narrowing open on its first new failure
 *  (`?tab=changes&bisect=top`) — each failing test narrowed to its OWN last
 *  pass over 200 runs of history, so a green run in this window is no longer
 *  required. Compare stays one click away on that tab. Returns null only
 *  when nothing failed (the call site toasts "everything is green"). */
export function buildBisectHref(model: {
  lastGreen: TestRun | null
  latestFailedRun: TestRun | null
}): string | null {
  if (!model.latestFailedRun) return null
  return `/runs/${encodeURIComponent(model.latestFailedRun.id)}?tab=changes&bisect=top`
}

/** The banner's Bisect label: "Bisect from last green" while the window has a
 *  green run, "Bisect the latest failure" when it has none. */
function bisectActionLabel(model: { lastGreen: TestRun | null }): string {
  return model.lastGreen ? 'Bisect from last green' : 'Bisect the latest failure'
}

function hoursSince(iso: string | null | undefined): number | null {
  if (!iso) return null
  const ms = Date.now() - new Date(iso).getTime()
  if (Number.isNaN(ms) || ms < 0) return null
  return Math.round(ms / 3600000)
}

/**
 * The window's pipeline model. `signatures` is the failure-signature grouping
 * (`buildSignatureModel` over the batch read); without it — not loaded yet —
 * Signature diversity is not measured.
 */
export function buildPipelineModel(
  runs: TestRun[],
  signatures: SignatureModel = buildSignatureModel(runs, undefined),
): PipelineModel {
  const totalRuns      = runs.length
  const failedRuns     = runs.filter(r => isFailed(r.status)).length
  const passedRuns     = runs.filter(r => isPassed(r.status)).length
  const inProgressRuns = runs.filter(r => isInProgress(r.status)).length
  // The average is over MEASURED builds only — the same builds the sparkline
  // draws. A running build or one that ran no tests has no pass rate; reading
  // it as 0 % dragged the number down while the line beside it left a gap.
  // With nothing measured the average is `null` ("—"), never 0 %.
  const passRateSeries = buildPassRateSeries(runs)
  const measuredRates  = passRateSeries.filter((v): v is number => v !== null)
  const measuredRuns   = measuredRates.length
  const avgPassRate    = measuredRuns > 0
    ? measuredRates.reduce((s, v) => s + v, 0) / measuredRuns
    : null
  const redStreak = computeRedStreak(runs)
  const lastGreen = findLastGreen(runs)
  const latestFailedRun = findLatestFailed(runs)

  // Metadata coverage — % of runs that have branch + release_name + duration.
  const withMeta = runs.filter(r => !!r.branch && !!r.release_name && (r.duration_ms ?? 0) > 0).length
  const metadataCoveragePct = totalRuns > 0 ? (withMeta / totalRuns) * 100 : 0
  const hasMissingMetadata = totalRuns > 0 && metadataCoveragePct < 80

  // Build success — straight % passed.
  const buildSuccessScore = totalRuns > 0 ? (passedRuns / totalRuns) * 100 : 0
  // Signature diversity — when failures group heavily into one error, the
  // score is LOW (one root cause masquerading as many incidents):
  // groups / grouped failed builds (clipped to 100); 0 failures = 100. Not
  // measured (`null`) while the signatures load or when none could be read.
  const signatureDiversityScore = signatures.diversityScore
  // Fix velocity — proxy: hours since last green, mapped 0h→100, 72h→0.
  const hoursSinceLastGreen = lastGreen ? hoursSince(lastGreen.created_at) : null
  const fixVelocityScore = hoursSinceLastGreen == null
    ? 0
    : Math.max(0, 100 - (hoursSinceLastGreen / 72) * 100)
  const metadataCoverageScore = metadataCoveragePct

  const dimension = (id: DimensionId, label: string, score: number | null): DimensionScore => ({
    id, label, score, measured: score !== null, weight: WEIGHTS[id], tone: toneFor(score ?? 0),
  })
  const dimensions: DimensionScore[] = [
    dimension('build_success',       'Build success',       buildSuccessScore),
    dimension('signature_diversity', 'Signature diversity', signatureDiversityScore),
    dimension('fix_velocity',        'Fix velocity',        fixVelocityScore),
    dimension('metadata_coverage',   'Metadata coverage',   metadataCoverageScore),
  ]
  // Σ score·w / Σ w over the MEASURED dimensions: an unmeasured one is left
  // out and the others re-weighted, never scored as 0.
  // With every dimension measured the weights sum to 1 and this is exactly
  // the weighted sum it always was.
  const measured = dimensions.filter((d): d is DimensionScore & { score: number } => d.score !== null)
  const weighted = measured.reduce((sum, d) => sum + d.score * d.weight, 0)
  const weightSum = measured.reduce((sum, d) => sum + d.weight, 0)
  const composite = measured.length === dimensions.length
    ? Math.round(weighted)
    : weightSum > 0 ? Math.round(weighted / weightSum) : 0

  return {
    composite, dimensions,
    totalRuns, failedRuns, passedRuns, inProgressRuns,
    avgPassRate,
    redStreak, lastGreen, latestFailedRun,
    hoursSinceLastGreen,
    signatures,
    hasMissingMetadata, metadataCoveragePct,
    velocityCells: buildVelocityCells(runs),
    passRateSeries,
    measuredRuns,
  }
}

/** A dimension's band: the one health scale (33 / 66), the same on every page (issue 992). */
function toneFor(score: number): 'good' | 'warn' | 'bad' {
  return healthBand(score)
}

/**
 * D-131: the failing state (BROKEN) needs this many FINISHED builds in the window. One
 * failed upload read "Pipeline broken · 1 of 1 builds failed"; below the floor
 * a failing window is a warning (MIXED) and the sentence says what it holds.
 */
const MIN_BUILDS_FOR_BROKEN = 3

// ─── Bulk triggers ask first (issue 981) ─────────────────────────────────────
// "Bulk trigger", "Bulk deep", "Trigger all failed" and "Deep all failed" each
// queue analysis work for many runs. The first click opens one question that names
// the count and the effect; only its confirm button sends the request.
interface PendingBulk {
  scope: 'selected' | 'failed'
  kind: 'offline' | 'deep'
  /** Fixed when the question opens, so the count asked is the count sent. */
  ids: string[]
}

const BULK_WORDS: Record<PendingBulk['scope'], Record<PendingBulk['kind'], { done: (n: number) => string; failed: string }>> = {
  selected: {
    offline: { done: (n) => `Bulk-triggered ${n} pipelines`, failed: 'Bulk trigger failed' },
    deep: { done: (n) => `Bulk-queued deep investigation for ${n} run${n === 1 ? '' : 's'}`, failed: 'Bulk deep failed' },
  },
  failed: {
    offline: { done: (n) => `Triggered ${n} failed runs`, failed: 'Trigger-all failed' },
    deep: { done: (n) => `Deep investigation queued for ${n} runs`, failed: 'Deep-all failed' },
  },
}

function bulkQuestion({ scope, kind, ids }: PendingBulk): ReactNode {
  const n = ids.length
  const which = `${formatNumber(n)} ${scope === 'selected' ? 'selected' : 'failed'} run${n === 1 ? '' : 's'}`
  return kind === 'deep'
    ? <>Start deep investigation on <strong>{which}</strong>? Each one takes longer and costs more than a standard analysis.</>
    : <>Start the analysis again for <strong>{which}</strong>? One pipeline is queued for each run.</>
}

function pickVerdict(model: PipelineModel): Verdict {
  if (model.totalRuns === 0) return 'PENDING'
  if (model.failedRuns === 0) return 'HEALTHY'
  const finished = model.totalRuns - model.inProgressRuns
  if (healthBand(model.composite) === 'bad' && finished >= MIN_BUILDS_FOR_BROKEN) return 'BROKEN'
  return 'MIXED'
}

// ── Atoms ──────────────────────────────────────────────────────────────────
function GhostBtn({
  children, onClick, title, asChildLink, disabled,
}: {
  children: React.ReactNode
  onClick?: () => void
  title?: string
  asChildLink?: string
  disabled?: boolean
}) {
  const cls = 'inline-flex items-center gap-1.5 px-2.5 py-1.5 text-sm text-[var(--color-text-muted)] hover:text-[var(--color-text)] border rounded-md transition-colors disabled:opacity-50'
  if (asChildLink) {
    return <Link to={asChildLink} className={cls} style={{ borderColor: 'var(--color-border)' }} title={title}>{children}</Link>
  }
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      disabled={disabled}
      className={cls}
      style={{ borderColor: 'var(--color-border)' }}
      onMouseEnter={(e) => !disabled && (e.currentTarget.style.borderColor = 'var(--color-border-light)')}
      onMouseLeave={(e) => (e.currentTarget.style.borderColor = 'var(--color-border)')}
    >
      {children}
    </button>
  )
}

function PrimaryBtn({
  children, onClick, title, disabled,
}: { children: React.ReactNode; onClick?: () => void; title?: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      disabled={disabled}
      className="btn-primary inline-flex items-center gap-1.5"
    >
      {children}
    </button>
  )
}

function GhostSelect<T extends string | number>({
  value, onChange, options, ariaLabel, className, title,
}: {
  value: T
  onChange: (v: T) => void
  options: { value: T; label: string }[]
  ariaLabel?: string
  className?: string
  title?: string
}) {
  return (
    <select
      aria-label={ariaLabel}
      title={title}
      value={String(value)}
      onChange={(e) => {
        const next = options.find(o => String(o.value) === e.target.value)?.value
        if (next != null) onChange(next as T)
      }}
      className={clsx('text-sm px-2.5 py-1.5 rounded-md cursor-pointer', className)}
      style={{
        background: 'var(--color-bg-secondary)',
        border: '1px solid var(--color-border)',
        color: 'var(--color-text-secondary)',
      }}
    >
      {options.map(o => <option key={String(o.value)} value={String(o.value)}>{o.label}</option>)}
    </select>
  )
}

// ── Status banner ─────────────────────────────────────────────────────────
/**
 * What the window's runs did, as one plain sentence: the banner's whole title after the state pill
 * (issue 992: no name for the state in front of it, so nothing here reads as a verdict).
 */
export function runsBannerTitle(model: PipelineModel, verdict: Verdict): string {
  // Issue 991: these numbers count runs (`totalRuns = runs.length`, one per upload), so they say "runs".
  // A build is the CI's build number, and two runs can carry the same one.
  if (verdict === 'PENDING') return 'Nothing in this window'
  if (verdict === 'HEALTHY') return `${model.totalRuns} run${model.totalRuns === 1 ? '' : 's'} passing`
  // D-131: a window this small says what it holds, not a proportion.
  if (model.totalRuns - model.inProgressRuns < MIN_BUILDS_FOR_BROKEN) {
    if (model.totalRuns === 1) return '1 run, with failures'
    return `${model.totalRuns} runs, ${model.failedRuns} with failures`
  }
  const failed = `${model.failedRuns} of ${model.totalRuns} runs failed`
  // "The same error" only when the data shows it: the primary group holds at
  // least 80 % of the failed builds the signatures grouped (two or more).
  const { groups, groupedRuns } = model.signatures
  const sharesError = verdict === 'BROKEN'
    && groups.length > 0
    && groupedRuns >= 2
    && groups[0].members.length / groupedRuns >= 0.8
  return sharesError ? `${failed} with the same error` : failed
}

/**
 * The StatusBanner's facts for the window (UX redesign P3: the banner replaces
 * the verdict card and the KPI strip that repeated it). The last green
 * build, the red streak, and the average pass rate over MEASURED builds —
 * "—", never 0 %, when no build has a result yet. No "Failing builds" fact:
 * the title already says "N of M builds failed" (or "N builds passing"), and
 * repeating it wrapped the banner onto a second line at 1280 px.
 */
function runsBannerFacts(model: PipelineModel): BannerFact[] {
  // The age in the table's own words (`shortAgo`: "5h ago", "7d ago"), never
  // a raw hour count ("172h ago").
  const lastGreen = model.lastGreen
    ? `#${model.lastGreen.build_number}${model.hoursSinceLastGreen != null ? ` · ${shortAgo(model.lastGreen.created_at)}` : ''}`
    : 'none in window'
  return [
    { label: 'Last green', value: lastGreen },
    { label: 'Red streak', value: `${model.redStreak} in a row` },
    { label: 'Avg pass rate', value: model.avgPassRate === null ? '—' : `${model.avgPassRate.toFixed(1)}%` },
  ]
}

/**
 * "How this score is computed" (a Disclosure below the table): the composite
 * pipeline-health gauge, its four weighted dimensions, and — when the reporter
 * sends no branch / release / duration — the gap the Metadata coverage
 * dimension scores.
 */
export function VerdictDetails({ model, verdict }: { model: PipelineModel; verdict: Verdict }) {
  return (
    <div className="grid gap-5" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.4fr)' }}>
      <HealthMeter model={model} verdict={verdict} />
      <div className="flex min-w-0 flex-col gap-2.5">
        <DimensionGrid dimensions={model.dimensions} />
        {model.hasMissingMetadata && (
          <p className="m-0 text-sm leading-[1.45] text-[var(--color-text-secondary)]">
            Branch, release, and duration absent on {Math.round(100 - model.metadataCoveragePct)}% of rows — the Jenkins reporter isn't sending these fields.
            {' '}<span className="text-[var(--color-text-muted)]">Cannot tell which feature branch broke things.</span>
          </p>
        )}
      </div>
    </div>
  )
}

/** Pipeline health's words for the three bands of the one health scale (`scoreScale.ts`: 33 / 66). */
const HEALTH_BAND_NAMES = ['Blocked', 'At risk', 'Stable'] as const

const VERDICT_GAUGE_TONE: Record<Verdict, GaugeTone> = {
  BROKEN: 'bad',
  MIXED: 'warn',
  HEALTHY: 'good',
  PENDING: 'neutral',
}

/** Issue 992: the one score component; the edges, the scale and "higher is better" are its own. */
export function HealthMeter({ model, verdict }: { model: PipelineModel; verdict: Verdict }) {
  // PENDING has no score: a dash and an empty track ("not measured"), never a marker parked at 0.
  return (
    <ScoreMeter
      kind="health"
      label="Pipeline health"
      score={verdict === 'PENDING' ? null : model.composite}
      bandNames={HEALTH_BAND_NAMES}
      pill={scoreBandName(model.composite, 'health', HEALTH_BAND_NAMES)}
      theme={VERDICT_THEME[verdict]}
      tone={VERDICT_GAUGE_TONE[verdict]}
      variant="marker"
    />
  )
}

function DimensionGrid({ dimensions }: { dimensions: DimensionScore[] }) {
  return (
    <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(2, 1fr)' }}>
      {dimensions.map(d => <DimensionTile key={d.id} dim={d} />)}
    </div>
  )
}

/**
 * One weighted dimension: the KPI tile's in-panel size (W29b UIX-09: MetricCard sm, the sunken well; it replaced
 * a hand-made tile on an invisible white sheen). Not measured: "—" and an empty bar, never a 0 (the composite
 * leaves it out); the label's hover says so.
 */
function DimensionTile({ dim }: { dim: DimensionScore }) {
  const measured = dim.score !== null
  return (
    <MetricCard
      size="sm"
      title={dim.label}
      hint={measured ? undefined : `${dim.label}: not measured, left out of the score`}
      note={`${Math.round(dim.weight * 100)}%`}
      metric={{ value: dim.score === null ? '—' : Math.round(dim.score) }}
      tone={measured ? dim.tone : 'neutral'}
      bar={dim.score}
      data-dimension={dim.id}
      data-dimension-measured={dim.measured ? 'true' : 'false'}
      valueData={{ 'data-dimension-value': '' }}
    />
  )
}

// ── Build history: the per-build pass rate ────────────────────────────────
/** A pass rate's fixed scale: the sparkline shows 80 → 95 as the small rise it is. */
const PASS_RATE_DOMAIN = [0, 100] as const

type Tone = 'good' | 'warn' | 'bad' | 'neutral'

/**
 * The window's average pass rate and the line it is the average of. Owner
 * decision OD-1 (Wave 2.5): a glyph draws a REAL series or nothing — every
 * build's pass rate, oldest first, a gap (never a 0) for a build with no
 * result; fewer than two measured builds draw no line.
 *
 * UX redesign P3: this was the KPI strip's "Avg pass rate" cell. The strip
 * repeated the banner, so it went; the banner states the average, and this
 * cell — in "Build history" below the table — draws where it came from.
 */
export function BuildPassRate({ model }: { model: PipelineModel }) {
  const avg = model.avgPassRate
  const tone: Tone = avg === null ? 'neutral' : avg >= 80 ? 'good' : avg >= 50 ? 'warn' : 'bad'
  const hasTrend = buildSparklineModel(model.passRateSeries) !== null
  const meta =
    avg === null ? 'not measured — no build has a result yet'
    : model.failedRuns === model.totalRuns ? 'misleading — every build still failed'
    : model.measuredRuns < model.totalRuns ? `${model.measuredRuns} of ${model.totalRuns} builds measured`
    : `${model.passedRuns} pass · ${model.failedRuns} fail`
  // The KPI tile (W29b UIX-09: MetricCard md): the value, the per-build line as its aside, the meta line as its
  // caption. The section keeps the cell's name ("Average pass rate") for the tests and the region readers.
  return (
    <section aria-label="Average pass rate" className="min-w-0">
      <MetricCard
        title="Avg pass rate"
        metric={{ value: avg === null ? '—' : `${avg.toFixed(1)}%` }}
        tone={tone}
        caption={meta}
        sparkline={hasTrend ? (
          <Sparkline
            series={model.passRateSeries}
            label="Pass rate per build, oldest first"
            domain={PASS_RATE_DOMAIN}
            format={(v) => `${v.toFixed(1)}%`}
            tone={tone}
            height={24}
            className="w-24"
          />
        ) : undefined}
      />
    </section>
  )
}

// ── Failure signatures (the side panel) ───────────────────────────────────
// Rows shown per page in the failure-signature list: a group is EXPECTED to
// be large (its premise is "many builds share one error"), so it pages.
export const SIGNATURE_ROWS_PER_PAGE = 8

/**
 * The failure signatures, in the side panel (UX redesign P3: a drill-down
 * opens beside the page instead of a card under the table; FAIL-03: the
 * failed builds grouped by the error most of their failing tests share). Each
 * group is titled by that error's first line and lists its builds; "the same
 * test fails in all of them" is said only when every member names the test.
 * Every row, paginated; a row jumps to its run in the table. Error lines and
 * test names come from CI files: they render as text, never markup.
 */
export function SignatureClusters({
  model, failed = false, onJumpToRow,
}: {
  model: SignatureModel
  /** The signatures request failed. */
  failed?: boolean
  onJumpToRow: (run: TestRun) => void
}) {
  const [sigPage, setSigPage] = useState(1)

  // Group membership changes when the project or time window changes; without
  // a reset a viewer parked on page 3 would land on an empty list.
  //
  // Adjusted during render rather than in an effect: an effect would paint the
  // stale page first and then re-render, and this repo forbids synchronous
  // setState inside useEffect (react-hooks set-state-in-effect, an error here)
  // precisely because of those cascading renders.
  const clusterKey = model.groups.map((g) => `${g.key}:${g.members.length}`).join('|')
  const [prevClusterKey, setPrevClusterKey] = useState(clusterKey)
  if (prevClusterKey !== clusterKey) {
    setPrevClusterKey(clusterKey)
    setSigPage(1)
  }

  if (model.failedRuns === 0) {
    return (
      <p className="m-0 py-6 text-center text-sm text-[var(--color-text-secondary)]">
        No failures in this window — nothing to group.
      </p>
    )
  }
  if (failed) {
    return (
      <p className="m-0 py-6 text-center text-sm text-[var(--color-text-secondary)]" data-signatures-unavailable="">
        Signatures unavailable: the request failed.
      </p>
    )
  }
  const primary = model.groups[0]
  if (!primary) {
    return (
      <p className="m-0 py-6 text-center text-sm text-[var(--color-text-muted)]" aria-busy="true">
        Grouping the failed builds by their error…
      </p>
    )
  }
  const { groups, groupedRuns, failedRuns } = model
  const primaryCount = primary.members.length
  const otherCount = groupedRuns - primaryCount
  const allRows = groups.flatMap((group, gi) => group.members.map((run) => ({ group, run, isPrimary: gi === 0 })))
  const sigPages = Math.max(1, Math.ceil(allRows.length / SIGNATURE_ROWS_PER_PAGE))
  // Clamp rather than trust state: a shrinking group can leave sigPage past
  // the end for the render that happens before the reset above.
  const safePage = Math.min(sigPage, sigPages)
  const pageRows = allRows.slice(
    (safePage - 1) * SIGNATURE_ROWS_PER_PAGE,
    safePage * SIGNATURE_ROWS_PER_PAGE,
  )
  const s = (n: number) => (n === 1 ? '' : 's')

  return (
    <div className="flex flex-col gap-3" data-signature-clusters="">
      <p className="m-0 text-sm text-[var(--color-text-secondary)]" data-signature-lead="">
        {groups.length} signature{s(groups.length)} across {groupedRuns} failed build{s(groupedRuns)}
        {groupedRuns < failedRuns && ` · grouped over the newest ${groupedRuns} of ${failedRuns} failed builds`}
      </p>
      <GaugeBar
        value={groupedRuns}
        domain={[0, groupedRuns]}
        size="sm"
        label="Failed builds by signature"
        segments={[
          { value: primaryCount, label: 'Primary signature', tone: 'bad' },
          { value: otherCount, label: 'Other signatures', tone: 'neutral' },
        ]}
      />
      <div className="flex flex-col gap-1.5">
        {pageRows.map(({ group, run, isPrimary }, i) => {
          const startsGroup = i === 0 || pageRows[i - 1].group.key !== group.key
          const item = model.itemOf.get(run.id)
          return (
            <Fragment key={run.id}>
              {startsGroup && <SignatureGroupHeader group={group} isPrimary={isPrimary} />}
              <ClusterRow run={run} isPrimary={isPrimary} onClick={() => onJumpToRow(run)} />
              {item?.capped && (
                <p className="m-0 -mt-1 pl-2.5 text-2xs text-[var(--color-text-muted)]" data-signature-capped="">
                  (grouped over {item.read} of {item.failing_tests} failing tests)
                </p>
              )}
            </Fragment>
          )
        })}
      </div>
      {groups.length > 1 && (
        <p className="text-xs m-0 italic" style={{ color: 'var(--color-text-muted)', lineHeight: 1.5 }}>
          {otherCount} failed build{s(otherCount)} carr{otherCount === 1 ? 'ies' : 'y'} a different error. Open {otherCount === 1 ? 'it' : 'them'} before counting {otherCount === 1 ? 'it' : 'them'} as a separate incident.
        </p>
      )}
      {/* Renders nothing at one page, so small groups look exactly as before. */}
      <Pagination
        page={safePage}
        pages={sigPages}
        total={allRows.length}
        onChange={setSigPage}
      />
    </div>
  )
}

/** A group's header in the panel: its error's first line, its size, and what its builds share. */
function SignatureGroupHeader({ group, isPrimary }: { group: SignatureGroup; isPrimary: boolean }) {
  const n = group.members.length
  const shared = group.sharedTests[0]
  return (
    <div className="mt-1.5 first:mt-0" data-signature-group={isPrimary ? 'primary' : 'other'}>
      <div className="flex items-baseline justify-between gap-2">
        <code
          className="min-w-0 font-mono text-xs [overflow-wrap:anywhere]"
          title={group.key}
          style={{ color: isPrimary ? 'var(--status-failed-ink)' : 'var(--status-broken-ink)' }}
        >
          {group.title}
        </code>
        <span className="shrink-0 text-xs tabular-nums text-[var(--color-text-muted)]">
          {n} build{n === 1 ? '' : 's'}
        </span>
      </div>
      {shared ? (
        <p className="m-0 mt-0.5 text-xs text-[var(--color-text-secondary)]" data-signature-shared="">
          {shared} fails with this error in all {n} builds.
        </p>
      ) : n >= 2 ? (
        <p className="m-0 mt-0.5 text-xs text-[var(--color-text-secondary)]">
          {n} builds fail with this error.
        </p>
      ) : null}
    </div>
  )
}

const passRateColor = (pct: number) =>
  pct >= 80 ? 'var(--status-passed-ink)' : pct >= 50 ? 'var(--status-broken-ink)' : 'var(--status-failed-ink)'

/**
 * A run's pass rate in the table, or "—" when it has none yet (OD-18,
 * `measuredRunPassRate`): the API sends `null` (or 0) while a run is in
 * progress, and `?? 0` drew the newest build as a red 0.0 % — the worst in
 * the window — before it had a result (the UX redesign's browser E2E pass).
 */
function RunPassRateValue({ run }: { run: TestRun }) {
  const pct = measuredRunPassRate(run)
  if (pct === null) {
    return <span className="text-[var(--color-text-muted)]" title={noPassRateReason(run) ?? undefined}>—</span>
  }
  return <span style={{ color: passRateColor(pct) }}>{pct.toFixed(1)}%</span>
}

function ClusterRow({
  run, isPrimary, onClick,
}: {
  run: TestRun
  isPrimary: boolean
  onClick: () => void
}) {
  const pct = measuredRunPassRate(run)
  const passFlex = run.passed_tests
  const failFlex = run.failed_tests
  return (
    <button
      type="button"
      onClick={onClick}
      title={`${run.passed_tests} passed, ${run.failed_tests} failed, ${run.total_tests} total`}
      className={clsx(
        'grid items-center gap-3 rounded-md px-2.5 py-2 text-left transition-colors',
        'hover:bg-[var(--color-bg-hover)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-1px] focus-visible:outline-[var(--color-accent)]',
      )}
      style={{
        gridTemplateColumns: '170px 1fr 60px 70px',
        background: isPrimary ? 'transparent' : 'color-mix(in srgb, var(--status-broken) 5%, transparent)',
      }}
    >
      <span className="text-xs tabular-nums truncate text-[var(--color-text-secondary)]">
        <strong className="text-[var(--color-text)]">#{String(run.build_number)}</strong>
        <span className="ml-1.5 font-mono text-2xs">{run.id.slice(0, 8)}</span>
      </span>
      <div className="flex h-3.5 rounded-sm overflow-hidden" style={{ background: 'var(--color-bg-secondary)' }}>
        {passFlex > 0 && <span style={{ flex: passFlex, background: 'var(--status-passed)' }} />}
        {failFlex > 0 && <span style={{ flex: failFlex, background: 'var(--status-failed)' }} />}
      </div>
      <span
        className="text-sm font-semibold tabular-nums text-right"
        style={{ color: pct === null ? 'var(--color-text-muted)' : isPrimary ? passRateColor(pct) : 'var(--status-broken-ink)' }}
      >
        {pct === null ? '—' : `${pct.toFixed(1)}%`}
      </span>
      <span
        className="eyebrow uppercase text-center px-1.5 py-0.5 rounded-full justify-self-end"
        style={{
          background: isPrimary ? 'color-mix(in srgb, var(--status-failed) 15%, transparent)' : 'color-mix(in srgb, var(--status-broken) 16%, transparent)',
          color:      isPrimary ? 'var(--status-failed-ink)' : 'var(--status-broken-ink)',
        }}
      >
        {isPrimary ? 'primary' : 'other'}
      </span>
    </button>
  )
}

// ── Runs table ────────────────────────────────────────────────────────────
/**
 * A failed, grouped row's signature (FAIL-03): a button, the way into the
 * failure-signature side panel (P3: the cluster card became a drill-down),
 * titled by its group's error. D-46: the label is the start of that error
 * (`chipLabelOf`), not a `946-cluster` hash; CSS cuts it at 7rem so the
 * table's 1280 px fit holds, and the title carries the whole error and how
 * many builds share it.
 */
function SignatureChip({
  label, title, builds, isOutlier, onOpen,
}: { label: string; title: string; builds: number; isOutlier: boolean; onOpen: () => void }) {
  const hue = isOutlier ? 'var(--status-broken)' : 'var(--status-failed)'
  // The words on the chip's own tint read the hue's -ink (>= 4.5:1 in every theme, W29a UIX-03).
  const ink = isOutlier ? 'var(--status-broken-ink)' : 'var(--status-failed-ink)'
  return (
    <button
      type="button"
      onClick={onOpen}
      title={builds > 1 ? `${title} (${builds} runs failed this way)` : title}
      aria-label={`Signature ${label}: show the failure signatures`}
      data-signature-chip=""
      className={clsx(
        'inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-2xs whitespace-nowrap hover:underline',
        isOutlier && 'italic',
      )}
      style={{
        background: `color-mix(in srgb, ${hue} 10%, transparent)`,
        border: `1px solid color-mix(in srgb, ${hue} 25%, transparent)`,
        color: ink,
      }}
    >
      <i aria-hidden style={{ width: 6, height: 6, borderRadius: 999, background: 'currentColor', flexShrink: 0 }} />
      <span className="max-w-[7rem] truncate" data-signature-chip-label="">{label}</span>
    </button>
  )
}

/**
 * The runs table is the ONE table (W29b UIX-06) at `compact` density: 8 px a
 * side, 6 px top and bottom. P4 had cut its cells to 10 px a side to keep the
 * Tests bar drawn (its 24 px floor) while the table fits its card at a 1280 px
 * window; compact gives back 4 px more per column, which the 13 px body and
 * the 11 px verdict chip of the type scale take (`fold-runs.spec.ts` holds the
 * table inside its card at 1280 and 1440).
 */
function RunsTable({
  runs, signatures, signatureRequest, verdictOf, verdictsLoading,
  selectedIds, setSelectedIds, onTrigger, onDeep,
  onCompareWithPrevious, onOpenSignatures,
  isQaEngineer, deepAvailability,
  page, pages, total, onPageChange,
  datetimeSortDir, onToggleDatetimeSort,
  filtered, loading, onClearFilters, markedRunId = null,
}: {
  runs: TestRun[]
  /** D-29: the run last picked in the Failure signatures panel. */
  markedRunId?: string | null
  /** The failed builds grouped by error (FAIL-03). */
  signatures: SignatureModel
  signatureRequest: SignatureRequestState
  /** Each run's AI verdict from the one batch read (FAIL-04). */
  verdictOf: (run: TestRun) => AiVerdict | undefined
  verdictsLoading: boolean
  /** A search / branch / verdict filter is set (FAIL-05). */
  filtered: boolean
  /** The rows are being fetched for a changed filter. */
  loading: boolean
  onClearFilters: () => void
  selectedIds: Set<string>
  setSelectedIds: (s: Set<string>) => void
  onTrigger: (id: string) => void
  onDeep: (id: string) => void
  /** Fired when the user clicks the per-row "Compare to previous" icon.
   *  The parent uses the full ``runs`` array (not just this page slice)
   *  to find the previous-of-same-suite candidate, so the lookup pool
   *  isn't broken by client-side pagination. */
  onCompareWithPrevious: (run: TestRun) => void
  /** A row's signature chip opens the failure-signature side panel. */
  onOpenSignatures: () => void
  isQaEngineer: boolean
  /** D-03: whether deep investigation can be triggered (the Settings › AI toggle), from the same
   *  helper as the run page and /deep-investigate. */
  deepAvailability: DeepInvestigationAvailability
  /** Pagination props — parent computes pages from full ``runs.length``. */
  page: number
  pages: number
  total: number
  onPageChange: (p: number) => void
  datetimeSortDir: 'asc' | 'desc'
  onToggleDatetimeSort: () => void
}) {
  const allSelected = runs.length > 0 && runs.every(r => selectedIds.has(r.id))
  const someSelected = runs.some(r => selectedIds.has(r.id))
  const selectedCount = selectedIds.size
  // D-03: the deep controls follow the role AND the Settings › AI toggle. The row icon used to check
  // the role only, so it stayed enabled with deep investigation off and the click ended in a 422.
  const deepBlocked = !isQaEngineer || !deepAvailability.available
  const deepTitle = (allowed: string) =>
    !isQaEngineer ? 'QA Engineer role required' : (deepAvailability.message ?? allowed)

  const toggleAll = () => {
    if (allSelected) setSelectedIds(new Set())
    else             setSelectedIds(new Set(runs.map(r => r.id)))
  }
  const toggleOne = (id: string) => {
    const next = new Set(selectedIds)
    if (next.has(id)) next.delete(id)
    else              next.add(id)
    setSelectedIds(next)
  }

  return (
    <Panel
      title={<>Runs <span className="text-xs text-[var(--color-text-muted)] font-normal ml-2"><strong>{total}</strong> in window · sorted by Started {datetimeSortDir === 'desc' ? '↓' : '↑'} · showing {runs.length} on this page</span></>}
      actions={
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs">{selectedCount} selected</span>
          <GhostBtn
            disabled={selectedCount === 0 || !isQaEngineer}
            onClick={() => onTrigger('__bulk__')}
            title={isQaEngineer ? 'Re-trigger pipelines for selected runs' : 'QA Engineer role required'}
          >
            Bulk trigger
          </GhostBtn>
          <GhostBtn
            disabled={selectedCount === 0 || deepBlocked}
            onClick={() => onDeep('__bulk__')}
            title={deepTitle('Run deep investigation on selected runs')}
          >
            Bulk deep
          </GhostBtn>
        </div>
      }
    >
      {/* Wide table (9 cols) — a min width so horizontal scroll kicks in
          cleanly on narrow viewports instead of columns getting squeezed and
          clipped. P4 (the AI verdict came in, the "Intel" link went): the
          columns' min-content width is under the card's 974 px at a 1280 px
          window (Build and the signature chip do not wrap; compact density);
          `fold-runs.spec.ts` holds the table inside its card at 1280 and
          1440. It was 980: 6 px of sideways scroll at 1280. The header row's
          sunken surface is the `.th` cells' (W29b UIX-06). */}
      <div className="overflow-x-auto" data-runs-table-scroller="">
        <Table density="compact" style={{ minWidth: 960 }}>
          <thead className="border-b border-[var(--color-border)]">
            <tr>
              <Th className="w-8">
                <input
                  type="checkbox"
                  checked={allSelected}
                  ref={el => { if (el) el.indeterminate = !allSelected && someSelected }}
                  onChange={toggleAll}
                  aria-label="Select all visible runs"
                />
              </Th>
              {/* The suite is under the run number ("Run #60" counts per
                  suite): a column of its own put the table 66 px past its
                  card at 1280 px on CI's font, the row actions off-screen.
                  Build and Pass rate do not sort (no handler): plain headers,
                  no inert arrow. */}
              <Th>Build</Th>
              <Th>Signature</Th>
              <Th>Status</Th>
              <Th>Verdict</Th>
              <Th numeric>Tests</Th>
              <Th numeric>Pass rate</Th>
              <ThSort
                label="Timing"
                sortKey="timing"
                currentKey="timing"
                dir={datetimeSortDir}
                onSort={onToggleDatetimeSort}
                numeric
              />
              <Th className="text-right">Actions</Th>
            </tr>
          </thead>
          <tbody>
            {runs.length === 0 && (
              <tr>
                <td colSpan={9} className="text-center py-10 text-[var(--color-text-muted)]" data-runs-empty="">
                  {loading ? (
                    'Loading runs…'
                  ) : filtered ? (
                    <>
                      No runs match these filters.{' '}
                      <button
                        type="button"
                        onClick={onClearFilters}
                        className="ml-1 text-[var(--color-accent-ink)] hover:underline"
                      >
                        Clear filters
                      </button>
                    </>
                  ) : (
                    'No runs in the window. Try a longer window or check your reporter.'
                  )}
                </td>
              </tr>
            )}
            {runs.map((r) => {
              const sigCell = signatureCellOf(r, signatures, signatureRequest)
              const isOutlier = sigCell.kind === 'chip' && sigCell.isOutlier
              const failed = isFailed(r.status)
              return (
                // The outlier tint is the row's DATA (its build carries a different error) and stays; the zebra's
                // even rows were the card's own colour (no pixel), and as an inline style they blocked the hover.
                // D-29: the build picked in the Failure signatures panel stays marked (aria-current + an accent
                // outline) until the next pick; a 1.2 s tint ended while the smooth scroll was still moving.
                <Tr
                  id={`run-row-${r.id}`}
                  key={r.id}
                  interactive={false}
                  aria-current={markedRunId === r.id ? 'true' : undefined}
                  style={{
                    ...(isOutlier ? { background: 'color-mix(in srgb, var(--status-broken) 3%, transparent)' } : {}),
                    ...(markedRunId === r.id ? { outline: '2px solid var(--color-accent)', outlineOffset: '-2px' } : {}),
                  }}
                >
                  <Td>
                    <input
                      type="checkbox"
                      checked={selectedIds.has(r.id)}
                      onChange={() => toggleOne(r.id)}
                      aria-label={`Select #${r.build_number}`}
                    />
                  </Td>
                  {/* Build column links to the run detail page. D-67 /
                      S-C-3: the VALUE is the build label the reporter sent
                      (`main-1865`); "Run #N" is a per-(project, suite) rank
                      that every suite starts at 1, so it sits muted beside
                      the suite as a secondary ordinal, never as the name.
                      The label truncates (full text on hover) so a long
                      SDK slug does not widen the table. */}
                  <Td className="font-mono text-sm font-semibold whitespace-nowrap">
                    {/* The job and branch the retired `/intelligence` rows
                        printed under the build (P4): on hover here, where
                        the table has no width left for a second line. */}
                    <Link
                      to={`/runs/${r.id}`}
                      title={[runBuildLabel(r), r.jenkins_job, r.branch ? `branch ${r.branch}` : null].filter(Boolean).join(' · ')}
                      className="inline-block max-w-[10rem] truncate align-bottom text-[var(--color-text)] hover:text-[var(--color-accent-ink)] hover:underline"
                      data-run-build-label=""
                    >
                      {runBuildLabel(r)}
                    </Link>
                    {r.ingestion_source === 'upload' && (
                      <span
                        className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-2xs font-medium align-middle"
                        style={{
                          background: 'var(--ui-info-bg)',
                          border: '1px solid var(--ui-info-bd)',
                          color: 'var(--ui-info-ink)',
                        }}
                        title="Results were manually uploaded from a report file"
                      >
                        Uploaded
                      </span>
                    )}
                    <div className="mt-1 font-sans font-normal flex items-center gap-1.5" data-run-suite="">
                      {r.run_seq != null && (
                        <span className="text-2xs text-[var(--color-text-muted)]" data-run-seq="">{runSeqLabel(r)}</span>
                      )}
                      <SuiteBadge
                        primary={r.primary_suite_name}
                        all={r.suite_names}
                        linkTo={name => `/test-management?tab=Test+Suites&suite=${encodeURIComponent(name)}`}
                      />
                    </div>
                  </Td>
                  <Td data-run-signature="">
                    {sigCell.kind === 'chip' ? (
                      <SignatureChip
                        label={sigCell.group.chipLabel}
                        title={sigCell.group.title}
                        builds={sigCell.group.members.length}
                        isOutlier={sigCell.isOutlier}
                        onOpen={onOpenSignatures}
                      />
                    ) : (
                      <span className="text-[var(--color-text-muted)]" title={sigCell.title} data-signature-none="">—</span>
                    )}
                  </Td>
                  <Td>
                    <span
                      className="inline-flex items-center px-2 py-0.5 rounded-full text-2xs font-semibold"
                      style={{
                        background: failed ? 'color-mix(in srgb, var(--status-failed) 15%, transparent)' : isPassed(r.status) ? 'color-mix(in srgb, var(--status-passed) 15%, transparent)' : 'var(--color-bg-secondary)',
                        color:      failed ? 'var(--status-failed-ink)' : isPassed(r.status) ? 'var(--status-passed-ink)' : 'var(--color-text-muted)',
                      }}
                    >
                      {(r.status || '—').replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, c => c.toUpperCase())}
                    </span>
                  </Td>
                  <Td data-ai-verdict-cell="">
                    <AiVerdictCell run={r} verdict={verdictOf(r)} isLoading={verdictsLoading && !isRunInProgress(r.status)} />
                  </Td>
                  <Td numeric>
                    <div className="flex items-center justify-end gap-2">
                      <div className="flex h-3 rounded-sm overflow-hidden flex-1 min-w-[24px] max-w-[80px]" style={{ background: 'var(--color-bg-secondary)' }}>
                        {r.passed_tests > 0 && <span style={{ flex: r.passed_tests, background: 'var(--status-passed)' }} />}
                        {r.failed_tests > 0 && <span style={{ flex: r.failed_tests, background: 'var(--status-failed)' }} />}
                      </div>
                      {/* Two groups that wrap between them when the column is
                          tight (passed · failed over the total), never inside one. */}
                      <span className="text-2xs leading-tight tabular-nums text-[var(--color-text-muted)]" data-run-tests-counts="">
                        <span className="whitespace-nowrap">
                          <span style={{ color: 'var(--status-passed-ink)' }}>{r.passed_tests}</span> · <span style={{ color: 'var(--status-failed-ink)' }}>{r.failed_tests}</span> ·
                        </span>{' '}
                        <span className="whitespace-nowrap">{r.total_tests} total</span>
                        {r.status === 'IN_PROGRESS' && r.planned_tests != null && (
                          <span className="block whitespace-nowrap">{r.planned_tests} planned</span>
                        )}
                      </span>
                    </div>
                  </Td>
                  <Td numeric className="font-semibold" data-run-pass-rate="">
                    <RunPassRateValue run={r} />
                  </Td>
                  {/* EXEC-04b: the wall clock when the run reported one, else the
                      summed test time, each labelled; both in the tooltip. The
                      cell's own padding is the table's compact one. */}
                  <TimingCell
                    started={r.start_time ?? r.created_at}
                    end={r.end_time}
                    durationMs={r.duration_ms}
                    wallClockMs={r.wall_clock_ms ?? null}
                    className="!px-2 !py-1.5"
                  />
                  <Td className="text-right">
                    {/* P4: no separate "Intel" link — the AI verdict cell opens
                        the run's Analysis tab (`/runs/:id?tab=analysis`). */}
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => onTrigger(r.id)}
                        disabled={!isQaEngineer}
                        title={isQaEngineer ? 'Re-trigger standard pipeline' : 'QA Engineer role required'}
                        className="inline-flex items-center justify-center h-6 w-6 rounded-md border text-[var(--color-text-muted)] hover:text-[var(--color-text)] disabled:opacity-50"
                        style={{ borderColor: 'var(--color-border)' }}
                      >
                        <Zap className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeep(r.id)}
                        disabled={deepBlocked}
                        title={deepTitle('Trigger deep investigation')}
                        className="inline-flex items-center justify-center h-6 w-6 rounded-md border text-[var(--color-text-muted)] hover:text-[var(--color-text)] disabled:opacity-50"
                        style={{ borderColor: 'var(--color-border)' }}
                      >
                        <Stethoscope className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onCompareWithPrevious(r)}
                        disabled={!r.primary_suite_name}
                        title={
                          r.primary_suite_name
                            ? `Compare to the previous run of "${r.primary_suite_name}"`
                            : 'No suite attribution on this run — cannot pick a previous-of-same-suite'
                        }
                        className="inline-flex items-center justify-center h-6 w-6 rounded-md border text-[var(--color-text-muted)] hover:text-[var(--color-text)] disabled:opacity-40"
                        style={{ borderColor: 'var(--color-border)' }}
                      >
                        <GitCompare className="h-3 w-3" />
                      </button>
                    </div>
                  </Td>
                </Tr>
              )
            })}
          </tbody>
        </Table>
      </div>
      <Pagination page={page} pages={pages} total={total} onChange={onPageChange} />
    </Panel>
  )
}

// ── Last green callout ─────────────────────────────────────────────────────
function LastGreenCallout({ model, onBisect }: { model: PipelineModel; onBisect: () => void }) {
  if (!model.lastGreen || model.failedRuns === 0) {
    return null
  }
  // W23b (D-8): the build number, never the run's UUID prefix printed as a
  // SHA — the runs list carries no commit; the narrowing shows the real SHAs.
  const build = `#${model.lastGreen.build_number}`
  const hours = model.hoursSinceLastGreen ?? 0
  return (
    <section
      aria-labelledby="lastgreen"
      className="rounded-xl"
      style={{
        padding: '14px 16px',
        background: 'radial-gradient(120% 100% at 0% 0%, color-mix(in srgb, var(--status-passed) 6%, transparent), transparent 55%), var(--color-bg-card)',
        border: '1px solid color-mix(in srgb, var(--status-passed) 28%, transparent)',
        borderLeft: '3px solid var(--status-passed)',
      }}
    >
      <div className="flex items-center justify-between gap-2 mb-1">
        <h3 id="lastgreen" className="text-sm font-semibold m-0 text-[var(--color-text)]">Last green build</h3>
        <span
          className="eyebrow inline-flex items-center px-1.5 py-0.5 rounded-full uppercase"
          style={{ background: 'color-mix(in srgb, var(--status-passed) 15%, transparent)', color: 'var(--status-passed-ink)' }}
        >
          Bisect target
        </span>
      </div>
      <p className="text-sm m-0 mt-1.5" style={{ color: 'var(--color-text-secondary)', lineHeight: 1.5 }}>
        The last green run is <code className="font-mono text-xs">{build}</code>{' '}
        ({hours} hour{hours === 1 ? '' : 's'} ago).
        {' '}{model.failedRuns} build{model.failedRuns === 1 ? '' : 's'} since{' '}
        {model.failedRuns === 1 ? 'has failed' : 'have all failed'}. Bisect narrows each failing test to its own last pass.
      </p>
      {/* The two callout stats are the KPI tile's in-panel size (W29b UIX-09). */}
      <div className="grid gap-2 mt-3" style={{ gridTemplateColumns: '1fr 1fr' }}>
        <MetricCard size="sm" title="Last green" metric={{ value: build }} tone="good" />
        <MetricCard size="sm" title="Hours ago" metric={{ value: hours }} />
      </div>
      <div className="flex flex-wrap gap-2 mt-3">
        <PrimaryBtn onClick={onBisect}>
          <GitBranch className="h-3.5 w-3.5" /> Start bisect
        </PrimaryBtn>      </div>
    </section>
  )
}

// ── Build velocity card ──────────────────────────────────────────────────
export function BuildVelocityCard({ cells, redStreak }: { cells: DayStripCell[]; redStreak: number }) {
  const n = countTones(cells)
  return (
    <Panel title="Build velocity · 14d" actions={<span>{redStreak} reds in a row</span>}>
      <div className="px-4 pt-1 pb-3.5">
        <p className="text-xs text-[var(--color-text-muted)] m-0 mb-2.5" style={{ lineHeight: 1.5 }}>
          Each cell is one build, oldest left.
        </p>
        <DayStrip
          mode="status"
          cells={cells}
          unit="build"
          gap={6}
          title="Build velocity"
          label={`Build velocity over the last 14 builds: ${n.pass} passed, ${n.fail} failed, ${n.none} no-build cells.`}
          endLabel="Now"
          text={{ none: 'No build', today: 'Latest build' }}
        />
      </div>
    </Panel>
  )
}

// ── Page ─────────────────────────────────────────────────────────────────
export default function RunsPage() {
  const navigate = useNavigate()
  const project = useProjectStore(s => s.activeProject)
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID
  const { isQaEngineer } = usePermissions()
  const { data: aiMode } = useAIConfig()
  const deepAvailability = deepInvestigationAvailability(aiMode)
  // Rollout gate (MRU-17): the upload UI is hidden until an admin enables the
  // `manual_upload` feature flag.
  const uploadEnabled = useFeatureEnabled('manual_upload')

  // Manual report upload. Opens from the header's primary button
  // or via the deep-link ``/runs?upload=1`` (bookmarks, docs), as a form in the
  // page right under the header. The form asks for the project itself, so All
  // Projects does not block it.
  const [searchParams, setSearchParams] = useSearchParams()
  const [uploadOpen, setUploadOpen] = useState(false)
  // Auto-open the upload form when the deep-link condition (``?upload=1`` with
  // the flag enabled) first becomes true. Tracked during render via the
  // previous-value pattern instead of a setState-in-effect so a transition
  // false→true opens once, and re-navigating after a close re-opens.
  const uploadRequested = searchParams.get('upload') === '1' && uploadEnabled
  const shouldAutoOpenUpload = uploadRequested && isQaEngineer
  // Why the deep link could not honour the request. The reason has to be
  // *rendered*: it previously lived only in the disabled button's `title`, so
  // arriving from the "Upload Report" link showed an unchanged runs list and no
  // explanation — the reported bug.
  const uploadBlockedReason = resolveUploadBlockedReason({
    uploadRequested,
    isQaEngineer,
  })
  const [prevShouldAutoOpenUpload, setPrevShouldAutoOpenUpload] = useState(false)
  if (shouldAutoOpenUpload !== prevShouldAutoOpenUpload) {
    setPrevShouldAutoOpenUpload(shouldAutoOpenUpload)
    if (shouldAutoOpenUpload) setUploadOpen(true)
  }
  const closeUpload = () => {
    setUploadOpen(false)
    if (searchParams.has('upload')) {
      const next = new URLSearchParams(searchParams)
      next.delete('upload')
      setSearchParams(next, { replace: true })
    }
  }

  // Global shared time-window preference — the toolbar's WindowPicker writes
  // it, and a window picked on any other page arrives here (snapped to the
  // picker's 24h-90d set, as the picker itself snaps it).
  const storedDays = useTimeWindowStore(s => s.days)
  const days = snapToAllowed(storedDays, DEFAULT_WINDOW_OPTIONS)

  // D-30: read from the URL (written by `setStatusFilter` below), like q / branch / verdict.
  const statusFilter = readStatusFilter(searchParams)
  // The page-local suite filter (usePageSuiteFilter).
  const { selectedSuite, setSelectedSuite, suiteFilter: pageSuiteFilter, suiteLabel } = usePageSuiteFilter()

  // FAIL-05: search, branch and AI verdict live in the URL (`?q=&branch=&verdict=`),
  // so a reload or a shared link restores the view. The branch select lists
  // one project's branches: in All Projects it is hidden and a `branch` in
  // the URL is not applied (a filter nobody can see or change).
  const urlFilters = readRunListFilters(searchParams)
  const urlQ = urlFilters.q
  const branchFilter = isAllProjects ? '' : urlFilters.branch
  const verdictFilter = urlFilters.verdict as VerdictFilter
  const filtersActive = Boolean(urlQ || branchFilter || verdictFilter)
  // react-router hands a functional setSearchParams the params of the last RENDER, and its navigations are
  // transitions: a Branch and an AI verdict picked before the first one rendered asked with the verdict alone
  // (runs-list-filters.spec, under load). Each filter write starts from the newest query this page wrote, until
  // a render shows that query (or a URL from elsewhere: back, a link).
  const latestQuery = useRef(searchParams)
  const pendingQueries = useRef<string[]>([])
  useEffect(() => {
    const at = pendingQueries.current.indexOf(searchParams.toString())
    pendingQueries.current = at === -1 ? [] : pendingQueries.current.slice(at + 1)
    if (pendingQueries.current.length === 0) latestQuery.current = searchParams
  }, [searchParams])
  // (`bulk_job` rides the same writer: W14 AGT-12's tracked bulk job, `?bulk_job=<id>`.)
  const writeFilters = useCallback((values: Partial<Record<'q' | 'branch' | 'verdict' | 'bulk_job' | 'status', string>>) => {
    const next = new URLSearchParams(latestQuery.current)
    for (const [name, value] of Object.entries(values)) {
      if (value) next.set(name, value)
      else next.delete(name)
    }
    latestQuery.current = next
    pendingQueries.current.push(next.toString())
    setSearchParams(next, { replace: true })
  }, [setSearchParams])
  const setStatusFilter = (value: StatusFilter) => writeFilters({ status: value.toLowerCase() })
  // An unknown `verdict` is ignored, and dropped from the URL.
  const rawVerdict = searchParams.get('verdict') ?? ''
  const verdictIsUnknown = rawVerdict !== '' && !isVerdictFilter(rawVerdict)
  useEffect(() => {
    if (!verdictIsUnknown) return
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev)
      next.delete('verdict')
      return next
    }, { replace: true })
  }, [verdictIsUnknown, setSearchParams])

  // The search box: what is typed shows at once; the URL (and so the runs
  // request) follows SEARCH_DEBOUNCE_MS after the last key — one request per
  // pause, not one per key. A URL changed from elsewhere (Clear filters, back)
  // replaces the text.
  const [searchText, setSearchText] = useState(urlQ)
  const [pendingQ, setPendingQ] = useState<string | null>(null)
  const [syncedQ, setSyncedQ] = useState(urlQ)
  if (syncedQ !== urlQ) {
    setSyncedQ(urlQ)
    if (searchText.trim() !== urlQ) setSearchText(urlQ)
  }
  useEffect(() => {
    if (pendingQ === null) return
    const timer = window.setTimeout(() => {
      setPendingQ(null)
      writeFilters({ q: pendingQ })
    }, SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(timer)
  }, [pendingQ, writeFilters])
  const clearSearch = () => {
    setSearchText('')
    setPendingQ(null)
    writeFilters({ q: '' })
  }
  const clearFilters = () => {
    setSearchText('')
    setPendingQ(null)
    writeFilters({ q: '', branch: '', verdict: '' })
  }
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  // The failure-signature section (P3: the cluster card became a drill-down;
  // W27a: in the page above the table, no longer an edge panel).
  const [signaturesOpen, setSignaturesOpen] = useState(false)
  // A header button or a row chip while it is already open brings it back into view.
  const openSignatures = () => {
    if (signaturesOpen) {
      const section = document.querySelector<HTMLElement>('[data-signatures-section]')
      if (typeof section?.scrollIntoView === 'function') section.scrollIntoView({ block: 'nearest' })
    }
    setSignaturesOpen(true)
  }
  // Client-side table pagination. The banner, the signatures and the build
  // history consume the full fetched window so their derived metrics stay
  // accurate; only the table view is sliced.
  const TABLE_PAGE_SIZE = 25
  // Analytics fetch size. Was 50 (capped) which made the verdict's
  // denominator frozen at "of 50" no matter the selected window. 500 covers
  // realistic windows (1y of daily builds is ~365) so the verdict, the
  // signatures and the velocity strip summarise the actual window the user
  // picked.
  const ANALYTICS_FETCH_SIZE = 500
  const [tablePage, setTablePage] = useState(1)
  // The global release scope `useRuns` adds to the list's request (its own rule, read the same way here).
  const releaseScope = useReleaseScope()
  // W14 AGT-12: the line a bulk answer without a job leaves, and the "Re-trigger all matching" confirmation (open
  // while it holds the request's client token: a second click, or a retry after a timeout, queues the batch once).
  const [bulkNote, setBulkNote] = useState<string | null>(null)
  const [retriggerToken, setRetriggerToken] = useState<string | null>(null)
  // Issue 981: a bulk trigger is asked first. The first click only records WHICH runs (the ids are fixed at
  // that moment, so the confirmation's count is the count that is sent); the confirm button sends them.
  const [pendingBulk, setPendingBulk] = useState<PendingBulk | null>(null)
  const [pendingBulkBusy, setPendingBulkBusy] = useState(false)
  // Reset page, selection and what the bulk actions left whenever another list
  // is asked for (project, release or filters), so users aren't stuck on an
  // empty page and nothing acts on runs that are not shown. Done during render via
  // previous-value tracking (the React-recommended way to reset state on a
  // dependency change) rather than a cascading setState-in-effect.
  const runsFilterKey = `${activeProjectId}|${releaseScope}|${days}|${statusFilter}|${suiteLabel}|${urlQ}|${branchFilter}|${verdictFilter}`
  const [prevRunsFilterKey, setPrevRunsFilterKey] = useState(runsFilterKey)
  if (prevRunsFilterKey !== runsFilterKey) {
    setPrevRunsFilterKey(runsFilterKey)
    setTablePage(1)
    setSelectedIds(new Set())
    setPendingBulk(null)
    setBulkNote(null)
    setRetriggerToken(null)
  }

  const { options: suiteOptions } = useSuiteOptions(days)

  // Absent filters are not sent: an unfiltered page asks exactly what it did. W14 AGT-12: the same object is
  // the `run_filter` of "Re-trigger all matching" (`filterFromPage`), so the two can never disagree.
  const runsParams: Record<string, unknown> = {
    page: 1,
    size: ANALYTICS_FETCH_SIZE,
    days,
    // D-0022: the newest 500 by when they were received, the order the table
    // shows (the server's default is the highest build label first).
    order: 'newest',
    ...(statusFilter && { status: statusFilter }),
    ...(pageSuiteFilter && { suite_name: pageSuiteFilter }),
    ...(urlQ && { q: urlQ }),
    ...(branchFilter && { branch: branchFilter }),
    ...(verdictFilter && { recommendation: verdictFilter }),
  }
  const { data, isLoading, error: runsError, mutate: retryRuns } = useRuns(runsParams)
  // W14 AGT-12: the tracked bulk job (`?bulk_job=<id>`; a value that is not an id is never put in a path).
  const rawBulkJob = searchParams.get('bulk_job')
  const bulkJobId = isUuid(rawBulkJob) ? rawBulkJob : null
  const [retriggerBusy, setRetriggerBusy] = useState(false)
  // At the job's finish the list revalidates once (its own 15 s poll is unchanged).
  const revalidateRuns = useCallback(() => { void retryRuns() }, [retryRuns])
  // While a search / branch / verdict change loads, the page keeps the rows it
  // had (same project, window, status and suite) instead of swapping itself
  // for the full-page spinner: the spinner unmounted the search box under the
  // reader's cursor. Held by a cheap content key, never by identity alone.
  const heldBase = `${activeProjectId}|${days}|${statusFilter}|${suiteLabel}`
  const liveKey = data ? `${heldBase}|${data.total}|${data.items?.length ?? 0}|${data.items?.[0]?.id ?? ''}` : null
  const [held, setHeld] = useState<{ key: string; base: string; data: TestRunListResponse } | null>(null)
  if (data && liveKey !== null && held?.key !== liveKey) setHeld({ key: liveKey, base: heldBase, data })
  const shownData = data ?? (held && held.base === heldBase ? held.data : undefined)
  // The branch select's options, once there is a list to filter (the
  // toolbar is not drawn while the list loads or after it failed).
  const { data: branchList } = useRunBranches(days, Boolean(shownData))
  // The header's "refreshed" note must report when this client actually
  // received the payload. It previously rendered a hardcoded "refreshed just
  // now", so a tab left open overnight still claimed the numbers above it were
  // seconds old -- the #893 defect.
  const fetchedAt = useDataFreshness(data)
  const refreshedAt = fetchedAt ? shortAgo(fetchedAt) : 'just now'
  const runs = useMemo<TestRun[]>(() => (shownData?.items ?? []) as TestRun[], [shownData?.items])
  // Client-side sort by run datetime (created_at). The list is asked for
  // `order: 'newest'` (created_at desc), so 'desc' here is a no-op until the user clicks. Sorting is
  // applied to the full fetched page set *before* table-pagination, so
  // toggling the direction reorders every row currently in scope.
  const [datetimeSortDir, setDatetimeSortDir] = useState<'asc' | 'desc'>('desc')
  const sortedRuns = useMemo<TestRun[]>(() => {
    const mul = datetimeSortDir === 'desc' ? -1 : 1
    return [...runs].sort((a, b) =>
      mul * (new Date(a.created_at).getTime() - new Date(b.created_at).getTime()),
    )
  }, [runs, datetimeSortDir])
  const tableTotalPages = Math.max(1, Math.ceil(sortedRuns.length / TABLE_PAGE_SIZE))
  // Runs leave the window while the page is open: never past the last page there is.
  const shownPage = Math.min(tablePage, tableTotalPages)
  const tableRuns = useMemo<TestRun[]>(() => {
    const start = (shownPage - 1) * TABLE_PAGE_SIZE
    return sortedRuns.slice(start, start + TABLE_PAGE_SIZE)
  }, [sortedRuns, shownPage])
  // D-29: a build picked in the Failure signatures panel. The table turns to the page that holds it, marks the
  // row, and scrolls to it once that page is drawn (the old handler did nothing for a row on another page).
  // `seq` re-scrolls when the same build is picked again.
  const [markedRun, setMarkedRun] = useState<{ id: string; seq: number } | null>(null)
  const onJumpToRow = (run: TestRun) => {
    const index = sortedRuns.findIndex((r) => r.id === run.id)
    if (index >= 0) setTablePage(Math.floor(index / TABLE_PAGE_SIZE) + 1)
    setMarkedRun((m) => ({ id: run.id, seq: (m?.seq ?? 0) + 1 }))
  }
  useEffect(() => {
    if (!markedRun) return
    const el = document.getElementById(`run-row-${markedRun.id}`)
    if (typeof el?.scrollIntoView === 'function') el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, [markedRun])
  // FAIL-03: the failure signatures of up to 50 failed builds (the visible
  // ones first, then the newest), ONE request; re-asked only when that id set
  // changes. FAIL-04: the AI verdicts of the runs on screen, ONE request.
  const signatureIds = useMemo(() => signatureRunIds(tableRuns, runs), [tableRuns, runs])
  const signatureBatch = useRunSignatures(signatureIds)
  const signatureModel = useMemo(() => buildSignatureModel(runs, signatureBatch.data), [runs, signatureBatch.data])
  const signatureRequest = useMemo<SignatureRequestState>(() => ({
    requested: new Set(signatureIds),
    loading: signatureBatch.isLoading,
    failed: Boolean(signatureBatch.error) && !signatureBatch.data,
  }), [signatureIds, signatureBatch.isLoading, signatureBatch.error, signatureBatch.data])
  const verdicts = useRunAiVerdicts(tableRuns)
  const model = useMemo(() => buildPipelineModel(runs, signatureModel), [runs, signatureModel])
  const verdict = pickVerdict(model)

  // The branch select's options: the project's branches in the window, plus
  // the URL's branch when the window does not hold it (it stays selectable).
  const branchOptions = useMemo(() => {
    const names = (branchList?.items ?? []).map((b) => b.branch)
    if (branchFilter && !names.includes(branchFilter)) names.unshift(branchFilter)
    return [{ value: '', label: 'All branches' }, ...names.map((name) => ({ value: name, label: name }))]
  }, [branchList?.items, branchFilter])

  // Bisect navigation — the banner's action and Build history's "Start
  // bisect" (W23b FAIL-12): the latest failing run's Changes tab, the
  // narrowing open on its first new failure. Only "nothing failed" blocks it.
  const handleBisect = (): void => {
    const href = buildBisectHref(model)
    if (!href) {
      toast('No failing run to bisect — everything is green.', { icon: '✅' })
      return
    }
    navigate(href)
  }

  // Per-row "Compare to previous run" handler — asks the SERVER for the
  // previous run (W03, D42: same suite AND branch, the newest that finished
  // before this one), the same pair the run page's ⋯ menu and its Analysis
  // tab open. An event handler's one-off read, not a page read (no SWR).
  const handleCompareWithPrevious = async (run: TestRun): Promise<void> => {
    if (!run.primary_suite_name) {
      toast('This run has no suite attribution — cannot pick a previous-of-same-suite.', { icon: '⚠️' })
      return
    }
    let answer
    try {
      answer = await aiHistoryService.getPreviousRun(run.id)
    } catch {
      toast.error('Could not look up the previous run — try again in a moment.')
      return
    }
    const baseline = answer?.baseline
    const href = baseline
      ? buildCompareWithPreviousHref(run, { id: baseline.run_id, primary_suite_name: baseline.primary_suite_name })
      : null
    if (!href) {
      toast(
        answer?.message || `No earlier run of "${run.primary_suite_name}" on this branch was found.`,
        { icon: '⚠️' },
      )
      return
    }
    navigate(href)
  }

  if (!project && !isAllProjects) {
    return (
      <EmptyState
        icon={<Search className="h-10 w-10" />}
        title="No project selected"
        description="Select a project from the top bar to view test runs."
      />
    )
  }

  // M21: a failed fetch is not an empty window. Without this the page fell
  // through to "No runs in the window. Try a longer window or check your
  // reporter." during an outage.
  if (runsError && !data) {
    return <DataUnavailable error={runsError} onRetry={() => void retryRuns()} testId="runs-data-unavailable" />
  }

  if (isLoading && !shownData) {
    return <div className="flex items-center justify-center h-64"><LoadingSpinner size="lg" /></div>
  }

  const projectLabel = project?.name ?? 'All Projects'

  // Per-row + bulk action handlers ────────────────────────────────────────
  // W14 AGT-12: a bulk answer with a job opens the progress panel (it replaces the bulk success toast); one
  // without (Redis down: `tracking: false`) says the batch queued untracked; an older server's answer toasts.
  function applyBulk(result: Parameters<typeof bulkOutcome>[0], asked: number, toastText: (queued: number) => string) {
    const outcome = bulkOutcome(result, asked)
    if (outcome.kind === 'panel') {
      setBulkNote(null)
      writeFilters({ bulk_job: outcome.jobId })
    } else if (outcome.kind === 'untracked') {
      setBulkNote(outcome.note)
    } else {
      toast.success(toastText(outcome.queued))
    }
  }
  // A refused batch is ONE 422 with the server's sentence (W04's deep gate, a filter text): it is shown where
  // the panel would be, never as a second toast (the bulk calls suppress the global one).
  function bulkRefused(err: unknown, fallback: string) {
    const status = (err as { response?: { status?: number } } | null)?.response?.status
    if (status === 422) setBulkNote(pipelineActionError(err, fallback))
    else toast.error(fallback)
  }

  // Only what was sent: others may be ticked, or another project open, by the time the answer comes.
  const untick = (ids: string[]) => setSelectedIds((now) => new Set([...now].filter((id) => !ids.includes(id))))

  async function handleTrigger(id: string) {
    if (id === '__bulk__') {
      askBulk('selected', 'offline')
    } else {
      try {
        await agentService.triggerPipeline(id)
        toast.success('Pipeline queued')
      } catch {
        toast.error('Trigger failed')
      }
    }
  }

  async function handleDeep(id: string) {
    if (id === '__bulk__') {
      askBulk('selected', 'deep')
    } else {
      try {
        await agentService.triggerDeepPipeline(id)
        toast.success('Deep investigation queued')
      } catch {
        toast.error('Deep trigger failed')
      }
    }
  }

  // The first click of every bulk trigger: nothing is sent, the question opens above the table.
  function askBulk(scope: PendingBulk['scope'], kind: PendingBulk['kind']) {
    const ids = scope === 'selected'
      ? Array.from(selectedIds)
      : runs.filter(r => isFailed(r.status)).map(r => r.id)
    if (ids.length === 0) {
      if (scope === 'failed') toast('No failed runs in window', { icon: 'ℹ️' })
      return
    }
    setBulkNote(null)
    setRetriggerToken(null)
    setPendingBulk({ scope, kind, ids })
  }

  // The confirm button: ONE server request for the ids the question named (W14 AGT-12: the deep gate is
  // applied once for the batch, nothing is fanned out here).
  async function handleConfirmBulk() {
    const asked = pendingBulk
    if (!asked || pendingBulkBusy) return
    setPendingBulkBusy(true)
    setBulkNote(null)
    const words = BULK_WORDS[asked.scope][asked.kind]
    try {
      const result = asked.kind === 'deep'
        ? await agentService.bulkTriggerPipelines(asked.ids, 'deep')
        : await agentService.bulkTriggerPipelines(asked.ids)
      applyBulk(result, asked.ids.length, words.done)
      if (asked.scope === 'selected') untick(asked.ids)
    } catch (err) {
      bulkRefused(err, words.failed)
    } finally {
      setPendingBulkBusy(false)
      setPendingBulk(null)
    }
  }

  // W14 AGT-12 "Re-trigger all matching": the list's own filter, resolved on the server (capped at 2,000).
  const matchTotal = shownData?.total ?? 0
  async function handleRetriggerMatching() {
    if (!retriggerToken) return
    setRetriggerBusy(true)
    setBulkNote(null)
    try {
      const result = await agentService.bulkTriggerFiltered(
        filterFromPage({ projectId: isAllProjects ? null : activeProjectId, release: releaseScope, params: runsParams }),
        'offline',
        retriggerToken,
      )
      setRetriggerToken(null)
      applyBulk(result, Math.min(matchTotal, BULK_FILTER_CAP), (n) => `Re-triggered ${n} matching runs`)
    } catch (err) {
      // A 422 (a filter the server refuses) closes the question with its sentence; anything else keeps it open
      // with the SAME token, so asking again cannot queue the batch twice.
      const status = (err as { response?: { status?: number } } | null)?.response?.status
      if (status === 422) setRetriggerToken(null)
      bulkRefused(err, 'Re-trigger failed')
    } finally {
      setRetriggerBusy(false)
    }
  }

  const theme = VERDICT_THEME[verdict]
  const canBisect = buildBisectHref(model) !== null
  const signatureCount = model.signatures.groups.length
  const subtitle = [
    // D-21: runs come from any reporter (SDK, upload, CI), not only Jenkins.
    `Runs for ${projectLabel}`,
    suiteLabel ? `Suite ${suiteLabel}` : null,
    `${model.totalRuns} run${model.totalRuns === 1 ? '' : 's'} in window`,
    filtersActive ? 'filtered' : null,
    `refreshed ${refreshedAt}`,
  ].filter(Boolean).join(' · ')
  // Header ⋯ (P3): the window-wide actions beyond the one primary + one secondary.
  const overflow: OverflowItem[] = [
    {
      label: `Trigger all failed (${model.failedRuns})`,
      icon: <Zap className="h-3.5 w-3.5" />,
      onClick: () => askBulk('failed', 'offline'),
      danger: true,
      disabled: !isQaEngineer || model.failedRuns === 0,
    },
    {
      label: `Deep all failed (${model.failedRuns})`,
      icon: <Stethoscope className="h-3.5 w-3.5" />,
      onClick: () => askBulk('failed', 'deep'),
      // D-03: follows the Settings › AI toggle too, like the row icon.
      disabled: !isQaEngineer || !deepAvailability.available || model.failedRuns === 0,
    },
    {
      // The list answer's COUNT (`total`), not the rows on screen; the confirm names it before anything is sent.
      label: matchingLabel(matchTotal),
      icon: <RotateCcw className="h-3.5 w-3.5" />,
      onClick: () => { setPendingBulk(null); setRetriggerToken((token) => token ?? newClientToken()) },
      disabled: !isQaEngineer || matchTotal === 0,
    },
  ]

  return (
    <PageShell className="space-y-4">
      <PageHeader
        compact
        title="Runs"
        subtitle={subtitle}
        helpTopic={HELP_TOPIC}
        actions={
          <>
            {/* The page's primary action (UX redesign P1): Upload left the
                sidebar, so this is where it is found. */}
            {uploadEnabled && (
              <PrimaryBtn
                onClick={() => setUploadOpen(true)}
                disabled={!isQaEngineer}
                title={
                  !isQaEngineer
                    ? 'QA Engineer role required'
                    : 'Upload a JUnit / TestNG / Allure / Playwright / Cypress report file'
                }
              >
                <Upload className="h-3.5 w-3.5" />
                Upload report
              </PrimaryBtn>
            )}
            {signatureCount > 0 && (
              <GhostBtn
                onClick={openSignatures}
                title="Failed builds grouped by the error most of their failing tests share"
              >
                <Layers className="h-3.5 w-3.5" />
                Failure signatures
                <span className="ml-1 px-1.5 py-px rounded font-mono text-2xs" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
                  {signatureCount}
                </span>
              </GhostBtn>
            )}
          </>
        }
        overflow={overflow}
      />

      {/* The upload form, in the page where Upload report lives (W27a PAN-03). */}
      {uploadOpen && uploadEnabled && isQaEngineer && (
        <UploadReportModal
          projectId={isAllProjects ? null : activeProjectId}
          onClose={closeUpload}
          onSuccess={(runId) => {
            closeUpload()
            navigate(`/runs/${runId}`)
          }}
        />
      )}

      {uploadBlockedReason === 'role' && (
        <div
          className="flex items-start gap-2 rounded px-3 py-2.5 text-sm"
          style={{
            background: 'color-mix(in srgb, var(--color-accent) 10%, transparent)',
            border: '1px solid color-mix(in srgb, var(--color-accent) 35%, transparent)',
          }}
        >
          <Upload className="h-4 w-4 mt-0.5 shrink-0" style={{ color: 'var(--color-accent)' }} />
          <span className="text-[var(--color-text)]">
            <span className="font-medium">QA Engineer role required to upload reports.</span>{' '}
            <span className="text-[var(--color-text-muted)]">
              Ask an admin to grant the role, or ingest results through the CLI or SDK with an
              API key that has it.
            </span>
          </span>
        </div>
      )}

      {/* One toolbar row: the global window, the status, the suite, then
          (FAIL-05) the search, the branch and the AI verdict. ~1,050 px of
          controls against the ~1,168 px column at 1440 on CI's wider fonts;
          below that the row wraps (`flex-wrap`) rather than overflowing. */}
      <div className="flex flex-wrap items-center gap-3" data-runs-toolbar="">
        <WindowPicker />
        <GhostSelect
          value={statusFilter}
          onChange={(v) => setStatusFilter(v as StatusFilter)}
          options={STATUS_FILTERS.map(s => ({ value: s, label: STATUS_LABELS[s] }))}
          ariaLabel="Run status"
        />
        <SuiteFilterSelect
          value={selectedSuite}
          onChange={setSelectedSuite}
          options={suiteOptions}
          allLabel="All suites"
        />
        <input
          type="search"
          aria-label="Search runs"
          placeholder="Build, branch, job or commit…"
          value={searchText}
          maxLength={100}
          onChange={(e) => {
            setSearchText(e.target.value)
            setPendingQ(e.target.value.trim())
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault()
              clearSearch()
            }
          }}
          className="w-[180px] text-sm px-2.5 py-1.5 rounded-md"
          style={{
            background: 'var(--color-bg-secondary)',
            border: '1px solid var(--color-border)',
            color: 'var(--color-text)',
          }}
        />
        {!isAllProjects && (
          <GhostSelect
            value={branchFilter}
            onChange={(v) => writeFilters({ branch: v })}
            options={branchOptions}
            ariaLabel="Branch"
            title={branchFilter || 'All branches'}
            className="max-w-[150px] truncate"
          />
        )}
        <GhostSelect
          value={verdictFilter}
          onChange={(v) => writeFilters({ verdict: v })}
          options={VERDICT_FILTERS.map(v => ({ value: v, label: VERDICT_FILTER_LABELS[v] }))}
          ariaLabel="Verdict"
        />
      </div>

      <StatusBanner
        state={theme.banner}
        pillLabel={theme.pill}
        title={runsBannerTitle(model, verdict)}
        facts={runsBannerFacts(model)}
        action={canBisect ? { label: bisectActionLabel(model), onClick: handleBisect } : undefined}
      />

      {/* The failure signatures: read-only, in the page above the table, which
          keeps its full card width (W27a PAN-03; the edge panel narrowed it). */}
      {signaturesOpen && (
        <InlineFormSection
          as="aside"
          title="Failure signatures"
          closeLabel="Close panel"
          onClose={() => setSignaturesOpen(false)}
          dataAttributes={{ 'data-signatures-section': '' }}
        >
          <SignatureClusters
            model={model.signatures}
            failed={signatureRequest.failed}
            onJumpToRow={onJumpToRow}
          />
        </InlineFormSection>
      )}

      {/* W14 AGT-12: the bulk answers, in the page above the table (nothing here on load without ?bulk_job=). */}
      {retriggerToken && (
        <InlineConfirm
          message={confirmSentence(matchTotal)}
          confirmLabel="Re-trigger"
          busy={retriggerBusy}
          onConfirm={() => void handleRetriggerMatching()}
          onCancel={() => setRetriggerToken(null)}
          testId="runs-retrigger-confirm"
        />
      )}
      {pendingBulk && (
        <InlineConfirm
          message={bulkQuestion(pendingBulk)}
          confirmLabel={pendingBulk.kind === 'deep' ? 'Start deep investigation' : 'Start analysis'}
          busy={pendingBulkBusy}
          onConfirm={() => void handleConfirmBulk()}
          onCancel={() => setPendingBulk(null)}
          testId="runs-bulk-confirm"
        />
      )}
      {bulkNote && (
        <p role="note" data-bulk-note="" className="m-0 text-sm text-[var(--color-text-secondary)]">{bulkNote}</p>
      )}
      {bulkJobId && (
        <BulkJobProgress
          key={bulkJobId}
          jobId={bulkJobId}
          canCancel={isQaEngineer}
          onSettled={revalidateRuns}
          onClose={() => writeFilters({ bulk_job: '' })}
        />
      )}

      {/* The page's primary content: the runs table. */}
      <div data-primary="">
        <RunsTable
          runs={tableRuns}
          markedRunId={markedRun?.id ?? null}
          signatures={model.signatures}
          signatureRequest={signatureRequest}
          verdictOf={verdicts.verdictOf}
          verdictsLoading={verdicts.isLoading}
          filtered={filtersActive}
          loading={isLoading && !data}
          onClearFilters={clearFilters}
          selectedIds={selectedIds}
          setSelectedIds={setSelectedIds}
          onTrigger={handleTrigger}
          onDeep={handleDeep}
          onCompareWithPrevious={(run) => void handleCompareWithPrevious(run)}
          onOpenSignatures={openSignatures}
          isQaEngineer={isQaEngineer}
          deepAvailability={deepAvailability}
          page={shownPage}
          pages={tableTotalPages}
          total={runs.length}
          onPageChange={setTablePage}
          datetimeSortDir={datetimeSortDir}
          onToggleDatetimeSort={() => {
            setDatetimeSortDir(d => d === 'desc' ? 'asc' : 'desc')
            setTablePage(1)
          }}
        />
      </div>

      <Disclosure
        title="How this score is computed"
        summary={verdict === 'PENDING' ? 'not measured' : `pipeline health ${model.composite} / 100`}
      >
        <VerdictDetails model={model} verdict={verdict} />
      </Disclosure>

      <Disclosure title="Build history" summary="the last 14 builds">
        <div className="grid items-start gap-3.5" style={{ gridTemplateColumns: 'minmax(0, 1.65fr) minmax(0, 1fr)' }}>
          <BuildVelocityCard cells={model.velocityCells} redStreak={model.redStreak} />
          <div className="flex min-w-0 flex-col gap-3.5">
            <BuildPassRate model={model} />
            <LastGreenCallout model={model} onBisect={handleBisect} />
          </div>
        </div>
      </Disclosure>

      <div className="fixed bottom-4 left-4 right-4 lg:hidden text-center text-xs text-[var(--color-text-muted)] bg-[var(--color-bg-card)] border border-[var(--color-border)] rounded-md px-3 py-2 z-10">
        Wider screen needed for the full layout. Some sections may overflow on narrow viewports.
      </div>
    </PageShell>
  )
}
