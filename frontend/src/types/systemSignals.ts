/**
 * Settings › System › System health: the wire shapes of its three admin reads and their defensive parsers.
 *
 *  - `GET /api/v1/admin/system-health/signals` (ADMIN): the operator's tool addresses and the alerts their
 *    Prometheus holds now;
 *  - `GET /api/v1/admin/log-levels` (ADMIN): the start-up log level and every temporary override;
 *  - `GET /health/ingestion` (any signed-in user): the live-stream admission gate, queues and dead letters.
 *
 * Absence is not health: an alert list that was not read has `source !== 'prometheus'` and NULL counts, and a
 * queue or counter the server could not read is `null`. Neither is ever shown as 0. An address is kept only
 * when a browser may open it (`httpLink`); every string is rendered as React text.
 */

export const TOOL_IDS = ['dashboards', 'alerts', 'logs', 'traces'] as const
export type ToolId = (typeof TOOL_IDS)[number]

export const ALERT_SOURCES = ['prometheus', 'not_configured', 'offline_mode', 'refused', 'unavailable'] as const
export type AlertSource = (typeof ALERT_SOURCES)[number]

export interface ToolLink {
  id: ToolId
  /** The environment setting that holds the address. */
  setting: string
  url: string | null
}

export interface ActiveAlert {
  name: string
  state: 'firing' | 'pending'
  severity: string | null
  active_at: string | null
  summary: string | null
  runbook_url: string | null
}

export interface ActiveAlerts {
  source: AlertSource
  total: number | null
  firing: number | null
  pending: number | null
  max_listed: number
  alerts: ActiveAlert[]
}

export interface SystemSignals {
  tools: ToolLink[]
  alerts: ActiveAlerts
  checked_at: string
}

export interface LogLevelOverride {
  logger: string
  level: string
  expires_in_seconds: number
}

export interface LogLevels {
  base_level: string
  overrides: LogLevelOverride[]
}

export interface IngestionHealth {
  status: string
  redis_used_pct: number | null
  rejects_this_minute: number | null
  live_sessions: number | null
  pending_dispatches: number | null
  dead_letters: number | null
  /** Every queue the server named; `null` = that queue could not be read. */
  queues: { name: string; depth: number | null }[]
}

type Rec = Record<string, unknown>
const rec = (v: unknown): Rec | null => (typeof v === 'object' && v !== null && !Array.isArray(v) ? (v as Rec) : null)
const str = (v: unknown): string | null => (typeof v === 'string' && v.length > 0 ? v : null)
const count = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null)

/**
 * An address a browser may be sent to: http or https, a host, no credentials, no whitespace or control
 * characters. Plain http is allowed in every build, unlike `isSafeExternalUrl`: these are the operator's own
 * tools, usually on a private network without TLS, and the server checked each address at start-up.
 */
export function httpLink(v: unknown): string | null {
  // eslint-disable-next-line no-control-regex
  if (typeof v !== 'string' || v.length === 0 || v.length > 2048 || /[\s\u0000-\u001F\u007F]/.test(v)) return null
  try {
    const url = new URL(v)
    const web = url.protocol === 'http:' || url.protocol === 'https:'
    return web && url.hostname && !url.username && !url.password ? v : null
  } catch {
    return null
  }
}
const link = httpLink

/** `null` for an answer the page cannot trust (the hook then reports an error, not an empty page). */
export function parseSystemSignals(raw: unknown): SystemSignals | null {
  const body = rec(raw)
  const alerts = rec(body?.alerts)
  if (!body || !alerts || !Array.isArray(body.tools) || !Array.isArray(alerts.alerts)) return null
  const source = ALERT_SOURCES.find((s) => s === alerts.source)
  if (!source) return null
  const read = source === 'prometheus'
  const total = count(alerts.total)
  const firing = count(alerts.firing)
  const pending = count(alerts.pending)
  // A Prometheus answer without its counts is not an answer.
  if (read && (total === null || firing === null || pending === null)) return null

  const tools: ToolLink[] = []
  for (const id of TOOL_IDS) {
    const entry = body.tools.map(rec).find((t) => t?.id === id)
    if (!entry) return null
    tools.push({ id, setting: str(entry.setting) ?? '', url: link(entry.url) })
  }
  const listed: ActiveAlert[] = []
  for (const item of read ? alerts.alerts.map(rec) : []) {
    const name = str(item?.name)
    const state = item?.state === 'firing' || item?.state === 'pending' ? item.state : null
    if (!item || !name || !state) continue
    listed.push({
      name,
      state,
      severity: str(item.severity),
      active_at: str(item.active_at),
      summary: str(item.summary),
      runbook_url: link(item.runbook_url),
    })
  }
  return {
    tools,
    alerts: {
      source,
      total: read ? total : null,
      firing: read ? firing : null,
      pending: read ? pending : null,
      max_listed: count(alerts.max_listed) ?? listed.length,
      alerts: listed,
    },
    checked_at: str(body.checked_at) ?? '',
  }
}

export function parseLogLevels(raw: unknown): LogLevels | null {
  const body = rec(raw)
  const base = str(body?.base_level)
  if (!body || !base || !Array.isArray(body.overrides)) return null
  const overrides: LogLevelOverride[] = []
  for (const item of body.overrides.map(rec)) {
    const logger = str(item?.logger)
    const level = str(item?.level)
    const left = count(item?.expires_in_seconds)
    if (logger && level && left !== null) overrides.push({ logger, level, expires_in_seconds: left })
  }
  return { base_level: base, overrides }
}

export function parseIngestionHealth(raw: unknown): IngestionHealth | null {
  const body = rec(raw)
  const status = str(body?.status)
  if (!body || !status) return null
  const dlq = rec(body.dlq)
  const persist = count(dlq?.persist_live_session)
  const stream = count(dlq?.stream)
  const queues = Object.entries(rec(body.queues) ?? {})
    .map(([name, depth]) => ({ name, depth: count(depth) }))
    .sort((a, b) => a.name.localeCompare(b.name))
  return {
    status,
    redis_used_pct: count(rec(body.redis)?.used_pct),
    rejects_this_minute: count(rec(body.recent)?.reject_count_this_minute),
    live_sessions: count(rec(body.live_sessions)?.active),
    pending_dispatches: count(rec(body.ai_pipeline)?.pending_dispatches),
    // One unread list makes the sum unknown, never a smaller number.
    dead_letters: persist === null || stream === null ? null : persist + stream,
    queues,
  }
}
