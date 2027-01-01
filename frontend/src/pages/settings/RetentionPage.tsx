/**
 * Retention & Purge — ADMIN-only data-retention policy (PMF US-11.4 UI).
 *
 * Three sections:
 *   • Policy form — enabled toggle + four day-count windows (raw events,
 *     runs & analysis, artifacts, audit trail) with inline bounds validation
 *     mirroring the pinned contract (raw_events/artifacts 7–3650,
 *     runs 30–3650, audit 365–3650, audit ≥ runs). PUT sends only the
 *     changed fields. The backend re-validates everything.
 *     Plus the two AI-history caps (W03 AIH-06): stored AI versions kept per
 *     run (per kind) and per test result, 1–100, applied whenever a version is
 *     stored whatever `enabled` says; a cap the server does not report is shown
 *     as "not reported" and never sent.
 *     Plus the keep-last floor (W22a ACT-04): `keep_last_runs` 0–1000, sent
 *     only when changed (RetentionFloorField).
 *     Plus (W22b ACT-06) the purge window hour and the 7-day pause
 *     (RetentionScheduleField), and per inheritable field an InheritedMarker
 *     (`180 days (instance default) · Override` / `Project value · Reset to
 *     inherited`) — only when the policy GET carries `field_sources`; a reset
 *     field is sent in `inherit`, never as a value.
 *   • Retention holds (W22a ACT-05) — HoldsCard: list / place a project hold
 *     / release, inline; its one read is issued only in this admin branch.
 *   • Preview — dry-run POST that renders the cutoff timestamps and the
 *     purge-candidate counts (computed now; the scheduled job may differ), then
 *     what holds and the floor keep and the links a purge breaks
 *     (PreviewKeptLines).
 *   • Delete by criteria (S5; W22b ACT-03 adds the export step) and the
 *     Deletion jobs card (W22b: status, archive, reclaimed bytes, collect /
 *     acknowledge) — the jobs read is issued only in this admin branch.
 *   • Danger zone — "Purge now" behind a typed-project-name confirmation
 *     (GitHub repo-delete UX, mirrors ProjectDataPage), opened in the page
 *     right under the Manual purge row (W27b PAN-06: no modal). Disabled while
 *     the saved policy is disabled — the backend 409s in that state anyway.
 *   • Instance defaults (W22b ACT-06, G-C's InstanceDefaultsCard) — no request
 *     until it is opened.
 *
 * The in-component ADMIN gate is a forcing function against autopilot
 * clicks, not a security check: the backend enforces ADMIN on every write.
 */
import { useState } from 'react'
import {
  AlertTriangle,
  Archive,
  Loader2,
  RefreshCw,
  Save,
  ScanSearch,
  Trash2,
} from 'lucide-react'
import { isAxiosError } from 'axios'
import { serverReason } from '@/services/apiErrors'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import RetentionActivationNudge from '@/components/retention/RetentionActivationNudge'
import StoragePanel from '@/components/retention/StoragePanel'
import CriteriaDeletionPanel from '@/components/retention/CriteriaDeletionPanel'
import HoldsCard from '@/components/retention/HoldsCard'
import PreviewKeptLines from '@/components/retention/PreviewKeptLines'
import RetentionFloorField from '@/components/retention/RetentionFloorField'
import { KEEP_LAST_RUNS_DEFAULT, validateKeepLastRuns } from '@/components/retention/holdsModel'
import InheritedMarker from '@/components/retention/InheritedMarker'
import RetentionScheduleField from '@/components/retention/RetentionScheduleField'
import DeletionJobsCard from '@/components/retention/DeletionJobsCard'
import InstanceDefaultsCard from '@/components/retention/InstanceDefaultsCard'
import {
  inheritedValue,
  inheritPayload,
  modesFromPolicy,
  PURGE_WINDOW_DEFAULT_HOUR,
  type FieldMode,
  type FieldModes,
  type InheritableField,
} from '@/components/retention/scheduleModel'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import EmptyState from '@/components/ui/EmptyState'
import InlineFormSection from '@/components/ui/inPage/InlineFormSection'
import ProjectRequiredEmptyState from '@/components/ui/ProjectRequiredEmptyState'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { usePermissions } from '@/hooks/usePermissions'
import {
  previewRetentionPurge,
  purgeRetentionNow,
  updateRetentionPolicy,
  useRetentionPolicy,
} from '@/hooks/useRetentionPolicy'
import {
  CAP_BOUNDS,
  RETENTION_BOUNDS,
  type RetentionCapField,
  type RetentionDayField,
  type RetentionPolicy,
  type RetentionPolicyWrite,
  type RetentionPreview,
} from '@/types/retention'
import { formatCompactDateTime, formatNumber, formatRetentionCutoff } from '@/utils/formatters'
import { helpTopicParam } from '@/components/help/helpTopics'

const HELP_TOPIC = helpTopicParam('/settings/retention')

