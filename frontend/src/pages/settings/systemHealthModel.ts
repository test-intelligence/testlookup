/**
 * Settings › System › System health: the page's words and its pure view model.
 *
 * Every sentence the page can show is here, so a test reads the same string the page renders. Nothing in
 * this file invents a value: a count the server did not give is the words `Not read`, never `0`.
 */
import type { HealthDetails } from '@/hooks/useSystemHealth'
import type { ActiveAlerts, AlertSource, IngestionHealth, ToolId } from '@/types/systemSignals'
import { formatCompactDateTime, formatNumber } from '@/utils/formatters'

export const PAGE_TITLE = 'System health'
export const PAGE_SUBTITLE = 'Whether TestLookup and the services it depends on are working, and where to look when they are not.'
export const ADMIN_ONLY = 'Only administrators can open System health.'
export const NOT_READ = 'Not read'
export const REFRESH = 'Refresh'

export const STATUS_TITLE = 'Status'
export const DEPENDENCIES_TITLE = 'Dependencies'
export const ALERTS_TITLE = 'Active alerts'
export const TOOLS_TITLE = 'Monitoring tools'
export const INGESTION_TITLE = 'Ingestion'
export const LOGGING_TITLE = 'Logging'

export const HEALTH_UNREACHABLE = 'The health check did not answer, so nothing is known about the services below.'
export const SIGNALS_ERROR = 'Could not load alerts and tool links.'
export const INGESTION_ERROR = 'Could not load ingestion health.'
export const LOGGING_ERROR = 'Could not load log levels.'
export const NO_OVERRIDES = 'No temporary log level is set.'
export const REFERENCE_HINT =
  'A server error shows a Reference ID. Search for it in the log and trace tools to find that request.'

export type Tone = 'success' | 'warning' | 'danger' | 'neutral'

/** Word-first status chips: the word carries the meaning, the hue repeats it. */
export const TONE_CLASS: Record<Tone, string> = {
  success: 'bg-[var(--ui-success-bg)]/40 text-[var(--ui-success-ink)]',
  warning: 'bg-[var(--ui-warning-bg)]/40 text-[var(--ui-warning-ink)]',
  danger: 'bg-[var(--ui-danger-bg)]/40 text-[var(--ui-danger-ink)]',
  neutral: 'bg-[var(--color-bg-secondary)] text-[var(--color-text-secondary)]',
}

/** The stores `/health/ready` fails closed on (`CRITICAL_DEPS` in `useSystemHealth`, pinned against health.py). */
const CRITICAL = new Set(['postgres', 'mongo', 'redis'])

const DEPENDENCY_LABEL: Record<string, string> = {
  postgres: 'PostgreSQL',
  mongo: 'MongoDB',
  redis: 'Redis',
  // The shell's degraded banner (`DegradedBanner`) says MinIO: one name for one thing.
  minio: 'MinIO',
  ollama: 'Ollama',
  chromadb: 'ChromaDB',
}

const CHECK_STATUS: Record<string, { word: string; tone: Tone }> = {
  ok: { word: 'Working', tone: 'success' },
  skipped: { word: 'Not checked', tone: 'neutral' },
  degraded: { word: 'Not answering', tone: 'warning' },
  timeout: { word: 'Timed out', tone: 'warning' },
  error: { word: 'Failing', tone: 'danger' },
}

export interface DependencyRow {
  name: string
  label: string
  role: 'Required' | 'Optional'
  word: string
  tone: Tone
  detail: string
}

/** One row per check the server returned, required stores first, in the server's order within each. */
export function dependencyRows(health: HealthDetails): DependencyRow[] {
  const rows = Object.entries(health.checks ?? {}).map(([name, check]): DependencyRow => {
    const status = typeof check?.status === 'string' ? check.status : ''
    // An unknown status is shown in the server's word and as a problem: a false alarm is safer than silence.
    const known = CHECK_STATUS[status] ?? { word: status || 'Unknown', tone: 'danger' as Tone }
    return {
      name,
      label: DEPENDENCY_LABEL[name] ?? name,
      role: CRITICAL.has(name) ? 'Required' : 'Optional',
      word: known.word,
      tone: known.tone,
      detail: typeof check?.detail === 'string' ? check.detail : '',
    }
  })
  return [...rows.filter((r) => r.role === 'Required'), ...rows.filter((r) => r.role === 'Optional')]
}

export interface Verdict {
  word: string
  tone: Tone
  line: string
}

/** The page's one-line verdict. `unreachable` wins: a failed poll may be showing an old answer. */
export function verdict(health: HealthDetails | null, unreachable: boolean): Verdict {
  if (unreachable || !health) return { word: 'Unknown', tone: 'danger', line: HEALTH_UNREACHABLE }
  const rows = dependencyRows(health)
  const names = (list: DependencyRow[]) => list.map((r) => r.label).join(', ')
  const required = rows.filter((r) => r.role === 'Required' && r.tone !== 'success')
  const optional = rows.filter((r) => r.role === 'Optional' && (r.tone === 'warning' || r.tone === 'danger'))
  if (required.length > 0) {
    return { word: 'Failing', tone: 'danger', line: `A required service is not working: ${names(required)}.` }
  }
  if (optional.length > 0) {
    return { word: 'Degraded', tone: 'warning', line: `Required services are working. Not answering: ${names(optional)}.` }
  }
  return { word: 'Working', tone: 'success', line: 'Every service that was checked is working.' }
}

