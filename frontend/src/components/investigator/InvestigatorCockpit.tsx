/**
 * Investigator cockpit (shadow / suggest / act).
 *
 * Renders as an "Agent Investigation" section on the Deep Investigation page:
 *   - "Investigate this run" CTA (tooltip-disabled when no run in scope, the
 *     project AgentConfig disables the agent, or the viewer lacks QA Engineer).
 *     409 on start → attach to the already-running investigation.
 *   - Hypothesis matrix: 5 fixed cards (Infrastructure / Commit-caused /
 *     Environment / Known-flaky / Regression) with live status, confidence +
 *     basis chip (same calibrated/estimated pattern as AIAnalysisPanel), a
 *     summary line, and an expandable evidence list (url_path → internal link).
 *   - Verdict panel when complete — clearly AI-labeled, the recommended actions
 *     as text, and (W15 AGT-02) the verdict's typed **Proposed actions**: one
 *     row per action with the state of its ledger row (the detail's
 *     `proposals`: Waiting for approval / Executed / Rejected / Replaced …, or
 *     "Shadow mode — not proposed"); for a QA lead a **Review** link into
 *     Inbox › Approvals › Agent actions and a **Do it myself** — the existing
 *     in-page Propose quarantine form under the row, or a link to the Run page
 *     that already does the job. No modal; titles render as text. The mode
 *     line says what the mode does: shadow took no action, suggest waits for
 *     a person, act runs an approved proposal (audited, undoable).
 *   - Run controls: cancel while active; spend-vs-budget mini bars; a details
 *     footer with trigger, model, and prompt-registry versions.
 *   - Past investigations for the run (falling back to the project) that
 *     re-point the cockpit.
 *
 * Polling: useInvestigation refreshes every 2.5 s while the status is
 * queued/running/synthesizing and stops on terminal statuses.
 */
import { Fragment, useMemo, useState, type CSSProperties } from 'react'
import { Link } from 'react-router-dom'
import { isAxiosError } from 'axios'
import {
  Boxes, Check, ChevronDown, ChevronRight, GitCommit, HelpCircle, Loader2,
  Play, Repeat, Server, Sparkles, StopCircle, TrendingDown, X,
} from 'lucide-react'
import toast from 'react-hot-toast'
import { clsx } from 'clsx'
// US-15.1: the basis chip is shared trust chrome — this file used to carry a
// third verbatim copy of the label/tooltip mapping.
import { BasisChip } from '@/components/ai/AISuggestion'
import ProposeQuarantineModal from '@/components/quarantine/ProposeQuarantineModal'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useAgentPolicies } from '@/hooks/useAgentGovernance'
import { useSlotCloser } from '@/hooks/useSlotCloser'
import { useInvestigation, useInvestigations } from '@/hooks/useInvestigation'
import { usePermissions } from '@/hooks/usePermissions'
import { investigatorService } from '@/services/investigatorService'
import {
  isInvestigationActive,
  type HypothesisId,
  type InvestigationDetail,
  type InvestigationHypothesis,
  type InvestigationSummary,
} from '@/types/investigator'
import { formatNumber, formatRunWhen } from '@/utils/formatters'
import {
  ACT_MODE_LINE,
  DO_IT_MYSELF_LABEL,
  PROPOSED_ACTIONS_HEADING,
  REVIEW_HREF,
  REVIEW_LABEL,
  SUGGEST_MODE_LINE,
  cockpitActionRows,
  type CockpitActionRow,
  type CockpitTone,
} from './cockpitActionsModel'

// ── Hypothesis metadata (fixed 5-card matrix) ────────────────────────────

const HYPOTHESIS_ORDER: HypothesisId[] = ['infra', 'commit', 'environment', 'known_flaky', 'regression']

const HYPOTHESIS_META: Record<HypothesisId, { title: string; icon: typeof Server }> = {
  infra:       { title: 'Infrastructure', icon: Server },
  commit:      { title: 'Commit-caused',  icon: GitCommit },
  environment: { title: 'Environment',    icon: Boxes },
  known_flaky: { title: 'Known-flaky',    icon: Repeat },
  regression:  { title: 'Regression',     icon: TrendingDown },
}

