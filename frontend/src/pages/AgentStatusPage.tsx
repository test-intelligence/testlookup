import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  Activity, AlertTriangle, Bot, CheckCircle, ChevronDown, ChevronRight,
  Clock, FileCheck, FileText, FlaskConical, GitBranch, Layers, RefreshCw, ScrollText, Shield, Stethoscope, XCircle, Zap,
} from 'lucide-react'
import toast from 'react-hot-toast'
import ScopedLink from '@/components/ui/ScopedLink'
import PageHeader from '@/components/ui/PageHeader'
import SuiteBadge from '@/components/ui/SuiteBadge'
import { helpTopicParam } from '@/components/help/helpTopics'
import { formatCompactDateTime, formatNumber, formatRunWhen } from '@/utils/formatters'
import ExecutiveSummaryPanel from '@/components/ai/ExecutiveSummaryPanel'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useActiveLiveRuns, usePipelineStages, usePipelineTimeline, usePipelines, useRunSummary } from '@/hooks/useAgentRuns'
import { useAIConfig } from '@/hooks/useAIConfig'
import ReviewBanner from '@/components/reviews/ReviewBanner'
import { useRuns } from '@/hooks/useRuns'
import { usePermissions } from '@/hooks/usePermissions'
import { serverReason } from '@/services/apiErrors'
import agentService from '@/services/agentService'
import {
  cancelOutcomeText,
  conflictText,
  PIPELINE_QUEUED,
  pipelineActionError,
  readPipelineActionConflict,
  retryOutcomeText,
} from '@/services/pipelineActions'
import {
  isDegradedPipeline,
  isPipelineInProgress,
  isResumablePipeline,
  publicPipelineStatus,
} from '@/types/agent'
import type {
  ActiveLiveRun, AgentPipelineRun, AgentStageResult, PipelineTimeline, PublicPipelineStatus,
} from '@/types/agent'
import StatusBadge from '@/components/ui/StatusBadge'
import { analysisEngineLabel, pipelineStatusLabel, plainLabel, stageStatusLabel } from '@/content/labels'
import WorkflowTimeline from '@/components/workflow/WorkflowTimeline'
import Disclosure from '@/components/ui/Disclosure'
import ComputeCanvas from '@/components/agents/computeGraph/ComputeCanvas'
import RightRail from '@/components/agents/computeGraph/RightRail'
import { mapPipelineToComputeGraph } from '@/components/agents/computeGraph/mapping'
import type { SelectedId } from '@/components/agents/computeGraph/types'
import GenericComputeCanvas from '@/components/agents/computeGraph/GenericComputeCanvas'
import PipelineAuditView from '@/components/agents/PipelineAuditView'
import PipelineCompareView from '@/components/agents/PipelineCompareView'
import WorkflowPicker from '@/components/agents/WorkflowPicker'
import TryAgentPanel from '@/components/agents/TryAgentPanel'
import { OPEN_LABEL as TRY_AGENT_LABEL } from '@/components/agents/tryAgentModel'
import {
  auditBadge,
  CHOOSE_WORKFLOW_TITLE,
  COMPARE_NONE_TITLE,
  compareCandidates,
  TRIGGER_DEFAULT_TITLE,
  workflowLine,
} from '@/components/agents/pipelineViewsModel'
import Tabs, { type TabItem } from '@/components/ui/Tabs'
import { useTabParam } from '@/components/ui/useTabParam'
import { useAgenticRuntime } from '@/hooks/useAgentOps'
import { measuredRunPassRate } from '@/utils/runPassRate'
import { runIdent } from '@/utils/runOption'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useProjectChangeRedirect, useProjectChangeReset } from '@/hooks/useProjectChange'

// ── Stage metadata ─────────────────────────────────────────────

const STAGE_META: Record<string, { label: string; icon: React.ElementType; description: string }> = {
  ingestion: {
    label: 'Ingestion',
    icon: GitBranch,
    description: 'Validate and enrich test data from PostgreSQL',
  },
  anomaly_detection: {
    label: 'Anomaly Detection',
    icon: AlertTriangle,
    description: 'Compare against baselines, detect regressions and flaky tests',
  },
  root_cause_analysis: {
    label: 'Root Cause Analysis',
    icon: Bot,
    description: 'LangChain ReAct agent investigates each failure',
  },
  summary: {
    label: 'Summary Generation',
    icon: FileText,
    description: 'Run summary and executive report',
  },
  triage: {
    label: 'Defect Triage',
    icon: Zap,
    description: 'Auto-create Jira tickets for high-confidence failures',
  },
  failure_clustering: {
    label: 'Failure Clustering',
    icon: Layers,
    description: 'Semantically group failures to reduce redundant LLM calls',
  },
  flaky_sentinel: {
    label: 'Flaky Sentinel',
    icon: AlertTriangle,
    description: 'Investigate flaky test lifecycles and quarantine candidates',
  },
  test_health: {
    label: 'Test Health',
    icon: Stethoscope,
    description: 'Analyze test code for anti-patterns and automation defects',
  },
  release_risk: {
    label: 'Release Risk',
    icon: Shield,
    description: 'Go/no-go release recommendation with risk scoring',
  },
  // W23d AGT-14 / AGT-15: the two deep specialists whose rows were missing
  // (a stage absent from this map renders no card).
  contract_validation: {
    label: 'API Contract Validation',
    icon: FileCheck,
    description: 'Compare captured REST responses with earlier runs',
  },
  log_intelligence: {
    label: 'Log Intelligence',
    icon: ScrollText,
    description: 'Trace, log-rate and application-metric evidence',
  },
}

const STATUS_COLOUR: Record<string, string> = {
  pending: 'text-[var(--color-text-muted)]',
  running: 'text-[var(--color-text)]',
  retry_wait: 'text-[var(--color-text)]',
  // E7.5: the card chip is keyed on the public projection.
  in_progress: 'text-[var(--color-text)]',
  completed: 'text-[var(--status-passed-ink)]',
  passed: 'text-[var(--status-passed-ink)]',
  // A degraded-but-finished pipeline (a stage errored) is `completed` with
  // execution_metadata.stage_quality === 'degraded' since E7.1; it renders
  // with this amber tone via the `degraded` key so the row never looks
  // "missing" — see BUG-004.
  degraded: 'text-[var(--status-broken-ink)]',
  failed: 'text-[var(--status-failed-ink)]',
  skipped: 'text-[var(--color-text-muted)]',
}

const STATUS_BG: Record<string, string> = {
  pending: 'bg-[var(--color-bg-hover)]',
  running: 'bg-[var(--color-bg-secondary)]/60 border border-[var(--color-border-light)]',
  retry_wait: 'bg-[var(--color-bg-secondary)]/60 border border-[var(--color-border-light)]',
  in_progress: 'bg-[var(--color-bg-secondary)]/60 border border-[var(--color-border-light)]',
  completed: 'bg-[var(--status-passed-bg)] border border-[var(--status-passed-bd)]',
  passed: 'bg-[var(--status-passed-bg)] border border-[var(--status-passed-bd)]',
  degraded: 'bg-[var(--status-broken-bg)] border border-[var(--status-broken-bd)]',
  failed: 'bg-[var(--status-failed-bg)] border border-[var(--status-failed-bd)]',
  skipped: 'bg-[var(--color-bg-secondary)]/80',
}

// ── Sub-components ─────────────────────────────────────────────

