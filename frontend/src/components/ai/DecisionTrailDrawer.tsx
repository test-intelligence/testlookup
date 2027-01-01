import { useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import {
  ActivitySquare,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  Clock,
  Cpu,
  GitBranch,
  Info,
  Search,
  SkipForward,
} from 'lucide-react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import EmptyState from '@/components/ui/EmptyState'
import InlineFormSection from '@/components/ui/inPage/InlineFormSection'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useDecisionTrail } from '@/hooks/useDecisionTrail'
import { formatNumber } from '@/utils/formatters'
import { describeLoadError } from '@/utils/loadError'
import { engineName, plainLabel, stageStatusLabel, trailChoiceLabel, workflowTypeLabel } from '@/content/labels'
import type {
  DecisionLogEntry,
  PerTestRouting,
  StageDecisionSummary,
  WorkflowDecisionEvent,
} from '@/types/decisionTrail'

interface Props {
  runId: string | null
  open: boolean
  onClose: () => void
  /** The host section's one-form slot (W27a; the trail is read-only, so it never asks). */
  slot?: InlineSlot
}

/**
 * AI decision trail — the user-facing "why did the AI do that" audit
 * surface introduced in Tier 0B. It renders IN THE PAGE (W27a PAN-03): the
 * run's Analysis tab places it right under the verdict banner as a read-only
 * `InlineFormSection` named "AI decision trail" (the old drawer's name), its
 * entries scrolling inside it; the search field takes focus once the trail is
 * there. Renders the full trail in a single scroll:
 *
 * 1. Top summary: pipeline status, cost, token count, mode distribution
 * 2. Timeline: stages in execution order, each with its decision_log expanded
 * 3. Per-test routing table at the bottom for QA leads who want the detail
 *
 * The drawer is lazy — the ``useDecisionTrail`` hook only fires when ``open``
 * flips to true, so closed runs don't incur the round trip.
 */
export default function DecisionTrailDrawer({ runId, open, onClose, slot }: Props) {
  const { data, error, isLoading, mutate } = useDecisionTrail(runId, open)
  const [query, setQuery] = useState('')
  const [stageFilter, setStageFilter] = useState<string>('all')
  const searchRef = useRef<HTMLInputElement>(null)

  // Reset filters when the trail is closed so reopening a different run
  // doesn't inherit stale query state. Synced during render via previous-value
  // tracking rather than a setState-in-effect.
  const [prevOpen, setPrevOpen] = useState(open)
  if (prevOpen !== open) {
    setPrevOpen(open)
    if (!open) {
      setQuery('')
      setStageFilter('all')
    }
  }

  const normQuery = query.trim().toLowerCase()
  const filtered = useMemo(() => {
    if (!data) return null
    return filterTrail(data, normQuery, stageFilter)
  }, [data, normQuery, stageFilter])

  // The search field is the trail's first control, but it renders only once
  // the trail has loaded: take focus to it then, unless the reader has moved
  // focus out of the section meanwhile.
  const ready = open && !isLoading && !error && !!data
  useEffect(() => {
    if (!ready) return
    const active = document.activeElement
    const ours = !active || active === document.body || active.closest('[data-decision-trail]') !== null
    if (ours) searchRef.current?.focus()
  }, [ready])

  if (!open) return null

  return (
    <InlineFormSection
      title="Decision Trail"
      ariaLabel="Decision trail"
      headingLevel={3}
      closeLabel="Close decision trail"
      onClose={onClose}
      slot={slot}
      dataAttributes={{ 'data-decision-trail': '' }}
    >
      <div className="max-h-[60vh] overflow-y-auto">
        {isLoading && (
          <div className="flex items-center justify-center py-16">
            <LoadingSpinner size="lg" />
          </div>
        )}
        {error && !isLoading && (
          <EmptyState
            title="Could not load decision trail"
            description={describeLoadError(error).message}
            action={
              <button type="button" onClick={() => void mutate()} className="btn-secondary btn-sm">
                Retry
              </button>
            }
          />
        )}
        {!isLoading && !error && data && filtered && (
          <div className="space-y-5">
            <TrailHeader data={data} />
            <FilterBar
              searchRef={searchRef}
              query={query}
              onQueryChange={setQuery}
              stageFilter={stageFilter}
              onStageFilterChange={setStageFilter}
              stageOptions={data.stages.map((s) => s.stage_name)}
              matchCounts={{
                stages: filtered.stages.length,
                workflowEvents: filtered.workflow_events.length,
                perTest: filtered.per_test.length,
              }}
              queryActive={normQuery !== '' || stageFilter !== 'all'}
            />
            <WorkflowEventsSection events={filtered.workflow_events} />
            <StageTimelineSection stages={filtered.stages} pipelineRan={data.stages.length > 0} />
            <PerTestSection
              perTest={filtered.per_test}
              fallbackCount={data.fallback_count}
            />
          </div>
        )}
      </div>
    </InlineFormSection>
  )
}