/** Copy for the four day-count fields — label + what the class covers. */
const DAY_FIELDS: Array<{ field: RetentionDayField; label: string; help: string }> = [
  {
    field: 'raw_events_days',
    label: 'Raw events',
    // W32 (D-5): the pipeline event log rides the AUDIT clock (retention_service._MONGO_PLANS), never raw events.
    help: 'Raw ingestion payloads and live-stream event documents in MongoDB, and event_archive rows. Cheapest class to keep short.',
  },
  {
    field: 'runs_days',
    label: 'Runs & analysis',
    help: 'Test runs and everything derived from them: test cases, analyses, failure clusters, and agent pipeline rows older than the cutoff.',
  },
  {
    field: 'artifacts_days',
    label: 'Artifacts',
    help: 'Files stored in MinIO — uploaded report files, attachments, and expired compliance packs.',
  },
  {
    field: 'audit_days',
    label: 'Audit trail',
    // W32 (F-W25d-4): the provenance table was dropped in W25d HYG-02; this is what the audit clock deletes.
    help: 'Audit and activity logs, decision reports, deletion jobs and the pipeline event log. At least 365 days, and never shorter than Runs & analysis.',
  },
]

/**
 * Copy for the two AI-history caps (W03 AIH-06). Counts of stored versions, not
 * days; the pruning rule is the same for both (oldest first, never v1, never a
 * version cited by a published decision report).
 */
const CAP_FIELDS: Array<{ field: RetentionCapField; label: string; help: string }> = [
  {
    field: 'ai_versions_per_run',
    label: 'Analysis versions kept per run (per kind)',
    help: 'Oldest are pruned first; version 1 and any version cited by a published decision report are never pruned.',
  },
  {
    field: 'ai_versions_per_test',
    label: 'Analysis versions kept per test result',
    help: 'Per test result of a run (pipeline, manual analysis, human correction). Oldest are pruned first; version 1 is never pruned.',
  },
]

/** Rows of the preview candidates table, in render order. */
const CANDIDATE_ROWS: Array<{
  key: keyof Omit<RetentionPreview['candidates'], 'mongo_docs'>
  label: string
}> = [
  { key: 'runs', label: 'Test runs' },
  { key: 'test_cases', label: 'Test cases' },
  { key: 'minio_objects', label: 'MinIO objects' },
  { key: 'event_archive_rows', label: 'Event-archive rows' },
  { key: 'audit_rows', label: 'Audit rows' },
  // W25d HYG-02: no "Provenance rows" row: the provenance table was dropped (it never had a writer). An older
  // server that still sends `provenance_rows` gets no row for it, and an older tab reading this server finds the
  // key absent and shows "not measured" (the `== null` render below), never a crash.
  { key: 'compliance_packs_expired', label: 'Expired compliance packs' },
  // The four the API returned and this table silently dropped. The response
  // model had already been widened once for exactly these; the regression
  // recurred here, at the render layer, where a missing row looks identical
  // to a zero.
  { key: 'evidence_artifact_rows', label: 'Evidence artifacts' },
  { key: 'memory_entries_expired', label: 'Agent-memory entries' },
  { key: 'analysis_cache_entries', label: 'Analysis-cache entries' },
  { key: 'search_index_documents', label: 'Search-index documents' },
  // W03 AIH-06: versions of purged runs, the per-test rows their delete
  // cascades, and every version over a cap. Absent on an older server, which
  // the `== null` render below shows as "not measured".
  { key: 'ai_history_versions', label: 'Analysis history versions' },
  // W12 SRCH-05: a FIXED 30-day window, not one of the clocks above.
  { key: 'search_usage_rows', label: 'Search usage rows (kept 30 days)' },
  // W16 AGT-13: pending shadow pairs, the same kind of fixed window; labelled pairs stay.
  { key: 'shadow_pairs_unlabelled', label: 'Unlabelled shadow pairs (kept 30 days)' },
  // W22b ACT-03: a retained archive leaves with its deletion job on the audit clock.
  { key: 'export_archives_expired', label: 'Retained deletion archives' },
]

/** Editable form shape — counts as strings so typing is never fought. */
interface FormState {
  enabled: boolean
  raw_events_days: string
  runs_days: string
  artifacts_days: string
  audit_days: string
  /** '' when the server does not report the cap (the input is then disabled). */
  ai_versions_per_run: string
  ai_versions_per_test: string
  /** W22a ACT-04: the keep-last floor, 0–1000 (the server default 10 when not reported). */
  keep_last_runs: string
  /** W22b ACT-06: the purge window hour, '0'–'23' (sent only when the server reports it and it changed). */
  purge_window_start_utc: string
  /** W22b ACT-06: per inheritable field, own value or inherited (`{}` when the server sends no sources). */
  modes: FieldModes
}

type FormField = RetentionDayField | RetentionCapField | 'keep_last_runs' | 'purge_window_start_utc'

/** The saved floor; a server that does not report it applies the default. */
function savedFloor(policy: RetentionPolicy): number {
  return policy.keep_last_runs ?? KEEP_LAST_RUNS_DEFAULT
}

/** The saved window; null on an older server (no schedule field, nothing sent). */
function savedWindow(policy: RetentionPolicy): number | null {
  return typeof policy.purge_window_start_utc === 'number' ? policy.purge_window_start_utc : null
}