/** Parses the markdown report into structured sections and renders as clean cards. */
export function StructuredReportDetail({ markdown, hasPanel }: { markdown: string; hasPanel: boolean }) {
  if (!markdown) return null

  // Older stored final-decision reports escaped their paragraph separators.
  // Repair only that known section, preserving literal backslashes in test evidence.
  const legacyFinal = markdown.indexOf('## Final Decision Intelligence\\n\\n')
  const displayMarkdown = legacyFinal < 0 ? markdown :
    markdown.slice(0, legacyFinal) + markdown.slice(legacyFinal).replace(/\\n\\n/g, '\n\n')

  // Parse markdown into sections by ## headings
  const sections: Array<{ title: string; lines: string[] }> = []
  let current: { title: string; lines: string[] } | null = null

  for (const line of displayMarkdown.split('\n')) {
    const headingMatch = line.match(/^##\s+(.+)/)
    if (headingMatch) {
      if (current) sections.push(current)
      current = { title: headingMatch[1].trim(), lines: [] }
    } else if (current) {
      const trimmed = line.trim()
      if (trimmed) current.lines.push(trimmed)
    }
  }
  if (current) sections.push(current)

  // When executive panel is present, skip the "Executive Summary" section (already shown in panel)
  const filtered = sections.filter(s => !(hasPanel && s.title.toLowerCase().includes('executive summary')))
  if (filtered.length === 0) return null

  return (
    <div className="space-y-3">
      {filtered.map((section, idx) => (
        <details key={idx} open={idx === 0} className="group">
          <summary className="flex items-center gap-2 cursor-pointer text-xs font-medium text-[var(--color-text-muted)] uppercase tracking-wider hover:text-[var(--color-text-secondary)] transition-colors py-1">
            <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
            {section.title}
          </summary>
          <div className="bg-[var(--color-bg-secondary)]/60 border border-[var(--color-border)] rounded-lg p-3 mt-1.5 space-y-1.5">
            {section.lines.map((line, li) => {
              // Bold labels: **Label:** value
              const boldMatch = line.match(/^\*\*(.+?):\*\*\s*(.*)/)
              if (boldMatch) {
                return (
                  <div key={li} className="text-sm">
                    <span className="text-[var(--color-text-muted)] font-medium">{boldMatch[1]}: </span>
                    <span className="text-[var(--color-text)]">{boldMatch[2].replace(/^`(.*)`$/, '$1')}</span>
                  </div>
                )
              }
              // List items: - text
              if (line.startsWith('- ')) {
                return (
                  <div key={li} className="flex items-start gap-2 text-sm text-[var(--color-text-secondary)] pl-1">
                    <span className="text-[var(--color-text-faint)] mt-1.5 h-1 w-1 rounded-full bg-current shrink-0" />
                    {line.slice(2)}
                  </div>
                )
              }
              // Regular text
              return <p key={li} className="text-sm text-[var(--color-text-secondary)]">{line}</p>
            })}
          </div>
        </details>
      ))}
    </div>
  )
}

function StatusIcon({ status, degraded = false }: { status: string; degraded?: boolean }) {
  // Degraded = finished with failed stages (what used to be `partial`). Amber
  // warning triangle so the pipeline stays visible instead of falling through
  // to the neutral Clock fallback and looking "missing" — see BUG-004.
  if (degraded) return <AlertTriangle className="w-4 h-4 text-[var(--status-broken-ink)]" />
  if (status === 'completed' || status === 'passed') return <CheckCircle className="w-4 h-4 text-[var(--status-passed-ink)]" />
  if (status === 'failed') return <XCircle className="w-4 h-4 text-[var(--status-failed-ink)]" />
  if (status === 'running' || status === 'in_progress') return <RefreshCw className="w-4 h-4 text-[var(--color-text)] animate-spin" />
  if (status === 'skipped') return <ChevronRight className="w-4 h-4 text-[var(--color-text-muted)]" />
  return <Clock className="w-4 h-4 text-[var(--color-text-muted)]" />
}

function StageCard({ stage, showLLMMetrics = true }: { stage: AgentStageResult; showLLMMetrics?: boolean }) {
  const [open, setOpen] = useState(stage.status === 'failed')
  const meta = STAGE_META[stage.stage_name]
  if (!meta) return null
  const Icon = meta.icon

  const duration =
    stage.started_at && stage.completed_at
      ? Math.round(
          (new Date(stage.completed_at).getTime() - new Date(stage.started_at).getTime()) / 1000,
        )
      : null

  return (
    <div className={`rounded-lg p-3 ${STATUS_BG[stage.status] || 'bg-[var(--color-bg-secondary)]'}`}>
      <button
        className="w-full flex items-center gap-3 text-left"
        onClick={() => setOpen(v => !v)}
      >
        <StatusIcon status={stage.status} />
        <div className="p-1.5 rounded-md bg-[var(--color-bg-secondary)]/80">
          <Icon className={`w-3.5 h-3.5 ${STATUS_COLOUR[stage.status]}`} />
        </div>
        <div className="flex-1 min-w-0">
          <p className="text-sm font-medium text-[var(--color-text)]">{meta.label}</p>
          <p className="text-xs text-[var(--color-text-muted)]">{meta.description}</p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {/* Phase 6: Token and cost badges (hidden in rules/ML mode) */}
          {showLLMMetrics && stage.total_tokens != null && stage.total_tokens > 0 && (
            <span className="text-2xs bg-[var(--color-accent-muted)]/30 text-[var(--color-accent-ink)] px-1.5 py-0.5 rounded"
              title={`Input: ${stage.input_tokens ?? 0} / Output: ${stage.output_tokens ?? 0}`}
            >
              {formatNumber(stage.total_tokens)} tok
            </span>
          )}
          {showLLMMetrics && stage.cost_usd != null && stage.cost_usd > 0 && (
            <span className="text-2xs bg-[var(--status-broken-bg)] text-[var(--ui-warning-ink)] px-1.5 py-0.5 rounded">
              ${stage.cost_usd.toFixed(4)}
            </span>
          )}
          {stage.confidence_score != null && (
            <span className={`text-2xs px-1.5 py-0.5 rounded ${
              stage.confidence_score >= 80 ? 'bg-[var(--status-passed-bg)] text-[var(--ui-success-ink)]' :
              stage.confidence_score >= 50 ? 'bg-[var(--status-broken-bg)] text-[var(--ui-warning-ink)]' :
              'bg-[var(--status-failed-bg)] text-[var(--ui-danger-ink)]'
            }`}>
              {stage.confidence_score}%
            </span>
          )}
          {duration !== null && (
            <span className="text-xs text-[var(--color-text-muted)]">{duration}s</span>
          )}
          <span className={`text-xs ${STATUS_COLOUR[stage.status]}`} title={stage.status}>
            {stageStatusLabel(stage.status)}
          </span>
          {open ? <ChevronDown className="w-4 h-4 text-[var(--color-text-muted)]" /> : <ChevronRight className="w-4 h-4 text-[var(--color-text-muted)]" />}
        </div>
      </button>

      {/* All-green skip context shown inline without requiring expand */}
      {stage.status === 'skipped' && stage.skipped_reason && (
        <p className="mt-1 ml-10 text-2xs text-[var(--color-text-faint)] italic">{stage.skipped_reason}</p>
      )}

      {open && (stage.result_data || stage.error || stage.route_rationale || stage.total_tokens) && (
        <div className="mt-3 ml-10 space-y-2">
          {/* Phase 6: Observability details */}
          {(stage.total_tokens || stage.llm_calls_count || stage.evidence_count) && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {showLLMMetrics && stage.llm_calls_count != null && stage.llm_calls_count > 0 && (
                <div className="bg-[var(--color-bg-card)]/60 rounded p-2 text-center">
                  <div className="text-sm font-bold text-[var(--color-text)]">{stage.llm_calls_count}</div>
                  <div className="text-2xs text-[var(--color-text-muted)]">LLM Calls</div>
                </div>
              )}
              {showLLMMetrics && stage.total_tokens != null && stage.total_tokens > 0 && (
                <div className="bg-[var(--color-bg-card)]/60 rounded p-2 text-center">
                  <div className="text-sm font-bold text-[var(--color-accent-ink)]">{formatNumber(stage.total_tokens)}</div>
                  <div className="text-2xs text-[var(--color-text-muted)]">Tokens ({stage.input_tokens ?? 0}in/{stage.output_tokens ?? 0}out)</div>
                </div>
              )}
              {showLLMMetrics && stage.cost_usd != null && stage.cost_usd > 0 && (
                <div className="bg-[var(--color-bg-card)]/60 rounded p-2 text-center">
                  <div className="text-sm font-bold text-[var(--status-broken-ink)]">${stage.cost_usd.toFixed(4)}</div>
                  <div className="text-2xs text-[var(--color-text-muted)]">Est. Cost</div>
                </div>
              )}
              {stage.evidence_count != null && (
                <div className="bg-[var(--color-bg-card)]/60 rounded p-2 text-center">
                  <div className="text-sm font-bold text-[var(--color-accent-ink)]">{stage.evidence_count}</div>
                  <div className="text-2xs text-[var(--color-text-muted)]">Evidence Items</div>
                </div>
              )}
            </div>
          )}
          {stage.route_rationale && (
            <div className="bg-[var(--color-bg-card)]/60 rounded p-2 text-xs text-[var(--color-text-muted)]">
              <span className="text-[var(--color-text-muted)] font-medium">Route rationale: </span>
              {stage.route_rationale}
            </div>
          )}
          {stage.error_category && (
            <div className="text-2xs text-[var(--color-text-muted)]">
              Error category: <span className="text-[var(--status-failed-ink)]" title={stage.error_category}>{plainLabel(stage.error_category)}</span>
            </div>
          )}
          {stage.result_data && (
            <div className="bg-[var(--color-bg-card)]/60 rounded p-2 text-xs font-mono text-[var(--color-text-secondary)]">
              {Object.entries(stage.result_data).map(([k, v]) => (
                <div key={k} className="flex gap-2">
                  <span className="text-[var(--color-text-muted)]">{k}:</span>
                  <span>{String(v)}</span>
                </div>
              ))}
            </div>
          )}
          {stage.error && (
            <div className="bg-[var(--status-failed-bg)] border border-[var(--status-failed-bd)] rounded p-2 text-xs text-[var(--ui-danger-ink)]">
              {stage.error}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

type RowNote = { tone: 'ok' | 'error'; text: string }

/**
 * W04 AGT-04: Retry (resume) and Stop on one pipeline row, for QA engineers.
 *
 * The row's select control is itself a `<button>`, so these render in a
 * SIBLING container (`pipeline-row-actions`), never inside it (a button in a
 * button is invalid DOM). The server decides resume vs rerun; the note under
 * the row says which, or shows the server's refusal verbatim. A 409 that
 * carries `links.rerun` (review rejected, finished successfully, attempt
 * ceiling) offers "Start a new run" — offline or deep, as the row was; a live
 * pipeline gets no button.
 */
function usePipelineRowActions(pipeline: AgentPipelineRun, onChanged: () => void) {
  const [pending, setPending] = useState<'retry' | 'stop' | 'start' | null>(null)
  const [confirmingStop, setConfirmingStop] = useState(false)
  const [note, setNote] = useState<RowNote | null>(null)
  const [offerNewRun, setOfferNewRun] = useState(false)

  async function retry() {
    setPending('retry')
    setNote(null)
    setOfferNewRun(false)
    try {
      const res = await agentService.retryPipeline(pipeline.id)
      setNote({ tone: 'ok', text: retryOutcomeText(res) })
    } catch (err: unknown) {
      const conflict = readPipelineActionConflict(err)
      if (conflict) {
        setNote({ tone: 'error', text: conflictText(conflict) })
        setOfferNewRun(Boolean(conflict.links?.rerun) && pipeline.workflow_type !== 'live')
      } else {
        setNote({ tone: 'error', text: pipelineActionError(err, 'Retry failed') })
      }
    } finally {
      setPending(null)
      onChanged()
    }
  }

  async function stop() {
    setPending('stop')
    setNote(null)
    setOfferNewRun(false)
    try {
      const res = await agentService.cancelPipeline(pipeline.id)
      setNote({ tone: 'ok', text: cancelOutcomeText(res) })
    } catch (err: unknown) {
      const conflict = readPipelineActionConflict(err)
      setNote({ tone: 'error', text: conflict ? conflictText(conflict) : pipelineActionError(err, 'Stop failed') })
    } finally {
      setPending(null)
      setConfirmingStop(false)
      onChanged()
    }
  }

  async function startNewRun() {
    setPending('start')
    try {
      const res = await agentService.triggerPipeline(
        pipeline.test_run_id,
        pipeline.workflow_type === 'deep' ? 'deep' : 'offline',
      )
      // 200 "already in progress" is not a queued run: say what the server said.
      if (res && !res.task_id && res.message) toast(res.message)
      else toast.success(PIPELINE_QUEUED)
      setOfferNewRun(false)
      setNote(null)
    } catch (err: unknown) {
      setNote({ tone: 'error', text: pipelineActionError(err, 'Failed to start a new run') })
    } finally {
      setPending(null)
      onChanged()
    }
  }

  return { pending, confirmingStop, setConfirmingStop, note, offerNewRun, retry, stop, startNewRun }
}

const ROW_ACTION_BTN =
  'inline-flex items-center gap-1 rounded border border-[var(--color-border)] px-2 py-0.5 text-2xs text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] disabled:opacity-50 disabled:hover:bg-transparent'

/** `45 s`, `8 min`, `8 min 5 s`. */
function spanText(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds))
  if (s < 60) return `${s} s`
  const rest = s % 60
  return rest ? `${Math.floor(s / 60)} min ${rest} s` : `${Math.floor(s / 60)} min`
}

/**
 * D-153: a same-id resume restarts the row's clock, so "Duration" counts only the last attempt. A finished row
 * that took more than one attempt says so, with the time since it was first queued: `attempt 2 of 2 (8 min 5 s
 * in total)`. Null for a first attempt or a row that has not finished.
 */
function attemptText(pipeline: Pick<AgentPipelineRun, 'attempt' | 'created_at' | 'completed_at'>): string | null {
  const n = pipeline.attempt ?? 1
  if (n <= 1 || !pipeline.completed_at) return null
  const total = (new Date(pipeline.completed_at).getTime() - new Date(pipeline.created_at).getTime()) / 1000
  return Number.isFinite(total) ? `attempt ${n} of ${n} (${spanText(total)} in total)` : `attempt ${n} of ${n}`
}

const plainWords = (value: string) => (value === 'timeout' ? 'timed out' : value.replace(/_/g, ' '))

/** Issue 998: a stage as words, from the page's own stage names (`root_cause_analysis` → "root cause analysis"). */
const stageWords = (stageName: string) => STAGE_META[stageName]?.label.toLowerCase() ?? plainWords(stageName)

/**
 * Issue 998: the reason beside "Done with gaps", short enough for the row: the first step that failed or used
 * its fallback, then how many more. The whole list is the tag's title (`degradedTitle`).
 */
function degradedWhy(pipeline: Pick<AgentPipelineRun, 'stage_quality_detail'>): string {
  const issues = pipeline.stage_quality_detail?.issues ?? []
  if (issues.length === 0) return 'some steps did not finish cleanly'
  const [first] = issues
  const why = first.fallback_reason || first.error_category
  const what = first.status === 'failed' ? 'failed' : 'used its fallback'
  const more = issues.length > 1 ? `, and ${issues.length - 1} more` : ''
  return `${stageWords(first.stage_name)} ${what}${why && first.status === 'failed' ? `: ${plainWords(why)}` : ''}${more}`
}

/** The tint of a pipeline run's status pill: one of the standard pill's result tints, or the neutral one. */
function pipelinePillTone(status: PublicPipelineStatus, degraded: boolean): string {
  if (status === 'failed') return 'failed'
  if (status === 'in_progress') return 'in_progress'
  return degraded ? 'broken' : 'passed'
}

/** D-153: the gaps tag's title, from the stages that failed or used their fallback (the server's detail). */
function degradedTitle(pipeline: Pick<AgentPipelineRun, 'stage_quality_detail'>): string {
  const detail = pipeline.stage_quality_detail
  if (!detail || detail.issues.length === 0) return 'Some steps did not finish cleanly; the run finished without them.'
  const parts = detail.issues.map((issue) => {
    const why = issue.fallback_reason || issue.error_category
    const what = issue.status === 'failed' ? 'failed' : 'used its fallback'
    return `${plainWords(issue.stage_name)} ${what}${why ? ` (${plainWords(why)})` : ''}`
  })
  const ran = Math.max(detail.stages_run, detail.issues.length)
  return `${detail.issues.length} of ${ran} step${ran === 1 ? '' : 's'} did not finish cleanly: ${parts.join('; ')}`
}

/**
 * One pipeline run as one row of the pipelines list (UX redesign P5: a
 * one-line row, so the list stays short above the full-width AI report — it
 * was a card in a third-width column beside it). Same facts: status, workflow,
 * the run it analysed, when, how long, then the chips. W04 AGT-04: QA
 * engineers get Retry / Stop beside the row (siblings of its button).
 */
function PipelineRow({
  pipeline,
  onSelect,
  selected,
  canAct,
  onChanged,
}: {
  pipeline: AgentPipelineRun
  onSelect: () => void
  selected: boolean
  canAct: boolean
  onChanged: () => void
}) {
  const actions = usePipelineRowActions(pipeline, onChanged)
  const showRetry = canAct && isResumablePipeline(pipeline)
  const showStop = canAct && isPipelineInProgress(pipeline.status) && !pipeline.cancel_requested
  // A run a person stopped is never resumed (E7.4): offer the new run straight away.
  const showStartNew =
    canAct && Boolean(pipeline.cancel_requested) && !isPipelineInProgress(pipeline.status) &&
    pipeline.workflow_type !== 'live' && !actions.offerNewRun
  const started = pipeline.started_at ? formatCompactDateTime(pipeline.started_at) : '—'
  const duration =
    pipeline.started_at && pipeline.completed_at
      ? Math.round(
          (new Date(pipeline.completed_at).getTime() - new Date(pipeline.started_at).getTime()) / 1000,
        )
      : null
  const attempts = attemptText(pipeline)
  const reviewedAt =
    publicPipelineStatus(pipeline) === 'passed' &&
    pipeline.review_summary?.state === 'accepted' &&
    pipeline.review_summary?.settled_at
      ? formatCompactDateTime(pipeline.review_summary.settled_at)
      : null

  return (
    <div data-testid="pipeline-row" data-pipeline-id={pipeline.id}>
      <div className={`flex items-center ${selected ? 'bg-[var(--color-bg-secondary)]' : ''}`}>
        <button
          type="button"
          onClick={onSelect}
          aria-pressed={selected}
          className="flex-1 min-w-0 text-left px-3 py-2 flex flex-wrap items-center gap-x-3 gap-y-1 transition-colors hover:bg-[var(--color-bg-hover)]"
        >
          <StatusIcon status={publicPipelineStatus(pipeline)} degraded={isDegradedPipeline(pipeline)} />
          <span className="text-sm font-medium text-[var(--color-text)] capitalize">
            {pipeline.workflow_type} pipeline
          </span>
          {/* Run context: which run / suite this pipeline analysed. ``run_seq`` is
              the same per-(project, suite) "Run #N" shown on /runs + /live; falls
              back to the SDK build number, then to the raw run id, so there's
              always something identifying. */}
          <span className="text-xs font-semibold text-[var(--color-text-secondary)]">
            {pipeline.run_seq != null
              ? `Run #${pipeline.run_seq}`
              : pipeline.build_number
                ? `Build ${pipeline.build_number}`
                : `Run ${pipeline.test_run_id.slice(0, 8)}`}
          </span>
          {pipeline.suite_name && (
            <SuiteBadge primary={pipeline.suite_name} all={[pipeline.suite_name]} />
          )}
          <span className="text-xs text-[var(--color-text-muted)]">{started}</span>
          {duration !== null && (
            <span className="text-xs text-[var(--color-text-muted)]">Duration: {duration}s</span>
          )}
          {attempts && (
            <span data-testid="pipeline-attempt" className="text-xs text-[var(--color-text-muted)]">· {attempts}</span>
          )}
          <span className="ml-auto flex flex-wrap items-center gap-2">
            {/* E7.5: the chip only ever shows one of the four public statuses.
                Degradation is a quality qualifier, not a fifth status, so it gets
                its own tag and keeps the amber tone that BUG-004 needed. */}
            {/* Issue 998: the standard status pill with the words of `content/labels.ts`: "In progress",
                "Done, needs review", "Done", "Failed"; a finished run with gaps reads "Done with gaps" and
                says why beside it (the whole list is the tag's title). Never the stored status. */}
            <StatusBadge
              testId="pipeline-status-chip"
              status={pipelinePillTone(publicPipelineStatus(pipeline), isDegradedPipeline(pipeline))}
              label={pipelineStatusLabel(publicPipelineStatus(pipeline), isDegradedPipeline(pipeline))}
            />
            {isDegradedPipeline(pipeline) && (
              <span
                title={degradedTitle(pipeline)}
                data-testid="pipeline-quality-tag"
                className="max-w-[26rem] truncate text-2xs text-[var(--color-text-muted)]"
              >
                ({degradedWhy(pipeline)})
              </span>
            )}
            {reviewedAt && (
              <span data-testid="pipeline-reviewed-at" className="text-2xs text-[var(--color-text-muted)]">
                · reviewed {reviewedAt}
              </span>
            )}
            {/* E8.5: a finished report pipeline rests at `completed` until a person
                accepts its report (section 7.2); accepting moves it to `passed`. */}
            {/* The pill of a clean run already says "Done, needs review"; a run with gaps says it here. */}
            {publicPipelineStatus(pipeline) === 'completed' && isDegradedPipeline(pipeline) && (
              <span data-testid="pipeline-awaiting-review" className="text-2xs text-[var(--color-text-muted)]">
                needs review
              </span>
            )}
            {pipeline.status === 'retry_wait' && pipeline.attempt != null && (
              <span data-testid="pipeline-retry-detail" className="text-2xs text-[var(--color-text-muted)]">
                retrying · {pipeline.attempt}/{pipeline.max_attempts ?? '?'}
              </span>
            )}
            {pipeline.cancel_requested && isPipelineInProgress(pipeline.status) && (
              <span data-testid="pipeline-stopping" className="text-2xs text-[var(--color-text-muted)]">
                stopping
              </span>
            )}
          </span>
        </button>
        {(showRetry || showStop || showStartNew) && (
          <div data-testid="pipeline-row-actions" className="flex shrink-0 items-center gap-1.5 pr-3">
            {showStartNew && (
              <button
                type="button"
                data-testid="pipeline-start-new-run"
                onClick={() => void actions.startNewRun()}
                disabled={actions.pending !== null}
                title="This run was stopped, and a stopped run is not resumed"
                className={ROW_ACTION_BTN}
              >
                <Zap className="h-3 w-3" />
                {actions.pending === 'start' ? 'Queuing…' : 'Start a new run'}
              </button>
            )}
            {showRetry && (
              <button
                type="button"
                data-testid="pipeline-retry"
                onClick={() => void actions.retry()}
                disabled={actions.pending !== null}
                title="Retry this run: the server resumes it from its last completed stage, or starts a new run if the configuration changed"
                className={ROW_ACTION_BTN}
              >
                <RefreshCw className={`h-3 w-3 ${actions.pending === 'retry' ? 'animate-spin' : ''}`} />
                {actions.pending === 'retry' ? 'Retrying…' : 'Retry'}
              </button>
            )}
            {showStop && !actions.confirmingStop && (
              <button
                type="button"
                data-testid="pipeline-stop"
                onClick={() => actions.setConfirmingStop(true)}
                disabled={actions.pending !== null}
                title="Stop this run"
                className={ROW_ACTION_BTN}
              >
                <XCircle className="h-3 w-3" />
                Stop
              </button>
            )}
            {showStop && actions.confirmingStop && (
              <span data-testid="pipeline-stop-confirm" className="inline-flex items-center gap-1.5 text-2xs text-[var(--color-text-secondary)]">
                Stop this run?
                <button
                  type="button"
                  data-testid="pipeline-stop-confirm-yes"
                  onClick={() => void actions.stop()}
                  disabled={actions.pending !== null}
                  className={`${ROW_ACTION_BTN} !text-[var(--status-failed-ink)]`}
                >
                  {actions.pending === 'stop' ? 'Stopping…' : 'Stop run'}
                </button>
                <button
                  type="button"
                  data-testid="pipeline-stop-confirm-no"
                  onClick={() => actions.setConfirmingStop(false)}
                  disabled={actions.pending !== null}
                  className={ROW_ACTION_BTN}
                >
                  Keep running
                </button>
              </span>
            )}
          </div>
        )}
      </div>
      {actions.note && (
        <div className="flex flex-wrap items-center gap-2 px-3 pb-2">
          <p
            data-testid="pipeline-action-note"
            data-tone={actions.note.tone}
            role="status"
            className={`text-xs ${actions.note.tone === 'error' ? 'text-[var(--status-failed-ink)]' : 'text-[var(--color-text-secondary)]'}`}
          >
            {actions.note.text}
          </p>
          {actions.offerNewRun && (
            <button
              type="button"
              data-testid="pipeline-start-new-run"
              onClick={() => void actions.startNewRun()}
              disabled={actions.pending !== null}
              className={ROW_ACTION_BTN}
            >
              <Zap className="h-3 w-3" />
              {actions.pending === 'start' ? 'Queuing…' : 'Start a new run'}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

function LiveRunCard({ run }: { run: ActiveLiveRun }) {
  const completed = run.passed + run.failed + run.broken
  const progress = run.total > 0 ? (completed / run.total) * 100 : 0
  // D-0005: no rate before a test has been executed (skips alone are not a measurement).
  const liveRate = measuredRunPassRate({
    total_tests: run.total, pass_rate: run.pass_rate,
    passed_tests: run.passed, failed_tests: run.failed, broken_tests: run.broken,
  })

  return (
    <div className="card border border-[var(--color-border-light)] bg-[var(--color-bg-secondary)]/30">
      <div className="flex items-center gap-2 mb-2 flex-wrap">
        <Activity className="w-4 h-4 text-[var(--color-text)] animate-pulse" />
        {/* Per-(project, suite) Run #N — server-computed, stable across
            pages. Falls back to the SDK build_number for live sessions
            on legacy runs whose TestRun row hasn't been materialised yet. */}
        <span className="text-sm font-semibold text-[var(--color-text)]">
          {run.run_seq != null ? `Run #${run.run_seq}` : `Build ${run.build_number}`}
        </span>
        <SuiteBadge primary={run.suite_name} all={run.suite_name ? [run.suite_name] : null} />
        {/* When this run started — "Run #N" repeats per (project, suite), so
            the timestamp is what tells two same-numbered live runs apart. */}
        {(() => {
          const when = formatRunWhen(run.started_at)
          return when ? (
            <span className="text-2xs font-mono text-[var(--color-text-faint)] shrink-0 whitespace-nowrap">
              {when}
            </span>
          ) : null
        })()}
        <span className="ml-auto text-xs bg-[var(--color-bg-secondary)]/60 text-[var(--color-text)] px-2 py-0.5 rounded-full">
          LIVE
        </span>
      </div>
      {run.current_test && (
        <p className="text-xs text-[var(--color-text-muted)] truncate mb-2">
          Running: <span className="text-[var(--color-text-secondary)]">{run.current_test}</span>
        </p>
      )}
      <div className="grid grid-cols-4 gap-2 mb-2 text-center text-xs">
        <div><div className="text-[var(--status-passed-ink)] font-mono">{run.passed}</div><div className="text-[var(--color-text-muted)]">Pass</div></div>
        <div><div className="text-[var(--status-failed-ink)] font-mono">{run.failed}</div><div className="text-[var(--color-text-muted)]">Fail</div></div>
        <div><div className="text-[var(--status-skipped-ink)] font-mono">{run.skipped}</div><div className="text-[var(--color-text-muted)]">Skip</div></div>
        <div><div className="text-[var(--color-text)] font-mono" data-live-pass-rate="">{liveRate === null ? '—' : `${liveRate}%`}</div><div className="text-[var(--color-text-muted)]">Rate</div></div>
      </div>
      <div className="w-full h-1.5 bg-[var(--color-bg-secondary)] rounded-full overflow-hidden">
        <div
          className="h-full bg-[var(--color-bg-hover)] rounded-full transition-all"
          style={{ width: `${progress}%` }}
        />
      </div>
      <p className="text-xs text-[var(--color-text-muted)] mt-1">{completed}/{run.total} tests run</p>
    </div>
  )
}

function formatMoney(value: number | null | undefined) {
  const n = Number(value ?? 0)
  return `$${n.toFixed(n < 0.01 ? 4 : 2)}`
}

function ObservabilityPanel({ timeline }: { timeline?: PipelineTimeline }) {
  const obs = timeline?.agent_observability
  const alerts = timeline?.alerts ?? []
  if (!obs && alerts.length === 0) return null

  const costRatio = obs?.cost.budget_usd ? obs.cost.total_usd / obs.cost.budget_usd : 0
  const costTone = costRatio >= 1 ? 'text-[var(--status-failed-ink)]' : costRatio >= 0.75 ? 'text-[var(--status-broken-ink)]' : 'text-[var(--status-passed-ink)]'
  const fallbackTone = (obs?.fallback.count ?? 0) > 0 ? 'text-[var(--status-broken-ink)]' : 'text-[var(--status-passed-ink)]'
  const errorTone = (obs?.errors.count ?? 0) > 0 ? 'text-[var(--status-failed-ink)]' : 'text-[var(--status-passed-ink)]'
  const avgStageDuration = obs?.latency.avg_stage_duration_seconds == null
    ? '—'
    : `${obs.latency.avg_stage_duration_seconds}s`

  return (
    <div className="card border border-[var(--color-border)] bg-[var(--color-bg-secondary)]/30">
      <div className="flex items-center gap-2 mb-3">
        <Activity className="h-4 w-4 text-[var(--color-text)]" />
        <h3 className="text-sm font-semibold text-[var(--color-text-secondary)]">Pipeline Observability</h3>
        {alerts.length > 0 && (
          <span className="ml-auto text-2xs px-2 py-0.5 rounded bg-[var(--status-failed-bg)] text-[var(--ui-danger-ink)]">
            {alerts.length} alert{alerts.length === 1 ? '' : 's'}
          </span>
        )}
      </div>

      {obs && (
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-2 mb-3">
          <div className="rounded border border-[var(--color-border)] bg-[var(--color-bg-card)]/60 p-2">
            <div className={`text-sm font-semibold ${costTone}`}>{formatMoney(obs.cost.total_usd)}</div>
            <div className="text-2xs text-[var(--color-text-muted)]">Cost / {formatMoney(obs.cost.budget_usd)}</div>
          </div>
          <div className="rounded border border-[var(--color-border)] bg-[var(--color-bg-card)]/60 p-2">
            <div className="text-sm font-semibold text-[var(--color-accent-ink)]">{formatNumber(obs.tokens.total)}</div>
            <div className="text-2xs text-[var(--color-text-muted)]">{obs.tokens.llm_calls} LLM calls</div>
          </div>
          <div className="rounded border border-[var(--color-border)] bg-[var(--color-bg-card)]/60 p-2">
            <div className="text-sm font-semibold text-[var(--color-text)]">{avgStageDuration}</div>
            <div className="text-2xs text-[var(--color-text-muted)]">Avg stage</div>
          </div>
          <div className="rounded border border-[var(--color-border)] bg-[var(--color-bg-card)]/60 p-2">
            <div className={`text-sm font-semibold ${fallbackTone}`}>{obs.fallback.count}</div>
            <div className="text-2xs text-[var(--color-text-muted)]">Fallbacks</div>
          </div>
          <div className="rounded border border-[var(--color-border)] bg-[var(--color-bg-card)]/60 p-2">
            <div className={`text-sm font-semibold ${errorTone}`}>{obs.errors.count}</div>
            <div className="text-2xs text-[var(--color-text-muted)]">Stage errors</div>
          </div>
        </div>
      )}

      {alerts.length > 0 && (
        <div className="space-y-2">
          {alerts.map((alert, index) => (
            <div key={`${alert.type}-${index}`} className="rounded border border-[var(--status-failed-bd)] bg-[var(--status-failed-bg)] p-2">
              <div className="flex items-start gap-2">
                <AlertTriangle className="h-3.5 w-3.5 text-[var(--status-failed-ink)] mt-0.5 shrink-0" />
                <div className="min-w-0">
                  <p className="text-xs font-medium text-[var(--status-failed-ink)]">{alert.message}</p>
                  {alert.routing && (
                    <div className="mt-1 flex flex-wrap gap-1.5 text-2xs text-[var(--color-text-muted)]">
                      <span className="px-1.5 py-0.5 rounded bg-[var(--color-bg-secondary)]">owner: {alert.routing.primary_owner}</span>
                      <span className="px-1.5 py-0.5 rounded bg-[var(--color-bg-secondary)]">escalate: {alert.routing.escalation_owner}</span>
                      <span className="px-1.5 py-0.5 rounded bg-[var(--color-bg-secondary)]">{alert.routing.priority}</span>
                    </div>
                  )}
                  {alert.routing?.recommended_action && (
                    <p className="mt-1 text-2xs text-[var(--color-text-muted)]">{alert.routing.recommended_action}</p>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// ── W14 AGT-05 / AGT-06: the frame inside "Agent stages" ─────────

/** The row's recorded reason a project default was not used (`execution_metadata.workflow_default_reason`). */
function workflowReasonOf(pipeline: AgentPipelineRun | undefined): string | null {
  const reason = (pipeline?.execution_metadata as { workflow_default_reason?: unknown } | null | undefined)?.workflow_default_reason
  return typeof reason === 'string' && reason ? reason : null
}

type ComputeGraphModel = ReturnType<typeof mapPipelineToComputeGraph>

/** The strip's views, kept in `?ptab=` (the Run page owns `?tab=`); Graph is the clean URL. */
const PIPELINE_VIEWS = ['graph', 'audit', 'compare'] as const
type PipelineView = (typeof PIPELINE_VIEWS)[number]

/** The stages a pipeline ran, as a plain list: the frame's fallback when no graph is drawn. */
function PlainStageList({ stages }: { stages: AgentStageResult[] }) {
  return (
    <ul className="space-y-1">
      {stages.map((s) => (
        <li
          key={s.stage_name}
          className="flex items-center justify-between text-sm border-b border-[var(--color-border)] py-1.5"
        >
          <span className="text-sm" title={s.stage_name}>{STAGE_META[s.stage_name]?.label ?? plainLabel(s.stage_name)}</span>
          <span className="text-[var(--color-text-muted)]" title={s.status}>{stageStatusLabel(s.status)}</span>
        </li>
      ))}
    </ul>
  )
}

/** The hand-placed canvas (built-in offline), as it was: absolute nodes, a decision diamond, the 360 px rail. */
function HandCanvas({ computeGraph }: { computeGraph: ComputeGraphModel }) {
  // Default canvas selection: the first running stage (or first failed) so
  // the rail isn't empty on first paint. Applied during render rather than via
  // a cascading setState-in-effect; it converges in one pass and re-seeds if
  // the user clears the selection.
  const [canvasSelection, setCanvasSelection] = useState<SelectedId>(null)
  const initialCanvasId =
    (computeGraph.stages.find(s => s.status === 'running')
      ?? computeGraph.stages.find(s => s.status === 'failed')
      ?? computeGraph.stages[0])?.id ?? null
  if (canvasSelection === null && initialCanvasId != null) {
    setCanvasSelection(initialCanvasId)
  }
  return (
    <div className="flex" style={{ height: 600 }}>
      <ComputeCanvas
        stages={computeGraph.stages}
        decision={computeGraph.decision}
        edges={computeGraph.edges}
        selectedId={canvasSelection}
        onSelect={setCanvasSelection}
      />
      <RightRail
        selectedId={canvasSelection}
        stages={computeGraph.stages}
        decision={computeGraph.decision}
      />
    </div>
  )
}

/** Any other topology, from `/agentic-runtime` (read only while this graph is shown). */
function GenericGraph({ pipelineId, live, stages }: { pipelineId: string; live: boolean; stages: AgentStageResult[] }) {
  const { data: runtime, error } = useAgenticRuntime(pipelineId, live)
  if (runtime) return <GenericComputeCanvas run={runtime} />
  if (error) {
    return (
      <div className="px-6 py-5 space-y-3">
        <p className="text-sm text-[var(--ui-danger-ink)]">Could not load the pipeline graph.</p>
        <PlainStageList stages={stages} />
      </div>
    )
  }
  return <div className="flex justify-center py-8"><LoadingSpinner /></div>
}

/**
 * The Graph view (W14 AGT-06, contract §0.5): the hand canvas ONLY when it
 * describes the pipeline — every stage maps onto it AND the frozen workflow is
 * `offline@1` (or absent: a legacy row). Every other topology is drawn from
 * the runtime projection. Until the timeline (which carries `workflow_ref` and
 * whether the pipeline is live) has loaded, a pipeline the hand canvas cannot
 * place is listed, not guessed — and no runtime read is made.
 */
function PipelineGraph({ pipelineId, stages, timeline, computeGraph }: {
  pipelineId: string
  stages: AgentStageResult[]
  timeline?: PipelineTimeline
  computeGraph: ComputeGraphModel
}) {
  const useHandCanvas =
    computeGraph.unmapped.length === 0 && (timeline?.workflow_ref ?? 'offline@1') === 'offline@1'
  if (useHandCanvas) return <HandCanvas computeGraph={computeGraph} />
  if (!timeline) {
    return (
      <div className="px-6 py-5 space-y-3">
        <p className="text-sm text-[var(--color-text-secondary)]">
          This pipeline&apos;s stages are not on the offline compute graph.
          Showing the {stages.length} stage{stages.length === 1 ? '' : 's'} it
          actually ran:
        </p>
        <PlainStageList stages={stages} />
      </div>
    )
  }
  return (
    <GenericGraph
      pipelineId={pipelineId}
      live={publicPipelineStatus(timeline) === 'in_progress'}
      stages={stages}
    />
  )
}

/**
 * Graph · Audit · Compare (W14 AGT-05), at the top of the graph frame — on
 * `/agents` and on the Run page's Evidence tab (one component). Mounted only
 * while "Agent stages" is open, so nothing here is asked on page load. The
 * Audit badge comes from the timeline the page already polls; Compare offers
 * the run's other pipelines from the list the page already holds.
 */
function PipelineStagesFrame({ pipelineId, testRunId, stages, timeline, computeGraph }: {
  pipelineId: string
  testRunId: string
  stages: AgentStageResult[]
  timeline?: PipelineTimeline
  computeGraph: ComputeGraphModel
}) {
  const [view, setView] = useTabParam<PipelineView>(PIPELINE_VIEWS, 'graph', 'ptab')
  const { data: runPipelines = [] } = usePipelines(testRunId)
  const selected = runPipelines.find((p) => p.id === pipelineId) ?? null
  const candidates = selected ? compareCandidates(runPipelines, selected) : []
  const canCompare = candidates.length > 0
  const shown: PipelineView = view === 'compare' && !canCompare ? 'graph' : view
  const badge = auditBadge(timeline?.replay_integrity)
  const live = timeline ? publicPipelineStatus(timeline) === 'in_progress' : false
  const tabs: TabItem<PipelineView>[] = [
    { id: 'graph', label: 'Graph' },
    { id: 'audit', label: badge ? `Audit · ${badge}` : 'Audit' },
    { id: 'compare', label: 'Compare', disabled: !canCompare, title: canCompare ? undefined : COMPARE_NONE_TITLE },
  ]
  return (
    <div data-pipeline-frame="" className="rounded-2xl border border-[var(--color-border)] overflow-hidden">
      <Tabs items={tabs} value={shown} onChange={setView} ariaLabel="Pipeline views" className="px-2" />
      {shown === 'graph' && (
        <PipelineGraph pipelineId={pipelineId} stages={stages} timeline={timeline} computeGraph={computeGraph} />
      )}
      {shown === 'audit' && <PipelineAuditView pipelineId={pipelineId} live={live} />}
      {shown === 'compare' && selected && <PipelineCompareView selected={selected} candidates={candidates} />}
    </div>
  )
}

/// ── One pipeline's detail (the AI report + agent stages) ──────

/**
 * One pipeline's detail: the AI report (the pipeline's headline output) and
 * the agent stages behind it. The full-width report of this page (Pipeline
 * runs), and — since the UX redesign P4 (`/agents/run/:runId` redirects
 * there) — the AI report of the Run page's Evidence tab.
 *
 * Always mounted: with no pipeline it shows the placeholder (or a spinner
 * while `waiting` for the run's pipeline list), and its hooks are asked with
 * `null`, which fetches nothing. Mount it with `key={pipelineId}` so a newly
 * picked pipeline opens with its report expanded.
 */
export function PipelineDetail({
  pipelineId,
  testRunId,
  showLLMMetrics,
  waiting = false,
  defaultShowStages = false,
  workflowReason = null,
}: {
  pipelineId: string | null
  /** The run the pipeline analysed: the AI report is keyed on the run. */
  testRunId: string | null
  showLLMMetrics: boolean
  /** The pipeline is not known yet (its list is loading): a spinner, not the placeholder. */
  waiting?: boolean
  /**
   * The "Agent stages" disclosure open on arrival. Collapsed by default on
   * both pages since the UX redesign P5 (D3): the report is the answer, the
   * stages the mechanism behind it.
   */
  defaultShowStages?: boolean
  /** W14 AGT-08: why the project default was unavailable (the row's `workflow_default_reason`), for the workflow line's title. */
  workflowReason?: string | null
}) {
  // The AI report is shown by default (expanded) once a pipeline is selected —
  // it's the headline output of the pipeline, so users shouldn't have to click
  // "View AI report" to see it. The toggle still lets them collapse it. The
  // ``useRunSummary`` fetch below is gated on this, so default-true means the
  // report fetches as soon as a pipeline is picked.
  const [showSummary, setShowSummary] = useState(true)
  const { data: stages = [], isLoading: stagesLoading } = usePipelineStages(pipelineId)
  const { data: timeline } = usePipelineTimeline(pipelineId)
  const alertCount = timeline?.alerts?.length ?? 0
  const summaryStage = stages.find((stage) => stage.stage_name === 'summary')
  // Compute graph: map the backend's flat stage list into the
  // node/edge/decision shape the canvas expects. Derived purely from the
  // current pipeline's stages so it stays in lockstep with the rest of the
  // page (no extra fetch).
  const computeGraph = useMemo(
    () => mapPipelineToComputeGraph(stages as AgentStageResult[]),
    [stages],
  )
  // W14 AGT-08: which workflow ran and how it was chosen, from the timeline
  // already polled (no line for a legacy row).
  const workflowText = workflowLine(timeline)
  const {
    data: summary,
    isLoading: summaryLoading,
    error: summaryError,
  } = useRunSummary(showSummary ? testRunId : null)

  if (!pipelineId && waiting) {
    // The auto-selected pipeline is not known until the list arrives.
    // Without this the placeholder flashes on every dropdown change and
    // the panel still looks like it is refusing to load.
    return <div className="flex justify-center py-8"><LoadingSpinner /></div>
  }
  if (!pipelineId) {
    return (
      <div className="card flex flex-col items-center justify-center py-16 text-center">
        <Bot className="w-12 h-12 text-[var(--color-text-faint)] mb-3" />
        <p className="text-[var(--color-text-muted)]">Select a pipeline run to see agent stages</p>
      </div>
    )
  }
  if (stagesLoading) {
    return <div className="flex justify-center py-8"><LoadingSpinner /></div>
  }

  return (
    <>
      {/* The AI report leads.
          It is the pipeline's headline output — the reason `showSummary`
          defaults to true — but it used to render BELOW the stage
          detail, so a reader scrolled past the mechanism to reach the
          conclusion. Requested by the user 2026-09-18; the layout now
          matches the argument the code was already making. */}
      <div className="flex items-center gap-3 mb-1">
        <h3 className="text-sm font-semibold text-[var(--color-text-secondary)]">Run Report</h3>
        {workflowText && (
          <span
            data-workflow-line=""
            title={workflowReason ?? workflowText}
            className="min-w-0 truncate text-xs text-[var(--color-text-muted)]"
          >
            {workflowText}
          </span>
        )}
        <button
          onClick={() => setShowSummary(v => !v)}
          aria-expanded={showSummary}
          className="ml-auto flex items-center gap-1.5 text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)]"
        >
          <FileText className="w-3.5 h-3.5" />
          {showSummary ? 'Hide report' : 'View report'}
        </button>
      </div>

      {showSummary && (
        <div className="card">
          {summaryLoading ? (
            <div className="flex justify-center py-4">
              <LoadingSpinner size="sm" />
            </div>
          ) : summaryError ? (
            <div className="space-y-1">
              <p className="text-sm text-[var(--status-broken-ink)]">The report could not be loaded.</p>
              <p className="text-xs text-[var(--color-text-muted)]">
                {summaryStage?.error || 'The summary endpoint returned an error for this pipeline run.'}
              </p>
            </div>
          ) : !summary ? (
            <div className="space-y-1">
              <p className="text-sm text-[var(--color-text-muted)]">No summary available yet.</p>
              {summaryStage?.status === 'failed' && summaryStage.error && (
                <p className="text-xs text-[var(--color-text-muted)]">{summaryStage.error}</p>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              {/* E8.5: the report's human-review status (E8.3 envelope). */}
              <ReviewBanner envelope={summary} />
              {summary.executive_panel ? (
                <ExecutiveSummaryPanel panel={summary.executive_panel as unknown as import('@/services/runIntelligenceService').ExecutivePanel} />
              ) : (
                <div className="bg-[var(--color-bg-secondary)]/80 rounded-lg p-3">
                  <h4 className="text-xs font-semibold text-[var(--color-text-muted)] uppercase mb-1">Executive Summary</h4>
                  <p className="text-sm text-[var(--color-text)] leading-relaxed">{summary.executive_summary}</p>
                </div>
              )}
              <StructuredReportDetail markdown={summary.markdown_report} hasPanel={!!summary.executive_panel} />
            </div>
          )}
        </div>
      )}
      {/* Agent stages — the mechanism behind the report above, in a
          collapsed Disclosure (UX redesign P5, D3) so the conclusion stays
          on screen. Its alerts are counted on the header, so a collapsed
          section still says when something needs a look. */}
      <Disclosure
        title="Agent stages"
        summary={alertCount > 0 ? `${alertCount} alert${alertCount === 1 ? '' : 's'}` : undefined}
        defaultOpen={defaultShowStages}
        className="mt-4"
      >
        <div className="space-y-4">
      <ObservabilityPanel timeline={timeline} />

      {/* The graph frame: Graph · Audit · Compare (W14 AGT-05). Graph is
          the hand-placed canvas for the built-in offline pipeline and the
          generic DAG for every other topology (AGT-06) — an investigation
          used to fall back to a plain list, and a deep pipeline's eleven
          stages without a node vanished from the hand canvas. */}
      {testRunId ? (
        <PipelineStagesFrame
          pipelineId={pipelineId}
          testRunId={testRunId}
          stages={stages as AgentStageResult[]}
          timeline={timeline}
          computeGraph={computeGraph}
        />
      ) : (
        <div className="rounded-2xl border border-[var(--color-border)] overflow-hidden">
          <PipelineGraph
            pipelineId={pipelineId}
            stages={stages as AgentStageResult[]}
            timeline={timeline}
            computeGraph={computeGraph}
          />
        </div>
      )}

      <details className="card">
        <summary className="cursor-pointer text-sm font-semibold text-[var(--color-text-secondary)] flex items-center gap-2">
          <ChevronRight className="h-4 w-4 text-[var(--color-text-muted)]" />
          Raw stage cards
        </summary>
        <div className="mt-4 space-y-2">
          {stages.map((stage: AgentStageResult) => (
            <StageCard key={stage.stage_name} stage={stage} showLLMMetrics={showLLMMetrics} />
          ))}
        </div>
      </details>
        </div>
      </Disclosure>

      {/* The chevron-flow timeline (real stages, skip reasons, event
          history) — collapsed at the bottom of the page. */}
      <Disclosure title="Pipeline" defaultOpen={false} className="mt-4">
        <WorkflowTimeline
          title="Workflow Progress"
          subtitle="The agent pipeline path for this run, including skip reasons and event history."
          stages={(timeline?.stages ?? stages) as AgentStageResult[]}
          events={timeline?.events}
          showInspector
          showEventFeed
        />
      </Disclosure>
    </>
  )
}

// ── Main page ──────────────────────────────────────────────────

// Issue 998: the badge prints the engine's one name (`content/labels.ts`), so only the tint is kept here.
const MODE_BADGE: Record<string, { colour: string }> = {
  llm:   { colour: 'bg-[var(--color-accent-muted)]/30 text-[var(--color-accent-ink)]' },
  ml:    { colour: 'bg-[var(--color-accent-muted)]/30 text-[var(--color-accent-ink)]' },
  rules: { colour: 'bg-[var(--status-broken-bg)] text-[var(--ui-warning-ink)]' },
  auto:  { colour: 'bg-[var(--status-passed-bg)] text-[var(--ui-success-ink)]' },
}

/**
 * A run as the picker names it: `<suite> · <build label> · Run #N`, the
 * attributes a user recognises (never the run UUID). D-67: the build label
 * first, as on /runs (`runIdent`); `Run #N` repeats in every suite.
 */
function runOptionLabel(r: {
  id?: string | null
  primary_suite_name?: string | null
  suite_names?: string[] | null
  run_seq?: number | null
  build_number: string | number
}): string {
  const suite = r.primary_suite_name || (r.suite_names && r.suite_names[0]) || 'Unknown suite'
  return `${suite} · ${runIdent(r)}`
}

/**
 * `/agents` — "Pipeline runs" (UX redesign P5, owner decision D3). Since
 * issue 991 it is in the sidebar's entry for using the AI features (a tab of
 * Ask AI, or its own item where the chat cannot run), not under Admin.
 *
 * Top to bottom: the compact header; ONE toolbar row with the ONE run picker
 * (and, for QA engineers, the trigger that acts on the run it picked); the
 * run's pipelines (or the recent ones) as one-line rows; the selected
 * pipeline's AI report at full width (`[data-primary]`), with its agent
 * stages and timeline in collapsed disclosures below it; live executions,
 * when there are any, collapsed at the bottom.
 */
export default function AgentStatusPage() {
  // The run on screen: `?run=` (UX redesign P4 — the old `/agents/run/:runId`
  // now redirects to the Run page's Evidence tab, so the picker keeps the run
  // in the query instead). `:runId` is still read for a page mounted on the
  // old path.
  const { runId: routeRunId } = useParams<{ runId?: string }>()
  const [searchParams] = useSearchParams()
  const runId = routeRunId ?? searchParams.get('run') ?? undefined
  const navigate = useNavigate()
  // The selected pipeline is stored WITH the run it belongs to, and read back
  // only when that run is still the one on screen.
  //
  // It used to be a bare id, reset on a project change and on a card click but
  // never on a RUN change. The run picker navigates to a new run, so
  // `usePipelines(runId)` refetched correctly while every panel keyed on the
  // id — `usePipelineStages`, `usePipelineTimeline`, the compute graph, the AI
  // report — kept rendering the previous run's pipeline under the new run's
  // header. That is the user-reported "selecting a run does not refresh the
  // page" (2026-09-18).
  //
  // Derived rather than reset in an effect: an effect that calls setState on
  // `runId` triggers a cascading render (and eslint rejects it), and it can
  // only ever react *after* a render in which the stale id was still live.
  // Pairing the id with its run makes the stale state unrepresentable instead.
  // Clearing it was only HALF the fix, and the other half is BUG-011 (reported
  // again 2026-09-19). Dropping the stale id left `selectedPipeline` null, so
  // the report fell back to "Select a pipeline run to see agent stages" — the
  // same placeholder for every run the user picked. Measured against the
  // reference K3s install: four different runs, four different pipeline lists, and an
  // identical empty panel each time. Replacing the wrong pipeline with NO
  // pipeline reads as "selecting a run changes nothing", which is what was
  // reported, and it made a second click mandatory.
  //
  // So a run chosen in the picker now also opens that run's newest pipeline
  // (`pipelines` is sorted created_at-descending just below). Runs carry 0, 2
  // or 13 pipelines on the reference K3s install, so "the one pipeline" is not a safe
  // assumption — newest-first is, and it matches what the "Run #N" label leads
  // the reader to expect. A run with no pipelines keeps the placeholder, which
  // is honest there: the pipelines list explains the absence.
  const [selection, setSelection] = useState<
    { forRunId: string | undefined; pipelineId: string; testRunId: string } | null
  >(null)
  const selectionMatchesRoute = selection != null && selection.forRunId === runId
  const { data: aiConfig } = useAIConfig()
  // Recent runs feed the run picker so users can browse pipelines across runs
  // instead of only the one in the URL. Size matches the pagination
  // convention applied elsewhere.
  const { data: recentRunsList } = useRuns({ page: 1, size: 25 })
  const recentRuns = recentRunsList?.items ?? []
  const analysisMode = aiConfig?.analysis_mode ?? 'auto'
  const showLLMMetrics = analysisMode !== 'rules' && analysisMode !== 'ml'

  useProjectChangeRedirect('/agents', Boolean(runId), recentRuns.find((r) => r.id === runId)?.project_id)
  // The next pipeline the user picks shows its report without a click: the
  // detail panel is keyed on the pipeline, so it remounts expanded.
  useProjectChangeReset(() => setSelection(null))

  const { data: rawPipelines = [], isLoading: pipelinesLoading, mutate: mutatePipelines } = usePipelines(runId)
  // W04 AGT-04: a Retry / Stop / new run is followed by a revalidation of the
  // list. Optional call: page tests mock the hook without `mutate`.
  const refreshPipelines = () => { void mutatePipelines?.() }
  // Sort descending by created_at client-side as a defensive guarantee
  const pipelines = [...rawPipelines].sort(
    (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
  )
  // Only when a specific run is on the route. On `/agents` the list spans many
  // runs, so there is no "this run's pipeline" to open and the placeholder is
  // the correct first screen.
  //
  // Derived, not an effect: it cannot render a frame with the old run's
  // pipeline, and an explicit row click still wins because clicking stores
  // `forRunId` = the run on screen, which makes `selectionMatchesRoute` true
  // from then on.
  const autoPipeline = runId ? pipelines[0] ?? null : null
  const selectedPipeline = selectionMatchesRoute
    ? selection.pipelineId
    : autoPipeline?.id ?? null
  const selectedRunId = selectionMatchesRoute
    ? selection.testRunId
    : autoPipeline?.test_run_id ?? null
  const { data: liveRuns = [] } = useActiveLiveRuns()

  const { isQaEngineer } = usePermissions()
  const [triggerSubmitting, setTriggerSubmitting] = useState(false)
  // W14 AGT-08: the in-page workflow picker, opened by the chevron beside
  // Trigger pipeline (which stays ONE click: the project default).
  const [pickerOpen, setPickerOpen] = useState(false)
  // W23c AGT-11: the in-page Try-an-agent section, toggled by its header button (D-14: nothing is rendered or
  // read while it is closed, so the page's default load and height are unchanged); `?invocation=` opens it.
  const [tryOpen, setTryOpen] = useState(() => Boolean(searchParams.get('invocation')))
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  // The picked run's own project (the workflows and defaults are that
  // project's); the active project when the run is not among the recent ones.
  const pickerProjectId =
    recentRuns.find((r) => r.id === runId)?.project_id
    ?? (activeProjectId && activeProjectId !== ALL_PROJECTS_ID ? activeProjectId : null)

  // ONE run picker (UX redesign P5, D3). There used to be two selects over the
  // same 25 recent runs: this one (the view) and, under the pipelines, a
  // "Trigger a pipeline manually" select that only armed a trigger button.
  // Users read the second as a view selector and reported twice that picking
  // in it changed nothing (BUG-011). Now the run picked here is the run on
  // screen AND the run the trigger queues a pipeline for.
  const pickRun = (id: string) => {
    navigate(id ? `/agents?run=${encodeURIComponent(id)}` : '/agents')
  }

  // A row picked from the recent list opens ITS run: the picker, the URL and
  // the list follow, so the report on screen always belongs to the run in the
  // picker. On a run's own list it only selects.
  function openPipeline(p: AgentPipelineRun) {
    // The detail panel is keyed on the pipeline, so a newly picked one opens
    // with its AI report expanded.
    setSelection({ forRunId: p.test_run_id, pipelineId: p.id, testRunId: p.test_run_id })
    if (p.test_run_id !== runId) pickRun(p.test_run_id)
  }

  async function handleTrigger() {
    if (!runId) return
    setTriggerSubmitting(true)
    try {
      await agentService.triggerPipeline(runId)
      toast.success(PIPELINE_QUEUED)
    } catch (err: unknown) {
      const detail =
        serverReason(err) ??
        (err as Error)?.message ??
        'Failed to trigger pipeline'
      toast.error(detail)
    } finally {
      setTriggerSubmitting(false)
    }
  }

  // A `?run=` older than the 25 recent runs (a link from the Run page) gets
  // its own option, named from its pipelines, so the picker never reads
  // "All recent pipelines" over one run's view.
  const pickedRunMissing = runId != null && !recentRuns.some((r) => r.id === runId)
  const pickedRunLabel = (() => {
    const p = pipelines[0]
    if (!runId) return ''
    if (!p) return `Run ${runId.slice(0, 8)}`
    return `${p.suite_name || 'Unknown suite'} · ${runIdent({ id: runId, build_number: p.build_number, run_seq: p.run_seq })}`
  })()
  const pickedRun = recentRuns.find((r) => r.id === runId)
  const anchorLabel = runId ? (pickedRun ? runOptionLabel(pickedRun) : pickedRunLabel) : null

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Pipeline runs"
        subtitle="Each analysis pipeline run, with its report and agent stages"
        helpTopic={helpTopicParam('/agents')}
        actions={
          <>
            {isQaEngineer && (
              <button
                type="button"
                aria-expanded={tryOpen}
                aria-controls="try-agent"
                onClick={() => setTryOpen((open) => !open)}
                className="inline-flex items-center gap-1.5 rounded border border-[var(--color-border)] px-2.5 py-1 text-xs text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
              >
                <FlaskConical className="h-3.5 w-3.5" /> {TRY_AGENT_LABEL}
              </button>
            )}
            <ScopedLink
              to="/agents/workflows"
              className="inline-flex items-center gap-1.5 rounded border border-[var(--color-border)] px-2.5 py-1 text-xs text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
            >
              <GitBranch className="h-3.5 w-3.5" /> Workflow editor
            </ScopedLink>
          </>
        }
      />

      {isQaEngineer && tryOpen && (
        <TryAgentPanel runId={runId} runLabel={anchorLabel} projectId={pickerProjectId} onClose={() => setTryOpen(false)} />
      )}

      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="agent-run-picker" className="text-xs text-[var(--color-text-muted)]">Test suite &amp; build</label>
        <select
          id="agent-run-picker"
          value={runId ?? ''}
          onChange={(e) => pickRun(e.target.value)}
          className="text-xs bg-[var(--color-bg-secondary)] border border-[var(--color-border)] rounded px-2 py-1 max-w-[320px] truncate"
        >
          <option value="">— All recent pipelines —</option>
          {pickedRunMissing && <option value={runId}>{pickedRunLabel}</option>}
          {recentRuns.map((r) => (
            <option key={r.id} value={r.id}>{runOptionLabel(r)}</option>
          ))}
        </select>
        {isQaEngineer && (
          // Manual trigger — useful when the auto-trigger was lost (worker
          // crash, etc.). It queues the project's default pipeline for the run
          // picked just left of it (W14 AGT-08: the router no longer pins
          // built-in offline; the same one-click body); with no run picked
          // there is nothing to queue. The chevron joined to it opens the
          // in-page picker to queue another workflow.
          <span data-trigger-split="" className="inline-flex items-stretch">
            <button
              type="button"
              onClick={() => void handleTrigger()}
              disabled={!runId || triggerSubmitting}
              title={runId
                ? TRIGGER_DEFAULT_TITLE
                : 'Pick a test suite & build first: the pipeline is queued for that run'}
              className="inline-flex items-center gap-1.5 rounded-l border border-[var(--color-border)] px-2.5 py-1 text-xs text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] disabled:opacity-50 disabled:hover:bg-transparent"
            >
              {triggerSubmitting
                ? <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                : <Zap className="h-3.5 w-3.5" />}
              Analyse
            </button>
            <button
              type="button"
              aria-label="Choose workflow"
              aria-expanded={pickerOpen && Boolean(runId)}
              title={runId ? CHOOSE_WORKFLOW_TITLE : 'Pick a test suite & build first: the pipeline is queued for that run'}
              onClick={() => setPickerOpen((open) => !open)}
              disabled={!runId}
              className="inline-flex w-6 items-center justify-center rounded-r border border-l-0 border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] disabled:opacity-50 disabled:hover:bg-transparent"
            >
              <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
            </button>
          </span>
        )}
        <span
          data-analysis-engine-badge=""
          title={`The analysis engine in use (${analysisMode})`}
          className={`ml-auto text-xs px-2 py-1 rounded font-medium ${MODE_BADGE[analysisMode]?.colour ?? MODE_BADGE.auto.colour}`}
        >
          Engine: {analysisEngineLabel(analysisMode)}
        </span>
      </div>

      {isQaEngineer && pickerOpen && runId && (
        <WorkflowPicker
          projectId={pickerProjectId}
          runId={runId}
          onClose={() => setPickerOpen(false)}
          onQueued={refreshPipelines}
        />
      )}

      <section aria-label="Pipelines" className="space-y-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-text-muted)]">
          {runId ? "This run's pipelines" : 'Recent pipelines'}
        </h2>
        {pipelinesLoading ? (
          <LoadingSpinner size="sm" />
        ) : pipelines.length === 0 ? (
          <div className="card border border-[var(--color-border)] bg-[var(--color-bg-secondary)]/30 p-4 text-sm space-y-3">
            <div className="flex items-start gap-2">
              <Bot className="h-4 w-4 mt-0.5 text-[var(--color-text-muted)] flex-shrink-0" />
              <div>
                <p className="font-medium text-[var(--color-text)]">No agent pipelines yet</p>
                <p className="text-xs text-[var(--color-text-muted)] mt-0.5">
                  Active analysis engine: <span className="text-[var(--color-text-secondary)]">{analysisEngineLabel(analysisMode)}</span>.
                  Pipelines are recorded once a test run finalises.
                </p>
              </div>
            </div>

            {liveRuns.length > 0 && (
              <p className="text-xs text-[var(--status-broken-ink)] border-t border-[var(--color-border)] pt-2">
                {liveRuns.length} live run{liveRuns.length === 1 ? '' : 's'} still streaming.
                Pipelines fire after each run sends a <code className="px-1 bg-[var(--color-bg-secondary)] rounded">run_complete</code> event.
                Stale runs are auto-closed after 15 min idle.
              </p>
            )}

            <div className="text-xs text-[var(--color-text-muted)] space-y-1">
              <p className="font-medium text-[var(--color-text-secondary)]">To get a pipeline running:</p>
              <ul className="list-disc list-inside space-y-0.5 marker:text-[var(--color-text-faint)]">
                <li>Stream tests via the SDK (<code className="px-1 bg-[var(--color-bg-secondary)] rounded">LiveStream</code>) or <code className="px-1 bg-[var(--color-bg-secondary)] rounded">POST /api/v1/stream/ingest</code> with a closing <code className="px-1 bg-[var(--color-bg-secondary)] rounded">run_complete</code> event.</li>
                <li>Or upload a JUnit / Allure / TestNG report at <Link to="/runs" className="text-[var(--color-text-secondary)] underline">/runs</Link>.</li>
                <li>The pipeline runs with every analysis engine ({(['llm', 'ml', 'rules', 'auto'] as const).map(analysisEngineLabel).join(', ')}). The engine only changes how each stage works.</li>
              </ul>
            </div>

            {analysisMode === 'llm' && (
              <p className="text-xs text-[var(--color-text-muted)] border-t border-[var(--color-border)] pt-2">
                <span className="text-[var(--color-accent-ink)] font-medium">LLM mode tip:</span>{' '}
                the analysis stage needs a reachable LLM (Ollama with the configured model pulled, or a hosted provider).
                If the LLM is unavailable the pipeline still runs and falls back to the rules engine — the row will appear here either way.
              </p>
            )}
          </div>
        ) : (
          // Bounded: a run's 1-2 rows sit above the report; the recent list
          // (up to 100) scrolls in place instead of pushing the report down.
          // `relative` keeps sr-only descendants inside the scroll box.
          <div
            data-testid="pipeline-list"
            className="card !p-0 relative max-h-60 overflow-y-auto divide-y divide-[var(--color-border)]"
          >
            {pipelines.map((p: AgentPipelineRun) => (
              <PipelineRow
                key={p.id}
                pipeline={p}
                selected={selectedPipeline === p.id}
                onSelect={() => openPipeline(p)}
                canAct={isQaEngineer}
                onChanged={refreshPipelines}
              />
            ))}
          </div>
        )}
      </section>

      {/* The AI report, full width: the page's answer. */}
      <section aria-label="Run report" data-primary="" className="space-y-3">
        <PipelineDetail
          key={selectedPipeline ?? 'none'}
          pipelineId={selectedPipeline}
          testRunId={selectedRunId}
          showLLMMetrics={showLLMMetrics}
          waiting={Boolean(runId) && pipelinesLoading}
          workflowReason={workflowReasonOf(pipelines.find((p) => p.id === selectedPipeline))}
        />
      </section>

      {/* Live runs: what will produce the next pipelines — long tail here. */}
      {liveRuns.length > 0 && (
        <Disclosure title="Live executions" summary={`${liveRuns.length} running`}>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {liveRuns.map((run) => (
              <LiveRunCard key={run.run_id} run={run} />
            ))}
          </div>
        </Disclosure>
      )}
    </div>
  )
}