/** `3d 4h`, `4h 12m`, `12m`, `45s`: how long this API process has been up. */
export function uptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return NOT_READ
  const s = Math.floor(seconds)
  const d = Math.floor(s / 86_400)
  const h = Math.floor((s % 86_400) / 3_600)
  const m = Math.floor((s % 3_600) / 60)
  if (d > 0) return `${d}d ${h}h`
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m`
  return `${s}s`
}

/** `unknown` is the server's word for "no build information" (a local run). */
export const buildValue = (value: string | undefined): string => (value && value !== 'unknown' ? value : 'Not recorded')

/** The build time in the page's date format; a value that is not a date is shown as the server sent it. */
export function builtAt(value: string | undefined): string {
  const recorded = buildValue(value)
  return value && recorded === value && !Number.isNaN(Date.parse(value)) ? formatCompactDateTime(value) : recorded
}

export const TOOL_LABEL: Record<ToolId, { label: string; description: string }> = {
  dashboards: { label: 'Dashboards', description: 'Request rates, errors, latency and queue depth over time' },
  alerts: { label: 'Alerts', description: 'What is firing, who was notified and what is silenced' },
  logs: { label: 'Logs', description: 'Search application log lines by Reference ID, level or logger' },
  traces: { label: 'Traces', description: 'One request or background job, step by step' },
}

export const toolNotSet = (setting: string): string => `Not set. An operator sets ${setting} to show a link here.`

const NO_ALERT_LIST: Record<Exclude<AlertSource, 'prometheus'>, string> = {
  not_configured: 'Alerts are not read: no Prometheus address is set (PROMETHEUS_URL).',
  offline_mode: 'Alerts are not read while offline mode is on (AI_OFFLINE_MODE).',
  refused: 'Alerts are not read: the Prometheus address (PROMETHEUS_URL) is not one TestLookup will call.',
  unavailable: 'Prometheus did not answer, so it is not known whether an alert is firing.',
}

const plural = (n: number, one: string, many: string): string => `${formatNumber(n)} ${n === 1 ? one : many}`

/** The alert panel's sentence. Only a Prometheus answer may say "No alert is firing". */
export function alertsLine(alerts: ActiveAlerts): string {
  if (alerts.source !== 'prometheus') return NO_ALERT_LIST[alerts.source]
  const firing = alerts.firing ?? 0
  const pending = alerts.pending ?? 0
  if (firing === 0 && pending === 0) return 'No alert is firing or pending.'
  const parts = [plural(firing, 'alert is firing', 'alerts are firing')]
  if (pending > 0) parts.push(`${formatNumber(pending)} pending`)
  return `${parts.join(', ')}.`
}

/** "Showing the first 50 of 61." when the list was cut; otherwise nothing. */
export function alertsCutLine(alerts: ActiveAlerts): string | null {
  const total = alerts.total ?? 0
  return total > alerts.alerts.length
    ? `Showing the first ${formatNumber(alerts.alerts.length)} of ${formatNumber(total)}.`
    : null
}

export function alertTone(state: 'firing' | 'pending', severity: string | null): Tone {
  if (state === 'pending') return 'neutral'
  return severity && ['critical', 'page', 'error'].includes(severity.toLowerCase()) ? 'danger' : 'warning'
}

const INGESTION_STATUS: Record<string, { word: string; tone: Tone }> = {
  ok: { word: 'Accepting', tone: 'success' },
  degraded: { word: 'Rejecting some', tone: 'warning' },
  overload: { word: 'Overloaded', tone: 'danger' },
  unknown: { word: 'Unknown', tone: 'danger' },
}

export const ingestionStatus = (status: string): { word: string; tone: Tone } =>
  INGESTION_STATUS[status] ?? { word: status, tone: 'danger' }

const read = (value: number | null, format: (n: number) => string = formatNumber): string =>
  value === null ? NOT_READ : format(value)

export interface Fact {
  label: string
  value: string
}

export function ingestionFacts(ingestion: IngestionHealth): Fact[] {
  const queued = ingestion.queues.some((q) => q.depth === null) || ingestion.queues.length === 0
    ? null
    : ingestion.queues.reduce((sum, q) => sum + (q.depth ?? 0), 0)
  return [
    { label: 'Redis memory used', value: read(ingestion.redis_used_pct, (n) => `${n}%`) },
    { label: 'Rejected this minute', value: read(ingestion.rejects_this_minute) },
    { label: 'Live sessions', value: read(ingestion.live_sessions) },
    { label: 'Tasks waiting in queues', value: read(queued) },
    { label: 'AI pipeline runs waiting', value: read(ingestion.pending_dispatches) },
    { label: 'Permanently failed (dead letters)', value: read(ingestion.dead_letters) },
  ]
}

/** `12m left`, `45s left`: how long a temporary log level still lasts. */
export function expiresIn(seconds: number): string {
  return seconds >= 60 ? `${Math.floor(seconds / 60)}m left` : `${Math.max(0, Math.floor(seconds))}s left`
}