/** The extra input classes of an inheritable field (none without sources: the DOM stays as it was). */
function inheritClasses(mode: FieldMode | undefined): string {
  return mode ? ' disabled:cursor-not-allowed disabled:opacity-60' : ''
}

function toFormState(policy: RetentionPolicy): FormState {
  return {
    purge_window_start_utc: String(savedWindow(policy) ?? PURGE_WINDOW_DEFAULT_HOUR),
    modes: modesFromPolicy(policy),
    enabled: policy.enabled,
    raw_events_days: String(policy.raw_events_days),
    runs_days: String(policy.runs_days),
    artifacts_days: String(policy.artifacts_days),
    audit_days: String(policy.audit_days),
    ai_versions_per_run: policy.ai_versions_per_run == null ? '' : String(policy.ai_versions_per_run),
    ai_versions_per_test: policy.ai_versions_per_test == null ? '' : String(policy.ai_versions_per_test),
    keep_last_runs: String(savedFloor(policy)),
  }
}

/** The caps the saved policy reports. An older server reports none: nothing to edit or send. */
function reportedCaps(saved: RetentionPolicy): RetentionCapField[] {
  return CAP_FIELDS.map(({ field }) => field).filter((field) => saved[field] != null)
}

/** "AI history: keep 20 versions per run, 10 per test." from the SAVED policy. */
function aiHistorySummary(saved: RetentionPolicy): string {
  const run = saved.ai_versions_per_run
  const test = saved.ai_versions_per_test
  if (run == null && test == null) return 'Analysis history caps: not reported by this server.'
  const perRun = run == null ? 'not reported' : `${run} ${run === 1 ? 'version' : 'versions'}`
  const perTest = test == null ? 'not reported' : String(test)
  return `Analysis history: keep ${perRun} per run, ${perTest} per test.`
}

/**
 * One value of the last purge's counts. The server nests them by store
 * (`postgres: {runs: 3, …}`, `ai_history: {…}`): a block reads "key: value, …"
 * instead of "[object Object]"; null means the store was not counted.
 */
function formatPurgeCount(value: unknown): string {
  if (value == null) return 'not measured'
  if (typeof value === 'number') return formatNumber(value)
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
    if (entries.length === 0) return 'none'
    return entries
      .map(([key, v]) => {
        const text = formatPurgeCount(v)
        return `${key}: ${v !== null && typeof v === 'object' ? `(${text})` : text}`
      })
      .join(', ')
  }
  return String(value)
}

/** Parse a day-count field; NaN for anything that is not a plain integer. */
function parseDays(raw: string): number {
  return /^\d+$/.test(raw.trim()) ? Number(raw.trim()) : NaN
}

/**
 * Client-side mirror of the contract bounds (inline feedback only — the
 * backend re-validates). Returns a field→message map; empty means valid.
 */
function validate(
  form: FormState,
  caps: readonly RetentionCapField[],
): Partial<Record<FormField, string>> {
  const errors: Partial<Record<FormField, string>> = {}
  for (const { field, label } of DAY_FIELDS) {
    const { min, max } = RETENTION_BOUNDS[field]
    const value = parseDays(form[field])
    if (Number.isNaN(value)) errors[field] = `${label} must be a whole number of days`
    else if (value < min || value > max)
      errors[field] = `${label} must be between ${min} and ${max} days`
  }
  // Cross-rule: the audit trail can never be purged sooner than runs.
  if (!errors.audit_days && !errors.runs_days) {
    const audit = parseDays(form.audit_days)
    const runs = parseDays(form.runs_days)
    if (audit < runs)
      errors.audit_days = 'Audit trail must be kept at least as long as Runs & analysis'
  }
  // The AI-history caps: whole numbers of versions, 1–100 (only those the server reports).
  for (const { field, label } of CAP_FIELDS) {
    if (!caps.includes(field)) continue
    const { min, max } = CAP_BOUNDS[field]
    const value = parseDays(form[field])
    if (Number.isNaN(value)) errors[field] = `${label} must be a whole number of versions`
    else if (value < min || value > max)
      errors[field] = `${label} must be between ${min} and ${max} versions`
  }
  // W22a ACT-04: the keep-last floor, a whole number of runs 0–1000.
  const floorError = validateKeepLastRuns(form.keep_last_runs)
  if (floorError) errors.keep_last_runs = floorError
  return errors
}

/**
 * Build the partial PUT body — only fields that differ from the saved policy.
 *
 * W22b ACT-06: a field still inherited is never sent; a field reset to
 * inherited goes in `inherit` (never also as a value); an inherited field the
 * admin overrode is sent with its value even when it is unchanged (it becomes
 * the project's own). A policy without sources keeps today's diff.
 */