// ── Filter bar ───────────────────────────────────────────────────────────

function FilterBar({
  searchRef,
  query,
  onQueryChange,
  stageFilter,
  onStageFilterChange,
  stageOptions,
  matchCounts,
  queryActive,
}: {
  searchRef: RefObject<HTMLInputElement | null>
  query: string
  onQueryChange: (value: string) => void
  stageFilter: string
  onStageFilterChange: (value: string) => void
  stageOptions: string[]
  matchCounts: { stages: number; workflowEvents: number; perTest: number }
  queryActive: boolean
}) {
  return (
    <section className="space-y-1">
      <div className="flex items-center gap-2">
        <div className="relative flex-1">
          <Search className="h-3 w-3 text-[var(--color-text-muted)] absolute left-2 top-1/2 -translate-y-1/2" />
          <input
            ref={searchRef}
            type="search"
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            placeholder="Filter rationale, decision point, test name…"
            aria-label="Search decision trail"
            className="w-full pl-7 pr-2 py-1.5 text-xs bg-[var(--color-bg-secondary)] border border-[var(--color-border)] rounded"
          />
        </div>
        <select
          value={stageFilter}
          onChange={(e) => onStageFilterChange(e.target.value)}
          aria-label="Stage filter"
          className="text-xs px-2 py-1.5 bg-[var(--color-bg-secondary)] border border-[var(--color-border)] rounded max-w-[160px]"
        >
          <option value="all">All stages</option>
          {stageOptions.map((stage) => (
            <option key={stage} value={stage}>
              {plainLabel(stage)}
            </option>
          ))}
        </select>
      </div>
      {queryActive && (
        <p className="text-2xs text-[var(--color-text-faint)]">
          {matchCounts.stages} stage{matchCounts.stages === 1 ? '' : 's'} ·{' '}
          {matchCounts.workflowEvents} workflow event
          {matchCounts.workflowEvents === 1 ? '' : 's'} ·{' '}
          {matchCounts.perTest} per-test row
          {matchCounts.perTest === 1 ? '' : 's'} match the filter.
        </p>
      )}
    </section>
  )
}

/**
 * Apply the stage filter and free-text query to a decision trail
 * response. The matcher is case-insensitive substring — adequate for
 * the "grep a single run" ask in the backlog. Matches against:
 *
 *  - stage_name, route_rationale, fallback_reason, decision log entries
 *    (decision_point, chosen, rationale, alternatives)
 *  - workflow event decision_point / chosen / rationale
 *  - per-test test_name, analysis_mode, fallback_from, fallback_reason
 *
 * When the query matches a stage's decision log entries, the returned
 * stage keeps only the matching entries so the drawer renders the hit
 * in context. When the stage itself matches (by name or rationale) but
 * none of its log entries match, the full log is preserved.
 */