const TRIGGER_LABEL: Record<string, string> = {
  'manual':             'manual',
  'auto:newly_failing': 'auto · newly failing',
  'auto:gate_no_go':    'auto · gate No-Go',
}

// ── Small atoms ──────────────────────────────────────────────────────────

function ModeChip({ mode }: { mode: string }) {
  return (
    <span
      className="inline-flex items-center px-1.5 py-px rounded-full eyebrow uppercase"
      style={{
        background: 'var(--color-bg-secondary)',
        border: '1px solid var(--color-border)',
        color: 'var(--color-text-secondary)',
      }}
    >
      {mode}
    </span>
  )
}

function HypothesisStatusIcon({ status }: { status: InvestigationHypothesis['status'] }) {
  if (status === 'pending') {
    return <Loader2 className="h-3.5 w-3.5 animate-spin" style={{ color: 'var(--color-text-faint)' }} aria-label="pending" />
  }
  if (status === 'running') {
    return (
      <span
        className="inline-block h-2.5 w-2.5 rounded-full animate-pulse"
        style={{ background: 'var(--color-accent)' }}
        aria-label="running"
      />
    )
  }
  if (status === 'validated') {
    return <Check className="h-3.5 w-3.5" strokeWidth={3} style={{ color: 'var(--status-passed-ink)' }} aria-label="validated" />
  }
  if (status === 'invalidated') {
    return <X className="h-3.5 w-3.5" strokeWidth={3} style={{ color: 'var(--color-text-faint)' }} aria-label="invalidated" />
  }
  return <HelpCircle className="h-3.5 w-3.5" style={{ color: 'var(--gate-conditional)' }} aria-label="inconclusive" />
}

/** Spend-vs-budget mini bar (llm calls / tokens / seconds). */
function BudgetBar({ label, used, max, format }: { label: string; used: number; max: number; format?: (n: number) => string }) {
  const fmt = format ?? ((n: number) => formatNumber(n, { maximumFractionDigits: 3 }))
  const pct = max > 0 ? Math.min(100, (used / max) * 100) : 0
  const over = max > 0 && used >= max
  return (
    <div className="min-w-0">
      <div className="flex justify-between text-2xs text-[var(--color-text-muted)] mb-0.5">
        <span>{label}</span>
        <span className="tabular-nums">{fmt(used)} / {fmt(max)}</span>
      </div>
      <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'var(--color-bg-secondary)' }}>
        <i
          className="block h-full"
          style={{ width: `${pct}%`, background: over ? 'var(--gate-no-go)' : 'var(--color-accent)' }}
        />
      </div>
    </div>
  )
}

// ── Hypothesis card ──────────────────────────────────────────────────────