function diffPayload(form: FormState, saved: RetentionPolicy): RetentionPolicyWrite {
  const payload: RetentionPolicyWrite = {}
  const plan = inheritPayload(form, saved)
  const skip = new Set<InheritableField>([...plan.inherited, ...plan.inherit])
  const force = new Set<InheritableField>(plan.override)
  const send = (field: InheritableField, changed: boolean) =>
    !skip.has(field) && (force.has(field) || changed)
  if (send('enabled', form.enabled !== saved.enabled)) payload.enabled = form.enabled
  for (const { field } of DAY_FIELDS) {
    const value = parseDays(form[field])
    if (send(field, value !== saved[field])) payload[field] = value
  }
  // A cap the server does not report is never sent.
  for (const field of reportedCaps(saved)) {
    const value = parseDays(form[field])
    if (value !== saved[field]) payload[field] = value
  }
  // The floor is sent only when it changed.
  const floor = parseDays(form.keep_last_runs)
  if (send('keep_last_runs', floor !== savedFloor(saved))) payload.keep_last_runs = floor
  // The window: only when the server reports it, and only when it changed.
  const savedHour = savedWindow(saved)
  if (savedHour !== null) {
    const hour = parseDays(form.purge_window_start_utc)
    if (send('purge_window_start_utc', hour !== savedHour)) payload.purge_window_start_utc = hour
  }
  if (plan.inherit.length > 0) payload.inherit = plan.inherit
  return payload
}

interface PurgeModalProps {
  projectId: string
  projectName: string
  onClose: () => void
  onQueued: () => void
}

/**
 * Typed-project-name confirmation before queueing a purge (mirrors ProjectDataPage). It renders in the
 * page, inside the Danger zone right under the Manual purge row (W27b): a form section with its typed
 * field (never a one-click strip), focus on the field when it opens, Escape / Cancel / X close it (not
 * while the purge is being queued), focus back on Purge now.
 */
function PurgeConfirmModal({ projectId, projectName, onClose, onQueued }: PurgeModalProps) {
  const [typed, setTyped] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const matches = typed === projectName

  async function handleConfirm() {
    if (!matches || submitting) return
    setSubmitting(true)
    try {
      await purgeRetentionNow(projectId, typed)
      onQueued()
    } catch (err: unknown) {
      // Axios failures (409 disabled, 422 name mismatch, …) already toast the
      // server's detail via the shared interceptor — only toast non-axios ones.
      if (!isAxiosError(err)) toast.error(`Purge failed: ${(err as Error).message}`)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <InlineFormSection
      title={
        <span className="inline-flex items-center gap-2">
          <AlertTriangle aria-hidden="true" className="h-5 w-5 text-[var(--status-failed-ink)]" />
          Purge old data now
        </span>
      }
      titleId="purge-data-title"
      onClose={onClose}
      canClose={!submitting}
      busy={submitting}
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-1.5 text-sm text-[var(--color-text)] hover:bg-[var(--color-bg-hover)] disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleConfirm}
            disabled={!matches || submitting}
            aria-disabled={!matches || submitting}
            className="btn-danger inline-flex items-center gap-1.5"
          >
            {submitting ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Queueing…
              </>
            ) : (
              <>
                <Trash2 className="h-3.5 w-3.5" /> Queue purge
              </>
            )}
          </button>
        </>
      }
    >
      <p className="text-sm text-[var(--color-text-secondary)]">
        Queues an immediate purge using the saved retention windows. Everything older than the
        cutoffs — runs, test cases, raw events, artifacts, and expired audit rows — is deleted
        permanently. Use “Preview purge” first to see what would go.
      </p>

      <div className="mt-4">
        <label htmlFor="purge-confirm-input" className="block text-xs text-[var(--color-text-muted)]">
          Type{' '}
          <code className="rounded bg-[var(--color-bg-secondary)] px-1 py-0.5 font-mono text-[var(--color-text)]">
            {projectName}
          </code>{' '}
          to confirm.
        </label>
        <input
          id="purge-confirm-input"
          autoFocus
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          disabled={submitting}
          placeholder={projectName}
          className="mt-1 w-full max-w-md rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)]"
        />
      </div>
    </InlineFormSection>
  )
}