function filterTrail(
  data: {
    stages: StageDecisionSummary[]
    workflow_events: WorkflowDecisionEvent[]
    per_test: PerTestRouting[]
  },
  query: string,
  stageFilter: string,
): {
  stages: StageDecisionSummary[]
  workflow_events: WorkflowDecisionEvent[]
  per_test: PerTestRouting[]
} {
  const hit = (text: string | null | undefined) =>
    query === '' ? true : !!text && text.toLowerCase().includes(query)

  const stageIncluded = (name: string) =>
    stageFilter === 'all' || stageFilter === name

  const matchedStages: StageDecisionSummary[] = []
  for (const stage of data.stages) {
    if (!stageIncluded(stage.stage_name)) continue
    if (query === '') {
      matchedStages.push(stage)
      continue
    }
    const stageHit =
      hit(stage.stage_name) ||
      hit(stage.route_rationale) ||
      hit(stage.fallback_reason) ||
      hit(stage.analysis_mode) ||
      hit(stage.error_category) ||
      hit(stage.skipped_reason)
    const matchingLogs = stage.decision_log.filter(
      (entry) =>
        hit(entry.decision_point) ||
        hit(entry.chosen) ||
        hit(entry.rationale) ||
        (entry.alternatives || []).some((alt) => hit(alt)),
    )
    if (stageHit || matchingLogs.length > 0) {
      matchedStages.push({
        ...stage,
        // Keep the full log when the stage itself matched; narrow to
        // just the matching log rows when the hit came from inside.
        decision_log: stageHit ? stage.decision_log : matchingLogs,
      })
    }
  }

  // Workflow events: only filtered by the free-text query. The stage
  // dropdown doesn't apply — these are router-level, not stage-scoped.
  const matchedEvents =
    query === ''
      ? data.workflow_events
      : data.workflow_events.filter(
          (ev) =>
            hit(ev.decision_point) ||
            hit(ev.chosen) ||
            hit(ev.rationale) ||
            (ev.alternatives || []).some((alt) => hit(alt)),
        )

  // Per-test: drop rows that don't match either filter. When the stage
  // filter narrows to one stage we don't filter per_test by stage name
  // (the per-test row doesn't carry it), so we just honour the query.
  const matchedPerTest =
    query === ''
      ? data.per_test
      : data.per_test.filter(
          (row) =>
            hit(row.test_name) ||
            hit(row.analysis_mode) ||
            hit(row.fallback_from) ||
            hit(row.fallback_reason),
        )

  return {
    stages: matchedStages,
    workflow_events: matchedEvents,
    per_test: matchedPerTest,
  }
}

// ── Header / summary ────────────────────────────────────────────────────────

function TrailHeader({
  data,
}: {
  data: {
    pipeline_status: string | null
    workflow_type: string | null
    total_cost_usd: number
    total_tokens: number
    mode_distribution: Record<string, number>
    fallback_count: number
  }
}) {
  const modes = Object.entries(data.mode_distribution)
  return (
    <section className="space-y-3">
      <div className="flex items-center gap-2">
        <StatusPill status={data.pipeline_status} />
        {data.workflow_type && (
          <span className="text-xs text-[var(--color-text-muted)] uppercase tracking-wide" title={data.workflow_type}>
            {workflowTypeLabel(data.workflow_type)}
          </span>
        )}
      </div>
      <div className="grid grid-cols-3 gap-2">
        <MiniStat label="Cost" value={`$${data.total_cost_usd.toFixed(4)}`} />
        <MiniStat label="Tokens" value={formatNumber(data.total_tokens)} />
        <MiniStat
          label="Fallbacks"
          value={data.fallback_count.toString()}
          tone={data.fallback_count > 0 ? 'warn' : 'neutral'}
        />
      </div>
      {modes.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {modes.map(([mode, count]) => (
            <span
              key={mode}
              className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)]"
              title={`${count} ${count === 1 ? 'test' : 'tests'} answered by ${engineName(mode)} (${mode})`}
            >
              <Cpu className="h-3 w-3 text-[var(--color-text-muted)]" />
              {engineName(mode)}
              <span className="text-[var(--color-text-faint)]">×{count}</span>
            </span>
          ))}
        </div>
      )}
    </section>
  )
}