function HypothesisCard({ id, hypothesis }: { id: HypothesisId; hypothesis: InvestigationHypothesis | null }) {
  const [expanded, setExpanded] = useState(false)
  const meta = HYPOTHESIS_META[id]
  const Icon = meta.icon
  const status = hypothesis?.status ?? 'pending'
  const muted = status === 'invalidated' || status === 'pending'
  const confColor =
    status === 'validated' ? 'var(--status-passed-ink)'
    : status === 'inconclusive' ? 'var(--status-broken-ink)'
    : 'var(--color-text-secondary)'

  return (
    <div
      data-testid={`hypothesis-${id}`}
      className={clsx('rounded-md border flex flex-col gap-1.5', muted && 'opacity-70')}
      style={{
        padding: '10px 12px',
        background: 'var(--color-bg)',
        borderColor: status === 'validated' ? 'var(--status-passed-bd)' : 'var(--color-border)',
      }}
    >
      <div className="flex items-center gap-2">
        <Icon className="h-3.5 w-3.5 text-[var(--color-text-muted)]" />
        <span className="text-sm font-semibold text-[var(--color-text)] flex-1 truncate">
          {hypothesis?.title || meta.title}
        </span>
        <HypothesisStatusIcon status={status} />
      </div>

      <div className="flex items-center gap-1.5">
        {hypothesis ? (
          <>
            <span className="text-sm font-bold tabular-nums" style={{ color: confColor }}>
              {hypothesis.confidence}%
            </span>
            <BasisChip basis={hypothesis.confidence_basis} />
          </>
        ) : (
          <span className="text-2xs text-[var(--color-text-faint)]">awaiting agent</span>
        )}
      </div>

      {hypothesis?.summary && (
        <p className="text-xs m-0 leading-[1.45]" style={{ color: 'var(--color-text-secondary)' }}>
          {hypothesis.summary}
        </p>
      )}

      {hypothesis && hypothesis.evidence.length > 0 && (
        <div>
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            aria-expanded={expanded}
            className="inline-flex items-center gap-1 text-2xs font-medium hover:underline"
            style={{ color: 'var(--color-accent-ink)' }}
          >
            {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
            {hypothesis.evidence.length} evidence item{hypothesis.evidence.length === 1 ? '' : 's'}
          </button>
          {expanded && (
            <ul className="m-0 mt-1.5 p-0 flex flex-col gap-1.5 list-none">
              {hypothesis.evidence.map((ev, i) => (
                <li
                  key={i}
                  className="rounded border px-2 py-1.5 text-2xs"
                  style={{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }}
                >
                  <div className="flex items-center gap-1.5">
                    <span className="font-semibold text-[var(--color-text)]">{ev.label}</span>
                    <span
                      className="eyebrow uppercase px-1 rounded-sm"
                      style={{ background: 'var(--color-bg-hover)', color: 'var(--color-text-muted)' }}
                    >
                      {ev.kind}
                    </span>
                    {ev.url_path && (
                      <Link to={ev.url_path} className="ml-auto hover:underline whitespace-nowrap" style={{ color: 'var(--color-accent-ink)' }}>
                        view →
                      </Link>
                    )}
                  </div>
                  <div className="text-[var(--color-text-muted)] mt-0.5">{ev.detail}</div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

// ── Proposed actions (W15 AGT-02) ────────────────────────────────────────

const STATE_CHIP: Record<CockpitTone, CSSProperties> = {
  info: { background: 'var(--ui-info-bg)', border: '1px solid var(--ui-info-bd)', color: 'var(--ui-info-ink)' },
  success: { background: 'var(--ui-success-bg)', border: '1px solid var(--ui-success-bd)', color: 'var(--ui-success-ink)' },
  warning: { background: 'var(--ui-warning-bg)', border: '1px solid var(--ui-warning-bd)', color: 'var(--ui-warning-ink)' },
  muted: { background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)', color: 'var(--color-text-muted)' },
}

function ActionRowControls({ row, onDoItMyself }: { row: CockpitActionRow; onDoItMyself: () => void }) {
  const manual = row.doItMyself
  if (!row.canReview && !manual) return null
  return (
    <span className="ml-auto flex items-center gap-2 flex-shrink-0">
      {row.canReview && (
        <Link to={REVIEW_HREF} className="text-xs font-medium hover:underline whitespace-nowrap" style={{ color: 'var(--color-accent-ink)' }}>
          {REVIEW_LABEL}
        </Link>
      )}
      {manual?.kind === 'form' && (
        <button type="button" onClick={onDoItMyself} className="btn-secondary btn-sm whitespace-nowrap">
          {DO_IT_MYSELF_LABEL}
        </button>
      )}
      {manual?.kind === 'link' && (
        <Link to={manual.href} className="text-xs font-medium hover:underline whitespace-nowrap" style={{ color: 'var(--color-accent-ink)' }}>
          {manual.label}
        </Link>
      )}
    </span>
  )
}

/** The verdict's typed actions, each with the state of its ledger row. */
function ProposedActions({ detail, isQaLead }: { detail: InvestigationDetail; isQaLead: boolean }) {
  // One Propose-quarantine form open at a time, under its own row.
  const slot = useInlineSlot<string>()
  const closeForm = useSlotCloser(slot)
  const rows = cockpitActionRows(detail.verdict?.structured_actions, detail.proposals, {
    mode: detail.mode, runId: detail.run_id, isQaLead,
  })
  if (!rows) return null
  return (
    <div className="mt-2" data-testid="cockpit-proposed-actions">
      <div className="eyebrow">{PROPOSED_ACTIONS_HEADING}</div>
      <ul className="m-0 mt-1 p-0 list-none flex flex-col gap-1">
        {rows.map((row) => (
          <Fragment key={row.key}>
            <li
              data-testid="cockpit-action-row"
              data-action-type={row.action.action_type}
              className="rounded-md border px-2.5 py-1.5 min-w-0"
              style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }}
            >
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-xs font-medium truncate min-w-0" style={{ color: 'var(--color-text)' }} title={row.action.title}>
                  {row.action.title}
                </span>
                <span aria-hidden className="text-xs flex-shrink-0" style={{ color: 'var(--color-text-faint)' }}>{' — '}</span>
                <span
                  data-testid="cockpit-action-state"
                  className="inline-flex items-center px-1.5 py-px rounded-full text-2xs font-semibold whitespace-nowrap flex-shrink-0"
                  style={STATE_CHIP[row.state.tone]}
                  title={row.state.title}
                >
                  {row.state.label}
                </span>
                <ActionRowControls row={row} onDoItMyself={() => slot.open(row.key)} />
              </div>
              <div className="text-2xs truncate mt-0.5" style={{ color: 'var(--color-text-muted)' }}>{row.target}</div>
            </li>
            {slot.openKey === row.key && row.doItMyself?.kind === 'form' && (
              <li data-in-page-row="" className="list-none">
                <ProposeQuarantineModal
                  prefill={{ project_id: detail.project_id, ...row.doItMyself.prefill }}
                  source="investigator-cockpit"
                  slot={slot}
                  onClose={() => closeForm(row.key)}
                />
              </li>
            )}
          </Fragment>
        ))}
      </ul>
    </div>
  )
}

// ── Verdict panel ────────────────────────────────────────────────────────

function VerdictPanel({ detail, isQaLead }: { detail: InvestigationDetail; isQaLead: boolean }) {
  const verdict = detail.verdict
  if (!verdict) return null
  const causeTitle =
    verdict.primary_cause === 'unknown' ? 'Unknown' : HYPOTHESIS_META[verdict.primary_cause].title
  return (
    <div
      data-testid="investigation-verdict"
      className="rounded-md border"
      style={{ padding: '12px 14px', background: 'var(--color-bg)', borderColor: 'var(--color-border-light)' }}
    >
      <div className="flex items-center gap-2 flex-wrap">
        <span
          className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full eyebrow uppercase"
          style={{
            background: 'var(--color-bg-secondary)',
            border: '1px solid var(--color-border-light)',
            color: verdict.primary_cause === 'unknown' ? 'var(--color-text-muted)' : 'var(--status-passed-ink)',
          }}
        >
          Primary cause · {causeTitle}
        </span>
        <span className="text-xs font-semibold tabular-nums text-[var(--color-text-secondary)]">
          {verdict.confidence}% confidence
        </span>
        <span
          className="ml-auto inline-flex items-center gap-1 eyebrow px-2 py-0.5 rounded-full uppercase"
          style={{ background: 'var(--color-bg-hover)', color: 'var(--color-text-muted)' }}
          title="This narrative was generated by the Investigator AI agent. Verify against the linked evidence."
        >
          <Sparkles className="h-3 w-3" /> AI-generated
        </span>
      </div>
      <p className="text-sm m-0 mt-2 leading-[1.55]" style={{ color: 'var(--color-text-secondary)' }}>
        {verdict.narrative}
      </p>
      {verdict.recommended_actions.length > 0 && (
        <div className="mt-2">
          <div className="eyebrow uppercase text-[var(--color-text-muted)]">
            Recommended actions
          </div>
          <ul className="m-0 mt-1 pl-4 flex flex-col gap-0.5">
            {verdict.recommended_actions.map((a, i) => (
              <li key={i} className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>{a}</li>
            ))}
          </ul>
        </div>
      )}
      <ProposedActions detail={detail} isQaLead={isQaLead} />
      {detail.mode === 'shadow' && (
        <div className="text-2xs mt-2 italic" style={{ color: 'var(--color-text-muted)' }}>
          Shadow mode — no actions were taken. The agent only recorded what it would do.
        </div>
      )}
      {detail.mode === 'suggest' && (
        <div className="text-2xs mt-2 italic" style={{ color: 'var(--color-text-muted)' }} data-testid="mode-line">
          {SUGGEST_MODE_LINE}
        </div>
      )}
      {detail.mode === 'act' && (
        <div className="text-2xs mt-2 italic" style={{ color: 'var(--color-text-muted)' }} data-testid="mode-line">
          {ACT_MODE_LINE}
        </div>
      )}
    </div>
  )
}

// ── Past investigations (compact) ────────────────────────────────────────

function HistoryList({
  items, activeId, onSelect,
}: { items: InvestigationSummary[]; activeId: string | null; onSelect: (id: string) => void }) {
  if (items.length === 0) return null
  return (
    <div className="mt-3">
      <div className="eyebrow uppercase text-[var(--color-text-muted)] mb-1.5">
        Past investigations
      </div>
      <div className="flex flex-col gap-1">
        {items.map((it) => {
          const causeLabel = it.primary_cause
            ? it.primary_cause === 'unknown' ? 'unknown' : HYPOTHESIS_META[it.primary_cause].title
            : '—'
          return (
            <button
              key={it.id}
              type="button"
              onClick={() => onSelect(it.id)}
              className={clsx(
                'flex items-center gap-2.5 rounded-md border px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-[var(--color-bg-hover)]',
              )}
              style={{
                background: 'var(--color-bg)',
                borderColor: it.id === activeId ? 'var(--color-accent)' : 'var(--color-border)',
              }}
            >
              <span
                className={clsx('inline-block h-1.5 w-1.5 rounded-full flex-none', isInvestigationActive(it.status) && 'animate-pulse')}
                style={{
                  background:
                    it.status === 'completed' ? 'var(--status-passed)'
                    : it.status === 'failed' ? 'var(--gate-no-go)'
                    : it.status === 'cancelled' ? 'var(--color-text-faint)'
                    : 'var(--color-accent)',
                }}
                aria-hidden
              />
              <span className="font-medium text-[var(--color-text)] capitalize">{it.status}</span>
              <ModeChip mode={it.mode} />
              <span className="text-[var(--color-text-muted)] truncate">
                {causeLabel}
                {it.confidence != null && <> · {it.confidence}%</>}
              </span>
              <span className="ml-auto text-[var(--color-text-faint)] tabular-nums whitespace-nowrap">
                {it.run_build_number != null && <>build {it.run_build_number} · </>}
                {it.started_at ? formatRunWhen(it.started_at) : '—'}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

// ── Cockpit ──────────────────────────────────────────────────────────────

export default function InvestigatorCockpit({ runId, projectId }: { runId: string | null; projectId: string | null }) {
  const { isQaEngineer, isQaLead } = usePermissions()
  const { investigatorPolicy } = useAgentPolicies(projectId)
  const { data: listData, mutate: mutateList } = useInvestigations(projectId)
  // D-0009: a selection belongs to the run it was made for. Kept run-agnostic, a
  // clicked (or just-started) investigation of run A outranked run B's own
  // history after a run switch, and the panel showed A's verdict and actions
  // under B. A selection made for another run reads as no selection.
  const [selection, setSelection] = useState<{ runId: string | null; id: string } | null>(null)
  const [starting, setStarting] = useState(false)

  // Newest-first history, scoped to the focused run when one is in scope.
  const history = useMemo<InvestigationSummary[]>(() => {
    const items = listData?.items ?? []
    const sorted = [...items].sort((a, b) => (b.started_at ?? '').localeCompare(a.started_at ?? ''))
    return runId ? sorted.filter((i) => i.run_id === runId) : sorted
  }, [listData, runId])

  const activeForRun = history.find((i) => isInvestigationActive(i.status))
  const selectedForRun = selection !== null && selection.runId === runId ? selection.id : null
  // Defensive: an id the list knows to belong to another run is never shown for this one.
  const selectedId = runId && selectedForRun
    && (listData?.items ?? []).some((i) => i.id === selectedForRun && i.run_id !== runId)
    ? null
    : selectedForRun
  const effectiveId = selectedId ?? activeForRun?.id ?? history[0]?.id ?? null

  const { data: detail, mutate: mutateDetail } = useInvestigation(effectiveId)

  const policyDisabled = investigatorPolicy != null && !investigatorPolicy.enabled
  const disabledReason = !runId
    ? 'No run in scope — pick a run from the recent list first'
    : policyDisabled
      ? 'The Investigator agent is disabled for this project — enable it in Admin → AI → AI agents'
      : !isQaEngineer
        ? 'QA Engineer role required'
        : null

  const onInvestigate = async () => {
    if (!runId || disabledReason || starting) return
    // The run this start is for: a start that resolves after a run switch must not attach to the new run.
    const startedFor = runId
    setStarting(true)
    try {
      const { investigation_id } = await investigatorService.startInvestigation(startedFor)
      setSelection({ runId: startedFor, id: investigation_id })
      toast.success('Investigation queued')
      void mutateList()
    } catch (err) {
      if (isAxiosError(err) && err.response?.status === 409) {
        // Shared interceptor already toasted the server's "already running"
        // detail — attach the cockpit to the in-flight investigation.
        toast('Attaching to the investigation already running for this run', { icon: 'ℹ️' })
        setSelection(null)
        void mutateList()
      }
      // 403 (policy disabled) and other errors: the shared axios interceptor
      // surfaced the actionable message — nothing further to do here.
    } finally {
      setStarting(false)
    }
  }

  const onCancel = async () => {
    if (!effectiveId) return
    try {
      await investigatorService.cancelInvestigation(effectiveId)
      toast.success('Cancellation requested')
      void mutateDetail()
      void mutateList()
    } catch {
      // interceptor toasts
    }
  }

  const isActive = isInvestigationActive(detail?.status)
  const promptEntries = Object.entries(detail?.prompt_versions ?? {})

  return (
    // W40 F-3: the shared `.card` surface (12 px corners), with no padding of its own as in `Panel`; it stays a
    // `<section>` (Panel is a `<div>`): the aria-label region is how the ci-e2e spec finds the cockpit.
    <section
      aria-label="Agent investigation"
      data-testid="investigator-cockpit"
      className="card !p-0 overflow-hidden"
      style={{ marginBottom: 14 }}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2.5 px-4 py-3 flex-wrap" style={{ borderBottom: '1px solid var(--color-border)' }}>
        <h3 className="text-sm font-semibold m-0 text-[var(--color-text)] inline-flex items-center gap-2">
          <Sparkles className="h-3.5 w-3.5" style={{ color: 'var(--color-accent)' }} />
          Agent Investigation
          <span className="eyebrow uppercase text-[var(--color-text-muted)]">
            hypothesis loop
          </span>
          {detail && <ModeChip mode={detail.mode} />}
        </h3>
        <div className="flex items-center gap-2">
          {isActive && (
            <button
              type="button"
              onClick={onCancel}
              data-testid="cancel-investigation"
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium rounded-md border transition-colors hover:bg-[var(--color-bg-hover)]"
              style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}
            >
              <StopCircle className="h-3.5 w-3.5" />
              Cancel
            </button>
          )}
          <span title={disabledReason ?? 'Run the Investigator agent on this run'}>
            <button
              type="button"
              onClick={onInvestigate}
              disabled={!!disabledReason || starting}
              data-testid="investigate-run"
              className="btn-primary btn-sm inline-flex items-center gap-1.5"
            >
              {starting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              Investigate this run
            </button>
          </span>
        </div>
      </div>

      <div className="px-4 py-3.5">
        {policyDisabled && (
          <div
            className="rounded-md border px-3 py-2 mb-3 text-xs"
            style={{ borderColor: 'var(--gate-conditional-border, var(--color-border))', background: 'var(--gate-conditional-bg, var(--color-bg-secondary))', color: 'var(--color-text-secondary)' }}
            data-testid="policy-disabled-note"
          >
            The Investigator agent is disabled for this project. A QA Lead can enable it under{' '}
            <Link to="/settings/ai-agents" className="font-medium hover:underline" style={{ color: 'var(--color-accent-ink)' }}>
              Admin → AI → AI agents
            </Link>.
          </div>
        )}

        {!detail && (
          <p className="text-sm m-0 text-[var(--color-text-muted)]">
            No investigations yet for {runId ? 'this run' : 'this project'}. The Investigator agent tests five root-cause
            hypotheses in parallel — infrastructure, commit-caused, environment, known-flaky, regression — and links every
            claim to queryable evidence. It launches in shadow mode: it reports, it never acts.
          </p>
        )}

        {detail && (
          <>
            {/* Status strip while active / terminal notice */}
            {isActive && (
              <div className="flex items-center gap-2 mb-3 text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                <Loader2 className="h-3.5 w-3.5 animate-spin" style={{ color: 'var(--color-accent)' }} />
                <span className="capitalize font-medium">{detail.status}</span>
                <span className="text-[var(--color-text-muted)]">— hypotheses update live every 2.5 s</span>
              </div>
            )}
            {detail.status === 'cancelled' && (
              <div className="mb-3 text-xs" style={{ color: 'var(--color-text-muted)' }}>
                Investigation cancelled{detail.cancelled_by ? <> by {detail.cancelled_by}</> : null}.
              </div>
            )}
            {detail.status === 'failed' && (
              <div className="mb-3 text-xs" style={{ color: 'var(--ui-danger-ink)' }}>
                Investigation failed before producing a verdict. Partial hypothesis results are shown below.
              </div>
            )}

            {/* Hypothesis matrix */}
            <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }}>
              {HYPOTHESIS_ORDER.map((id) => (
                <HypothesisCard key={id} id={id} hypothesis={detail.hypotheses.find((h) => h.id === id) ?? null} />
              ))}
            </div>

            {/* Verdict */}
            {detail.status === 'completed' && detail.verdict && (
              <div className="mt-3">
                <VerdictPanel detail={detail} isQaLead={Boolean(isQaLead)} />
              </div>
            )}

            {/* Spend vs budget */}
            <div className="grid gap-3 mt-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))' }}>
              <BudgetBar label="LLM calls" used={detail.spend.llm_calls} max={detail.budget.max_llm_calls} />
              <BudgetBar label="Tokens" used={detail.spend.tokens} max={detail.budget.max_tokens} />
              <BudgetBar
                label="Seconds"
                used={detail.spend.seconds}
                max={detail.budget.max_seconds}
                format={(n) => `${Math.round(n)}s`}
              />
            </div>

            {/* Details footer */}
            <div
              className="flex items-center gap-1.5 flex-wrap mt-3 pt-2.5 text-2xs text-[var(--color-text-muted)]"
              style={{ borderTop: '1px dashed var(--color-border)' }}
            >
              <span>Triggered {TRIGGER_LABEL[detail.triggered_by] ?? detail.triggered_by}</span>
              <span aria-hidden>·</span>
              <span>spend ${detail.spend.cost_usd.toFixed(2)}</span>
              {detail.model && (
                <>
                  <span aria-hidden>·</span>
                  <span>
                    model <code className="font-mono">{detail.model.provider}/{detail.model.model}</code>
                  </span>
                </>
              )}
              {promptEntries.length > 0 && (
                <>
                  <span aria-hidden>·</span>
                  <span>
                    prompts{' '}
                    {promptEntries.map(([name, version], i) => (
                      <code key={name} className="font-mono">
                        {i > 0 && ', '}
                        {name}@{version}
                      </code>
                    ))}
                  </span>
                </>
              )}
              <span aria-hidden>·</span>
              <span>id <code className="font-mono">{detail.id.slice(0, 8)}</code></span>
            </div>
          </>
        )}

        <HistoryList items={history.slice(0, 5)} activeId={effectiveId} onSelect={(id) => setSelection({ runId, id })} />
      </div>
    </section>
  )
}