export default function RetentionPage() {
  const { isAdmin } = usePermissions()
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const activeProject = useProjectStore((s) => s.activeProject)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID || !activeProjectId

  // Admins only fetch for a concrete project; every other state renders
  // without touching the API.
  const projectKey = isAdmin && !isAllProjects ? activeProjectId : null
  const { data: policy, error, isLoading, mutate } = useRetentionPolicy(projectKey)

  const [form, setForm] = useState<FormState | null>(null)
  const [saving, setSaving] = useState(false)
  // Any in-progress edit sets `dirty`; it gates the render-time re-seed below
  // so a background SWR revalidation can never wipe unsaved edits.
  const [dirty, setDirty] = useState(false)
  const [seededPolicy, setSeededPolicy] = useState<RetentionPolicy | undefined>(undefined)

  const [preview, setPreview] = useState<RetentionPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [previewError, setPreviewError] = useState<string | null>(null)
  // W22b: bumped after a criteria execute so the jobs card re-reads its list.
  const [jobsRefresh, setJobsRefresh] = useState(0)

  const [purgeOpen, setPurgeOpen] = useState(false)

  // Seed the form from the resolved policy using the React-endorsed "adjust
  // state during render" reset pattern: whenever SWR hands us a new policy
  // reference (initial load or post-save mutate), reset the form to it —
  // unless the user has unsaved edits (`dirty`). SWR returns a stable
  // reference for unchanged data, so this settles after one render.
  if (policy && policy !== seededPolicy && !dirty) {
    setSeededPolicy(policy)
    setForm(toFormState(policy))
  }

  if (!isAdmin) {
    return (
      <EmptyState
        title="Admin access required"
        description="Retention and purge configuration is restricted to platform administrators."
      />
    )
  }

  if (isAllProjects) {
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Retention & purge"
          subtitle="Per-project data-retention windows and purge controls"
          helpTopic={HELP_TOPIC}
        />
        <ProjectRequiredEmptyState
          description="Retention policies are configured per project."
        />
      </div>
    )
  }

  if (isLoading) return <LoadingSpinner size="lg" />

  // Failed GET with nothing cached: rendering a defaults-seeded form here
  // would let a single Save silently overwrite a working policy with
  // defaults — so surface the error and withhold the form entirely.
  if ((error && !policy) || !policy || !form || !seededPolicy) {
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Retention & purge"
          subtitle={`Data-retention windows for ${activeProject?.name || 'this project'}`}
          helpTopic={HELP_TOPIC}
        />
        <div className="rounded-md border border-[var(--status-failed-bd)]/40 bg-[var(--status-failed-bg)]/10 p-4 text-xs text-[var(--status-failed-ink)] space-y-2">
          <p className="flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <strong>Could not load the retention policy.</strong>
          </p>
          <p>
            The saved policy could not be fetched, so the form is hidden — saving now could
            overwrite a working configuration with defaults.
          </p>
          <button
            type="button"
            onClick={() => mutate()}
            className="btn-secondary text-xs flex items-center gap-1.5"
          >
            <RefreshCw className="h-3 w-3" /> Retry
          </button>
        </div>
      </div>
    )
  }

  const projectName = activeProject?.name ?? ''
  const caps = reportedCaps(seededPolicy)
  const errors = validate(form, caps)
  const hasErrors = Object.keys(errors).length > 0
  const payload = diffPayload(form, seededPolicy)
  const hasChanges = Object.keys(payload).length > 0

  function editEnabled(value: boolean) {
    setForm((f) => (f ? { ...f, enabled: value } : f))
    setDirty(true)
  }

  function editDay(field: FormField, value: string) {
    setForm((f) => (f ? { ...f, [field]: value } : f))
    setDirty(true)
  }

  /** W22b: `Override` — the inherited field becomes editable and is sent on Save. */
  function overrideField(field: InheritableField) {
    setForm((f) => (f ? { ...f, modes: { ...f.modes, [field]: 'own' } } : f))
    setDirty(true)
  }

  /** W22b: `Reset to inherited` — the inherited value, disabled, sent in `inherit` on Save. */
  function resetField(field: InheritableField) {
    const inherited = seededPolicy ? inheritedValue(field, seededPolicy) : null
    setForm((f) => {
      if (!f) return f
      const next: FormState = { ...f, modes: { ...f.modes, [field]: 'inherit' } }
      if (inherited === null) return next
      if (field === 'enabled') return { ...next, enabled: Boolean(inherited) }
      return { ...next, [field]: String(inherited) }
    })
    setDirty(true)
  }

  /** The marker of one inheritable field (renders nothing without sources). */
  function marker(field: InheritableField) {
    if (!seededPolicy) return null
    return (
      <InheritedMarker
        field={field}
        policy={seededPolicy}
        mode={form?.modes[field]}
        onOverride={() => overrideField(field)}
        onReset={() => resetField(field)}
        disabled={saving}
      />
    )
  }

  /** Pause / Resume saved their own PUT: re-seed from the answer. */
  async function scheduleSaved(saved: RetentionPolicy) {
    setSeededPolicy(saved)
    setForm(toFormState(saved))
    setDirty(false)
    await mutate(saved, { revalidate: false })
  }

  async function save() {
    if (!activeProjectId || hasErrors || !hasChanges || saving) return
    setSaving(true)
    try {
      const saved = await updateRetentionPolicy(activeProjectId, payload)
      setSeededPolicy(saved)
      setForm(toFormState(saved))
      setDirty(false)
      await mutate(saved, { revalidate: false })
      toast.success('Retention policy saved')
    } catch (err) {
      // Axios failures already toast the server's detail via the shared
      // interceptor — a second generic toast here would only bury it.
      if (!isAxiosError(err)) toast.error(`Failed to save: ${(err as Error).message}`)
    } finally {
      setSaving(false)
    }
  }

  async function runPreview() {
    if (!activeProjectId || previewing) return
    setPreviewing(true)
    setPreviewError(null)
    try {
      setPreview(await previewRetentionPurge(activeProjectId))
    } catch (err) {
      setPreview(null)
      setPreviewError(
        isAxiosError(err)
          ? (serverReason(err) ?? 'Preview request failed')
          : (err as Error).message,
      )
    } finally {
      setPreviewing(false)
    }
  }

  const purgeDisabled = !policy.enabled
  const mongoEntries = preview ? Object.entries(preview.candidates.mongo_docs) : []

  // The full content column (UX redesign P5): the policy form is already a
  // two-column field grid, so dropping the max-w-3xl cap is its two columns.
  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Retention & purge"
        subtitle={`Data-retention windows for ${projectName || 'this project'}. ADMIN only.`}
        helpTopic={HELP_TOPIC}
      />

      {/* ── Activation nudge (S1) ───────────────────────────────────────
          Renders only while the policy is disabled and undismissed. The
          feature shipped inert — present, discoverable, and never switched
          on — so this is the ask. Enabling goes through a preview first. */}
      <RetentionActivationNudge
        projectId={activeProjectId}
        projectName={projectName || 'this project'}
        policy={policy}
        onEnabled={(saved) => mutate(saved, { revalidate: false })}
      />

      {/* ── Storage footprint (S3) ──────────────────────────────────────
          Above the policy form on purpose: "how much am I holding" is the
          question that decides whether the windows below are worth setting. */}
      <StoragePanel projectId={activeProjectId} />

      {/* ── Policy form ─────────────────────────────────────────────── */}
      <section className="card space-y-4">
        <div className="flex items-center gap-2">
          <Archive className="h-4 w-4 text-[var(--color-accent)]" />
          <h2 className={PANEL_TITLE_CLASS}>
            Retention policy
          </h2>
          <span
            className={`ml-auto text-2xs px-2 py-0.5 rounded border ${
              policy.source === 'custom'
                ? 'border-[var(--color-accent)]/40 text-[var(--color-accent-ink)] bg-[var(--color-accent)]/10'
                : 'border-[var(--color-border)] text-[var(--color-text-muted)]'
            }`}
          >
            {policy.source === 'custom' ? 'Customized' : 'Defaults'}
          </span>
        </div>

        <label className="text-xs flex items-start gap-2">
          <input
            type="checkbox"
            checked={form.enabled}
            disabled={form.modes.enabled === 'inherit' || undefined}
            onChange={(e) => editEnabled(e.target.checked)}
            className={`mt-0.5${inheritClasses(form.modes.enabled)}`}
          />
          <span>
            <span className="block text-[var(--color-text)]">
              Enable scheduled purging for this project
            </span>
            <span className="mt-0.5 block text-[var(--color-text-faint)]">
              The scheduled purge only runs for projects where this is enabled. Leaving it off keeps
              everything forever; you can still preview what a purge would remove.
            </span>
            {marker('enabled')}
          </span>
        </label>

        <div data-retention-day-fields="" className="grid gap-3 sm:grid-cols-2">
          {DAY_FIELDS.map(({ field, label, help }) => {
            const { min, max } = RETENTION_BOUNDS[field]
            const fieldError = errors[field]
            return (
              <label key={field} htmlFor={`retention-${field}`} className="text-xs block">
                <span className="text-[var(--color-text-muted)]">
                  {label}{' '}
                  <span className="text-[var(--color-text-faint)]">
                    ({min}–{max} days)
                  </span>
                </span>
                <input
                  id={`retention-${field}`}
                  type="number"
                  inputMode="numeric"
                  min={min}
                  max={max}
                  value={form[field]}
                  disabled={form.modes[field] === 'inherit' || undefined}
                  onChange={(e) => editDay(field, e.target.value)}
                  aria-invalid={Boolean(fieldError)}
                  className={`mt-1 w-full px-2 py-1.5 text-sm bg-[var(--color-bg-secondary)] border rounded ${
                    fieldError ? 'border-[var(--status-failed-bd)]/60' : 'border-[var(--color-border)]'
                  }${inheritClasses(form.modes[field])}`}
                />
                {fieldError ? (
                  <span className="mt-1 block text-[var(--status-failed-ink)]">{fieldError}</span>
                ) : (
                  <span className="mt-1 block text-[var(--color-text-faint)]">{help}</span>
                )}
                {marker(field)}
              </label>
            )
          })}
        </div>

        {/* ── Keep-last floor (W22a ACT-04) — the scheduled purge only. */}
        <RetentionFloorField
          value={form.keep_last_runs}
          error={errors.keep_last_runs}
          onChange={(value) => editDay('keep_last_runs', value)}
          marker={
            form.modes.keep_last_runs
              ? { node: marker('keep_last_runs'), inherited: form.modes.keep_last_runs === 'inherit' }
              : undefined
          }
        />

        {/* ── Purge window + pause (W22b ACT-06) — only when the server reports the window. */}
        {savedWindow(seededPolicy) !== null && (
          <RetentionScheduleField
            projectId={activeProjectId}
            policy={seededPolicy}
            value={form.purge_window_start_utc}
            mode={form.modes.purge_window_start_utc}
            dirty={hasChanges}
            onChange={(value) => editDay('purge_window_start_utc', value)}
            onOverride={() => overrideField('purge_window_start_utc')}
            onReset={() => resetField('purge_window_start_utc')}
            onSaved={(saved) => void scheduleSaved(saved)}
          />
        )}

        {/* ── AI history caps (W03 AIH-06) ─────────────────────────────
            Versions kept, not days. Enforced whenever a version is stored,
            whether or not scheduled purging is on; the purge also removes
            anything over a cap. */}
        <div
          data-retention-ai-caps=""
          className="space-y-2 border-t border-[var(--color-border)] pt-3"
        >
          <p data-retention-ai-summary="" className="text-xs text-[var(--color-text)]">
            {aiHistorySummary(seededPolicy)}
          </p>
          <p className="text-2xs text-[var(--color-text-faint)]">
            Every analysis is kept as a version: the run summary and analysis digest of each
            run, and the analysis of each test result. The caps apply each time a version is
            stored, even while scheduled purging is off.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            {CAP_FIELDS.map(({ field, label, help }) => {
              const { min, max } = CAP_BOUNDS[field]
              const reported = caps.includes(field)
              const fieldError = errors[field]
              return (
                <label key={field} htmlFor={`retention-${field}`} className="text-xs block">
                  <span className="text-[var(--color-text-muted)]">
                    {label}{' '}
                    <span className="text-[var(--color-text-faint)]">
                      ({min}–{max} versions)
                    </span>
                  </span>
                  <input
                    id={`retention-${field}`}
                    type="number"
                    inputMode="numeric"
                    min={min}
                    max={max}
                    value={form[field]}
                    placeholder={reported ? undefined : 'not reported'}
                    disabled={!reported}
                    onChange={(e) => editDay(field, e.target.value)}
                    aria-invalid={Boolean(fieldError)}
                    className={`mt-1 w-full px-2 py-1.5 text-sm bg-[var(--color-bg-secondary)] border rounded disabled:cursor-not-allowed disabled:opacity-60 ${
                      fieldError ? 'border-[var(--status-failed-bd)]/60' : 'border-[var(--color-border)]'
                    }`}
                  />
                  {fieldError ? (
                    <span className="mt-1 block text-[var(--status-failed-ink)]">{fieldError}</span>
                  ) : (
                    <span className="mt-1 block text-[var(--color-text-faint)]">
                      {reported ? help : 'Not reported by this server, so it cannot be changed here.'}
                    </span>
                  )}
                </label>
              )
            })}
          </div>
        </div>

        <div className="flex items-center gap-2 pt-1">
          <button
            type="button"
            onClick={save}
            disabled={saving || hasErrors || !hasChanges}
            title={
              hasErrors
                ? 'Fix the highlighted fields first'
                : !hasChanges
                  ? 'No changes to save'
                  : undefined
            }
            className="btn-primary text-xs flex items-center gap-1.5 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Save className="h-3 w-3" /> {saving ? 'Saving…' : 'Save policy'}
          </button>
          <span className="text-2xs text-[var(--color-text-faint)]">
            Only changed fields are sent; the backend re-validates all bounds.
          </span>
        </div>
      </section>

      {/* ── Retention holds (W22a ACT-05) ──────────────────────────────
          Mounted only here, in the admin branch: its one read (the hook's
          key) is never issued for a QA lead's refusal page. */}
      <HoldsCard projectId={activeProjectId} projectName={projectName} />

      {/* ── Preview ─────────────────────────────────────────────────── */}
      <section className="card space-y-3">
        <div className="flex items-center gap-2">
          <ScanSearch className="h-4 w-4 text-[var(--color-accent)]" />
          <h2 className={PANEL_TITLE_CLASS}>
            Purge preview
          </h2>
        </div>
        <p className="text-xs text-[var(--color-text-muted)]">
          Dry run against the <strong>saved</strong> policy — shows the cutoff dates and how many
          rows/objects are currently past them. Works even while scheduled purging is disabled.
        </p>
        <button
          type="button"
          onClick={runPreview}
          disabled={previewing}
          className="btn-secondary text-xs flex items-center gap-1.5"
        >
          {previewing ? (
            <>
              <Loader2 className="h-3 w-3 animate-spin" /> Computing…
            </>
          ) : (
            <>
              <ScanSearch className="h-3 w-3" /> Preview purge
            </>
          )}
        </button>

        {previewError && (
          <div className="rounded-md border border-[var(--status-failed-bd)]/40 bg-[var(--status-failed-bg)]/10 p-2 text-xs text-[var(--status-failed-ink)]">
            <AlertTriangle className="h-3.5 w-3.5 inline mr-1" />
            {previewError}
          </div>
        )}

        {preview && (
          <div className="space-y-3">
            <div className="grid gap-2 sm:grid-cols-2">
              {(
                [
                  ['Raw events before', preview.cutoffs.raw_events],
                  ['Runs & analysis before', preview.cutoffs.runs],
                  ['Artifacts before', preview.cutoffs.artifacts],
                  ['Audit trail before', preview.cutoffs.audit],
                ] as const
              ).map(([label, cutoff]) => (
                <div
                  key={label}
                  className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-2 py-1.5 text-xs"
                >
                  <span className="text-[var(--color-text-muted)]">{label}: </span>
                  <span className="font-mono text-[var(--color-text)]">
                    {formatRetentionCutoff(cutoff)}
                  </span>
                </div>
              ))}
            </div>

            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-[var(--color-text-muted)]">
                  <th className="py-1 font-medium">Purge candidates</th>
                  <th className="py-1 text-right font-medium">Count</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border)]">
                {CANDIDATE_ROWS.map(({ key, label }) => (
                  <tr key={key}>
                    <td className="py-1 text-[var(--color-text)]">{label}</td>
                    <td className="py-1 text-right font-mono text-[var(--color-text)]">
                      {/* `== null` on purpose: catches null AND undefined.
                          null = the store could not be reached; undefined =
                          the server did not send this class at all (an older
                          backend, or a field dropped from the response model —
                          which has happened here before). Both mean "nobody
                          counted this", and printing 0 for either would tell
                          an operator there is nothing to delete in a store
                          nothing actually looked at. */}
                      {preview.candidates[key] == null ? (
                        <span
                          className="text-[var(--color-text-muted)] not-italic"
                          title="This store could not be reached, so its contents were not counted."
                        >
                          not measured
                        </span>
                      ) : (
                        formatNumber(preview.candidates[key])
                      )}
                    </td>
                  </tr>
                ))}
                {mongoEntries.map(([collection, count]) => (
                  <tr key={`mongo-${collection}`}>
                    <td className="py-1 text-[var(--color-text)]">
                      Mongo docs — <span className="font-mono">{collection}</span>
                    </td>
                    <td className="py-1 text-right font-mono text-[var(--color-text)]">
                      {formatNumber(count)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            {/* W22a: what holds and the keep-last floor keep, and the links
                the purge would break (warnings, never blocks). */}
            <PreviewKeptLines preview={preview} />

            <p className="text-2xs text-[var(--color-text-faint)]">
              Counts are computed right now; the scheduled job runs later against live data, so its
              numbers may differ slightly.
            </p>
          </div>
        )}
      </section>

      {/* ── Danger zone ─────────────────────────────────────────────── */}
      {activeProjectId && activeProjectId !== ALL_PROJECTS_ID && (
        <CriteriaDeletionPanel
          projectId={activeProjectId}
          projectName={projectName}
          onExecuted={() => setJobsRefresh((n) => n + 1)}
        />
      )}

      {/* ── Deletion jobs (W22b ACT-03) ────────────────────────────────
          Mounted only in this admin branch: its one read is never issued
          for a QA lead's refusal page. */}
      <DeletionJobsCard projectId={activeProjectId} refreshSignal={jobsRefresh} />

      <section className="card space-y-4 border-[var(--status-failed-bd)]/40" aria-labelledby="retention-danger-heading">
        {/* W40 F-1: the panel title role on the h2; it inherits the header's status colour (the icon's too). */}
        <header className="flex items-center gap-2 text-[var(--status-failed-ink)]">
          <AlertTriangle className="h-4 w-4" />
          <h2 id="retention-danger-heading" className={`${PANEL_TITLE_CLASS} !text-inherit`}>Danger zone</h2>
        </header>
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h3 className="text-sm font-medium text-[var(--color-text)]">Manual purge</h3>
            <p className="mt-0.5 text-xs text-[var(--color-text-muted)]">
              Queue an immediate purge with the saved retention windows instead of waiting for the
              scheduled run. Deletions are permanent; every purge writes an audit record.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setPurgeOpen(true)}
            disabled={purgeDisabled}
            title={
              purgeDisabled
                ? 'Enable and save the retention policy first — purging is blocked while the policy is disabled'
                : undefined
            }
            className="inline-flex flex-shrink-0 items-center gap-1.5 rounded border border-[var(--status-failed-bd)]/60 bg-[var(--status-failed-bg)]/30 px-3 py-1.5 text-xs font-medium text-[var(--status-failed-ink)] hover:bg-[var(--status-failed-bg)]/60 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Trash2 className="h-3.5 w-3.5" /> Purge now
          </button>
        </div>

        {purgeOpen && activeProjectId && (
          <PurgeConfirmModal
            projectId={activeProjectId}
            projectName={projectName}
            onClose={() => setPurgeOpen(false)}
            onQueued={() => {
              setPurgeOpen(false)
              toast.success('Purge queued — check back for the audit record')
            }}
          />
        )}

        {policy.last_purge && (
          <div className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3 text-xs">
            <p className="text-[var(--color-text-muted)]">
              Last purge:{' '}
              <span className="text-[var(--color-text)]">
                {formatCompactDateTime(policy.last_purge.at)}
              </span>{' '}
              <span className="text-[var(--color-text-faint)]">({policy.last_purge.mode})</span>
            </p>
            {Object.keys(policy.last_purge.counts).length > 0 && (
              <ul className="mt-1 ml-4 list-disc space-y-0.5 text-[var(--color-text-muted)]">
                {Object.entries(policy.last_purge.counts).map(([what, count]) => (
                  <li key={what}>
                    <span className="font-mono">{what}</span>: {formatPurgeCount(count)}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      {/* ── Instance defaults (W22b ACT-06, G-C's card) ────────────────
          Admin branch only; it issues NO request until it is opened. */}
      <InstanceDefaultsCard />
    </div>
  )
}