function MiniStat({
  label,
  value,
  tone = 'neutral',
}: {
  label: string
  value: string
  tone?: 'neutral' | 'warn'
}) {
  return (
    <div
      className={`rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 ${tone === 'warn' ? 'border-[var(--status-broken-bd)]/40' : ''}`}
    >
      <div className="eyebrow uppercase text-[var(--color-text-muted)]">
        {label}
      </div>
      <div className="text-sm font-semibold text-[var(--color-text)]">{value}</div>
    </div>
  )
}

function StatusPill({ status }: { status: string | null }) {
  if (!status) return null
  const tone =
    status === 'completed'
      ? 'text-[var(--status-passed-ink)] border-[var(--status-passed-bd)]/40'
      : status === 'failed'
      ? 'text-[var(--status-failed-ink)] border-[var(--status-failed-bd)]/40'
      : status === 'passed'
      ? 'text-[var(--status-passed-ink)] border-[var(--status-passed-bd)]/40'
      : 'text-[var(--color-text-muted)] border-[var(--color-border)]'
  return (
    <span
      title={status}
      className={`text-xs px-2 py-0.5 rounded border bg-[var(--color-bg-secondary)] ${tone}`}
    >
      {stageStatusLabel(status)}
    </span>
  )
}

// ── Workflow events (fast-path skips etc.) ──────────────────────────────────

function WorkflowEventsSection({ events }: { events: WorkflowDecisionEvent[] }) {
  if (!events.length) return null
  return (
    <section className="space-y-2">
      <SectionHeader icon={<GitBranch className="h-3.5 w-3.5" />} label="Workflow routing" />
      <ul className="space-y-2">
        {events.map((ev, i) => (
          <li
            key={`${ev.decision_point}-${i}`}
            className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-xs space-y-0.5"
          >
            <div className="flex items-center gap-1.5 text-[var(--color-text)]">
              <span className="font-semibold" title={ev.decision_point}>{plainLabel(ev.decision_point)}</span>
              <ArrowRight className="h-3 w-3 text-[var(--color-text-muted)]" />
              <span className="font-semibold text-[var(--color-accent-ink)]" title={ev.chosen}>{trailChoiceLabel(ev.chosen)}</span>
            </div>
            <p className="text-[var(--color-text-muted)]">{ev.rationale}</p>
            {ev.alternatives && ev.alternatives.length > 0 && (
              <p className="text-[var(--color-text-faint)]">
                Rejected: {ev.alternatives.map((alt) => trailChoiceLabel(alt)).join(', ')}
              </p>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

// ── Stage timeline ──────────────────────────────────────────────────────────

function StageTimelineSection({ stages, pipelineRan }: { stages: StageDecisionSummary[]; pipelineRan: boolean }) {
  if (!stages.length) {
    return (
      <section className="space-y-2">
        <SectionHeader icon={<ActivitySquare className="h-3.5 w-3.5" />} label="Pipeline stages" />
        <p className="text-xs text-[var(--color-text-muted)]">
          {pipelineRan ? 'No stage matches the filter.' : 'No pipeline has been executed for this run yet.'}
        </p>
      </section>
    )
  }
  return (
    <section className="space-y-2">
      <SectionHeader icon={<ActivitySquare className="h-3.5 w-3.5" />} label="Pipeline stages" />
      <ol className="space-y-3">
        {stages.map((stage) => (
          <StageCard key={stage.stage_name} stage={stage} />
        ))}
      </ol>
    </section>
  )
}

function StageCard({ stage }: { stage: StageDecisionSummary }) {
  const toneClass = useMemo(() => {
    switch (stage.status) {
      case 'completed':
        return 'border-[var(--status-passed-bd)]/30'
      case 'failed':
        return 'border-[var(--status-failed-bd)]/40'
      case 'skipped':
        return 'border-[var(--color-border)] opacity-80'
      default:
        return 'border-[var(--color-border)]'
    }
  }, [stage.status])

  return (
    <li
      className={`rounded-md border ${toneClass} bg-[var(--color-bg-secondary)] px-3 py-2.5 space-y-1.5`}
    >
      <div className="flex items-center gap-2">
        <StageIcon status={stage.status} />
        <span className="text-sm font-semibold text-[var(--color-text)]" title={stage.stage_name}>
          {plainLabel(stage.stage_name)}
        </span>
        {stage.duration_seconds != null && (
          <span className="text-xs text-[var(--color-text-faint)] ml-auto flex items-center gap-1">
            <Clock className="h-3 w-3" />
            {stage.duration_seconds.toFixed(2)}s
          </span>
        )}
      </div>

      {/* Subheader — mode, fallback, cost */}
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-[var(--color-text-muted)]">
        {/* Issue 998: the engine by its one name; the stored mode stays in the pill's title. */}
        {stage.analysis_mode && <BadgePill label={`Engine: ${engineName(stage.analysis_mode)}`} title={stage.analysis_mode} />}
        {stage.fallback_used && (
          <BadgePill
            label={`Fallback: ${stage.fallback_reason ? trailChoiceLabel(stage.fallback_reason) : 'reason not recorded'}`}
            title={stage.fallback_reason || undefined}
            tone="warn"
          />
        )}
        {stage.error_category && (
          <BadgePill label={`Error: ${plainLabel(stage.error_category)}`} title={stage.error_category} tone="error" />
        )}
        {stage.execution_path && <BadgePill label={`Path: ${engineName(stage.execution_path)}`} title={stage.execution_path} />}
        {stage.cost_usd != null && stage.cost_usd > 0 && (
          <BadgePill label={`$${stage.cost_usd.toFixed(4)}`} />
        )}
        {stage.confidence_score != null && (
          <BadgePill label={`Confidence: ${stage.confidence_score}%`} />
        )}
      </div>

      {stage.skipped_reason && (
        <p className="text-xs text-[var(--color-text-muted)] italic">
          Skipped: {trailChoiceLabel(stage.skipped_reason)}
        </p>
      )}
      {stage.route_rationale && (
        <p className="text-xs text-[var(--color-text-muted)]">{stage.route_rationale}</p>
      )}

      {/* Decision log */}
      {stage.decision_log.length > 0 && (
        <details className="mt-1" open={stage.decision_log.length <= 3}>
          <summary className="text-xs text-[var(--color-accent-ink)] cursor-pointer hover:underline">
            {stage.decision_log.length} decision
            {stage.decision_log.length === 1 ? '' : 's'}
          </summary>
          <ul className="mt-2 space-y-1.5">
            {stage.decision_log.map((entry, i) => (
              <DecisionLogRow key={i} entry={entry} />
            ))}
          </ul>
        </details>
      )}
    </li>
  )
}

function StageIcon({ status }: { status: string }) {
  if (status === 'completed') return <CheckCircle2 className="h-3.5 w-3.5 text-[var(--status-passed-ink)]" />
  if (status === 'failed') return <AlertTriangle className="h-3.5 w-3.5 text-[var(--status-failed-ink)]" />
  if (status === 'skipped') return <SkipForward className="h-3.5 w-3.5 text-[var(--color-text-muted)]" />
  return <Info className="h-3.5 w-3.5 text-[var(--color-text-muted)]" />
}

function BadgePill({
  label,
  tone = 'neutral',
  title,
}: {
  label: string
  tone?: 'neutral' | 'warn' | 'error'
  /** The stored value behind the label, for whoever needs it. */
  title?: string
}) {
  const toneClass =
    tone === 'warn'
      ? 'border-[var(--status-broken-bd)]/40 text-[var(--status-broken-ink)]'
      : tone === 'error'
      ? 'border-[var(--status-failed-bd)]/40 text-[var(--status-failed-ink)]'
      : 'border-[var(--color-border)] text-[var(--color-text-muted)]'
  return (
    <span
      title={title}
      className={`inline-flex items-center text-2xs px-1.5 py-0.5 rounded border bg-[var(--color-bg-card)] ${toneClass}`}
    >
      {label}
    </span>
  )
}

function DecisionLogRow({ entry }: { entry: DecisionLogEntry }) {
  return (
    <li className="text-2xs leading-relaxed border-l-2 border-[var(--color-accent)]/50 pl-2">
      <div className="flex items-center gap-1 text-[var(--color-text)]">
        <span className="font-semibold" title={entry.decision_point}>{plainLabel(entry.decision_point)}</span>
        <ChevronRight className="h-3 w-3 text-[var(--color-text-muted)]" />
        <span className="font-semibold text-[var(--color-accent-ink)]" title={entry.chosen}>{trailChoiceLabel(entry.chosen)}</span>
        {entry.test_case_id && (
          <span className="ml-auto text-2xs font-mono text-[var(--color-text-faint)]">
            {entry.test_case_id.slice(0, 8)}
          </span>
        )}
      </div>
      <p className="text-[var(--color-text-muted)]">{entry.rationale}</p>
      {entry.alternatives && entry.alternatives.length > 0 && (
        <p className="text-[var(--color-text-faint)]">
          Rejected: {entry.alternatives.map((alt) => trailChoiceLabel(alt)).join(', ')}
        </p>
      )}
    </li>
  )
}

// ── Per-test routing rollup ────────────────────────────────────────────────

function PerTestSection({
  perTest,
  fallbackCount,
}: {
  perTest: PerTestRouting[]
  fallbackCount: number
}) {
  if (!perTest.length) return null

  // Sort: fallbacks first, then by duration descending.
  const sorted = [...perTest].sort((a, b) => {
    if (a.fallback_from && !b.fallback_from) return -1
    if (!a.fallback_from && b.fallback_from) return 1
    return (b.duration_seconds ?? 0) - (a.duration_seconds ?? 0)
  })

  return (
    <section className="space-y-2">
      <SectionHeader
        icon={<Cpu className="h-3.5 w-3.5" />}
        label={`Per-test routing (${perTest.length})`}
      />
      {fallbackCount > 0 && (
        <p className="text-2xs text-[var(--status-broken-ink)]/90">
          {fallbackCount} test{fallbackCount === 1 ? '' : 's'} fell back from the requested engine —
          shown first below.
        </p>
      )}
      <div className="overflow-hidden rounded-md border border-[var(--color-border)]">
        <table className="w-full text-2xs">
          <thead className="bg-[var(--color-bg-secondary)] text-[var(--color-text-muted)]">
            <tr>
              <th className="text-left px-2 py-1.5">Test</th>
              <th className="text-left px-2 py-1.5">Engine</th>
              <th className="text-left px-2 py-1.5">Fallback</th>
              <th className="text-right px-2 py-1.5">Duration</th>
            </tr>
          </thead>
          <tbody>
            {sorted.slice(0, 100).map((row) => (
              <tr
                key={row.test_case_id}
                className="border-t border-[var(--color-border)]"
              >
                <td className="px-2 py-1.5 text-[var(--color-text)] truncate max-w-[180px]">
                  {row.test_name || row.test_case_id.slice(0, 8)}
                </td>
                <td className="px-2 py-1.5 text-[var(--color-text-muted)]" title={row.analysis_mode || undefined}>
                  {row.analysis_mode ? engineName(row.analysis_mode) : '—'}
                </td>
                <td className="px-2 py-1.5 text-[var(--color-text-muted)]">
                  {row.fallback_from ? (
                    <span className="text-[var(--status-broken-ink)]">
                      {engineName(row.fallback_from)} → {engineName(row.analysis_mode)}
                    </span>
                  ) : (
                    '—'
                  )}
                </td>
                <td className="px-2 py-1.5 text-right text-[var(--color-text-faint)]">
                  {row.duration_seconds != null ? `${row.duration_seconds.toFixed(2)}s` : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {sorted.length > 100 && (
        <p className="text-2xs text-[var(--color-text-faint)] text-right">
          Showing 100 of {sorted.length} tests.
        </p>
      )}
    </section>
  )
}

// ── Primitives ──────────────────────────────────────────────────────────────

function SectionHeader({ icon, label }: { icon: React.ReactNode; label: string }) {
  return (
    <div className="flex items-center gap-1.5 eyebrow uppercase text-[var(--color-text-muted)]">
      {icon}
      {label}
    </div>
  )
}
