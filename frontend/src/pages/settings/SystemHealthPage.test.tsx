/**
 * Settings › System › System health: the page, its parsers (`types/systemSignals`) and its pure model.
 *
 * The REAL hooks (`useSystemSignals`, `useLogLevels`, `useIngestionHealth`) and service run in an isolated
 * SWRConfig; only the HTTP helper (`services/http`) is mocked, so every request assertion is on the path the
 * browser would send. `useSystemHealth` (the shell's `/health/details` poll, tested in its own file) is set
 * per test. The thread through every case: a value that was not read is never shown as zero or as healthy.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { HealthDetails, SystemHealth } from '@/hooks/useSystemHealth'
import { MALFORMED_ANSWER } from '@/hooks/useSystemSignals'
import { httpLink, parseIngestionHealth, parseLogLevels, parseSystemSignals } from '@/types/systemSignals'
import { formatCompactDateTime } from '@/utils/formatters'
import SystemHealthPage from './SystemHealthPage'
import {
  ADMIN_ONLY, HEALTH_UNREACHABLE, INGESTION_ERROR, NO_OVERRIDES, NOT_READ, SIGNALS_ERROR, alertTone, alertsCutLine,
  alertsLine, buildValue, builtAt, dependencyRows, expiresIn, ingestionFacts, ingestionStatus, toolNotSet, uptime, verdict,
} from './systemHealthModel'

const { http, perms, shell } = vi.hoisted(() => ({
  http: { getData: vi.fn() },
  perms: { isAdmin: true },
  shell: { health: null as unknown },
}))

vi.mock('@/services/http', () => ({ getData: (...a: unknown[]) => http.getData(...a) }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: perms.isAdmin, canAccessManagement: true }),
}))
vi.mock('@/hooks/useSystemHealth', () => ({ useSystemHealth: () => shell.health }))

const SIGNALS = '/api/v1/admin/system-health/signals'
const LOG_LEVELS = '/api/v1/admin/log-levels'
const INGESTION = '/health/ingestion'

const details = (checks: Record<string, { status: string; detail?: string }> = {}): HealthDetails => ({
  status: 'healthy',
  version: '0.2.0',
  build: { revision: 'abc1234', built_at: 'unknown' },
  env: 'production',
  uptime_seconds: 90_061,
  timestamp: '2026-12-30T10:00:00+00:00',
  checks: {
    minio: { status: 'ok' }, postgres: { status: 'ok' }, mongo: { status: 'ok' }, redis: { status: 'ok' },
    ollama: { status: 'skipped', detail: 'AI_OFFLINE_MODE=false — using cloud LLM' }, chromadb: { status: 'ok' },
    ...checks,
  },
})

const shellHealth = (data: HealthDetails | null, isUnreachable = false): SystemHealth => ({
  data, unavailable: [], criticalUnavailable: [], isDegraded: false, isUnreachable,
})

const tools = (urls: Partial<Record<string, string | null>> = {}) =>
  (['dashboards', 'alerts', 'logs', 'traces'] as const).map((id) => ({
    id, setting: `OBSERVABILITY_${id.toUpperCase()}_URL`, url: urls[id] ?? null,
  }))

const notRead = (source: string) => ({ source, total: null, firing: null, pending: null, max_listed: 50, alerts: [] })

const alert = (name: string, over: Record<string, unknown> = {}) => ({
  name, state: 'firing', severity: 'warning', active_at: '2026-12-30T09:00:00Z', summary: null, runbook_url: null, ...over,
})

const signals = (alerts: unknown = notRead('not_configured'), urls = {}) => ({
  tools: tools(urls), alerts, checked_at: '2026-12-30T10:00:00+00:00',
})

const ingestion = (over: Record<string, unknown> = {}) => ({
  status: 'ok',
  redis: { used_pct: 41.5 },
  queues: { ingestion: 3, ai_analysis: 0 },
  live_sessions: { active: 2 },
  ai_pipeline: { pending_dispatches: 0 },
  dlq: { persist_live_session: 0, stream: 0 },
  recent: { reject_count_this_minute: 0 },
  ...over,
})

const logLevels = (overrides: unknown[] = []) => ({ base_level: 'INFO', overrides })

let answers: Record<string, unknown>

function renderPage() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <SystemHealthPage />
      </MemoryRouter>
    </SWRConfig>,
  )
}

const panel = (name: string) => document.querySelector(`[data-system-health-panel="${name}"]`) as HTMLElement
const requested = (url: string) => http.getData.mock.calls.filter(([u]) => u === url).length

beforeEach(() => {
  vi.clearAllMocks()
  perms.isAdmin = true
  shell.health = shellHealth(details())
  answers = { [SIGNALS]: signals(), [LOG_LEVELS]: logLevels(), [INGESTION]: ingestion() }
  http.getData.mockImplementation((url: string) => {
    const answer = answers[url]
    if (answer === undefined) return Promise.reject(new Error(`unexpected GET ${url}`))
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer)
  })
})

describe('parsers', () => {
  it('keeps an address only when a browser may open it — plain http included, for a private tool', () => {
    expect(httpLink('http://grafana.internal:3000/d/x')).toBe('http://grafana.internal:3000/d/x')
    expect(httpLink('https://grafana.example/d/x?orgId=1#panel')).toBe('https://grafana.example/d/x?orgId=1#panel')
    for (const bad of ['javascript:alert(1)', 'ftp://grafana.example/d', 'https://user:pw@grafana.example', '//grafana.example', 'grafana.example',
      'https://grafana.example/a b', 'data:text/html,x', '', null, 7, `https://grafana.example/${'a'.repeat(2048)}`]) {
      expect(httpLink(bad), String(bad)).toBeNull()
    }
  })

  it('drops an unsafe tool or runbook address instead of linking it', () => {
    const parsed = parseSystemSignals(signals(
      { source: 'prometheus', total: 1, firing: 1, pending: 0, max_listed: 50, alerts: [alert('ApiDown', { runbook_url: 'javascript:alert(1)' })] },
      { logs: 'javascript:alert(1)', traces: 'http://jaeger.internal:16686' },
    ))
    expect(parsed?.tools.map((t) => t.url)).toEqual([null, null, null, 'http://jaeger.internal:16686'])
    expect(parsed?.alerts.alerts[0].runbook_url).toBeNull()
  })

  it('an alert list that was not read has no counts, whatever numbers came with it', () => {
    const parsed = parseSystemSignals(signals({ source: 'unavailable', total: 0, firing: 0, pending: 0, max_listed: 50, alerts: [alert('Stale')] }))
    expect(parsed?.alerts).toEqual({ source: 'unavailable', total: null, firing: null, pending: null, max_listed: 50, alerts: [] })
  })

  it('refuses an answer it cannot trust rather than showing an empty page', () => {
    expect(parseSystemSignals(null)).toBeNull()
    expect(parseSystemSignals(signals({ ...notRead('prometheus') }))).toBeNull() // a read with no counts
    expect(parseSystemSignals(signals(notRead('made_up')))).toBeNull()
    expect(parseSystemSignals({ ...signals(), tools: tools().slice(1) })).toBeNull()
    expect(parseSystemSignals({ ...signals(), alerts: { ...notRead('offline_mode'), alerts: null } })).toBeNull()
    expect(parseLogLevels({ overrides: [] })).toBeNull()
    expect(parseIngestionHealth({ redis: {} })).toBeNull()
  })

  it('keeps an unread queue and an unread dead-letter list as unknown, never 0', () => {
    const parsed = parseIngestionHealth(ingestion({ queues: { ingestion: null, ai_analysis: 4 }, dlq: { persist_live_session: 2, stream: null } }))
    expect(parsed?.queues).toEqual([{ name: 'ai_analysis', depth: 4 }, { name: 'ingestion', depth: null }])
    expect(parsed?.dead_letters).toBeNull()
    expect(parseIngestionHealth(ingestion({ dlq: { persist_live_session: 2, stream: 3 } }))?.dead_letters).toBe(5)
  })

  it('keeps only whole log overrides', () => {
    expect(parseLogLevels(logLevels([
      { logger: 'app.services.x', level: 'DEBUG', expires_in_seconds: 120, set_by: 'u1' }, { logger: 'app.y' }, 'nope',
    ]))).toEqual({ base_level: 'INFO', overrides: [{ logger: 'app.services.x', level: 'DEBUG', expires_in_seconds: 120 }] })
  })
})

describe('systemHealthModel', () => {
  it('lists required stores first and words each status', () => {
    const rows = dependencyRows(details({ redis: { status: 'error', detail: 'check failed; see the server log' }, minio: { status: 'degraded' }, chromadb: { status: 'brand_new' } }))
    expect(rows.map((r) => [r.label, r.role, r.word, r.tone])).toEqual([
      ['PostgreSQL', 'Required', 'Working', 'success'],
      ['MongoDB', 'Required', 'Working', 'success'],
      ['Redis', 'Required', 'Failing', 'danger'],
      ['MinIO', 'Optional', 'Not answering', 'warning'],
      ['Ollama', 'Optional', 'Not checked', 'neutral'],
      // A status this page does not know is a problem in the server's own word.
      ['ChromaDB', 'Optional', 'brand_new', 'danger'],
    ])
    expect(rows[2].detail).toBe('check failed; see the server log')
  })

  it('gives one verdict: unknown beats failing beats degraded beats working', () => {
    expect(verdict(details(), false)).toEqual({ word: 'Working', tone: 'success', line: 'Every service that was checked is working.' })
    expect(verdict(details({ minio: { status: 'degraded' } }), false)).toEqual({
      word: 'Degraded', tone: 'warning', line: 'Required services are working. Not answering: MinIO.',
    })
    expect(verdict(details({ minio: { status: 'degraded' }, mongo: { status: 'error' }, redis: { status: 'skipped' } }), false)).toEqual({
      word: 'Failing', tone: 'danger', line: 'A required service is not working: MongoDB, Redis.',
    })
    // A failed poll may still hold the last good answer; it is not shown as current.
    expect(verdict(details(), true)).toEqual({ word: 'Unknown', tone: 'danger', line: HEALTH_UNREACHABLE })
    expect(verdict(null, false).word).toBe('Unknown')
  })

  it('says "no alert" only for a Prometheus answer', () => {
    const read = (over: object) => ({ source: 'prometheus' as const, total: 0, firing: 0, pending: 0, max_listed: 50, alerts: [], ...over })
    expect(alertsLine(read({}))).toBe('No alert is firing or pending.')
    expect(alertsLine(read({ total: 1, firing: 1 }))).toBe('1 alert is firing.')
    expect(alertsLine(read({ total: 5, firing: 3, pending: 2 }))).toBe('3 alerts are firing, 2 pending.')
    expect(alertsLine(read({ total: 2, pending: 2 }))).toBe('0 alerts are firing, 2 pending.')
    for (const source of ['not_configured', 'offline_mode', 'refused', 'unavailable'] as const) {
      const line = alertsLine({ ...read({}), source, total: null, firing: null, pending: null })
      expect(line, source).not.toMatch(/No alert|\b0\b/)
      expect(line.length, source).toBeGreaterThan(20)
    }
  })

  it('says when the alert list was cut, with the real total', () => {
    const listed = Array.from({ length: 50 }, (_, i) => ({ ...alert(`A${i}`), state: 'firing' as const }))
    const cut = { source: 'prometheus' as const, total: 1061, firing: 1061, pending: 0, max_listed: 50, alerts: listed }
    expect(alertsCutLine(cut)).toBe('Showing the first 50 of 1,061.')
    expect(alertsCutLine({ ...cut, total: 50 })).toBeNull()
  })

  it('colours an alert by state and severity', () => {
    expect([alertTone('firing', 'critical'), alertTone('firing', 'Page'), alertTone('firing', 'warning'), alertTone('firing', null), alertTone('pending', 'critical')])
      .toEqual(['danger', 'danger', 'warning', 'warning', 'neutral'])
  })

  it('words ingestion facts, and an unread one as "Not read"', () => {
    const facts = (raw: unknown) => {
      const parsed = parseIngestionHealth(raw)
      if (!parsed) throw new Error('the fixture did not parse')
      return ingestionFacts(parsed)
    }
    const value = (raw: unknown, label: string) => facts(raw).find((f) => f.label === label)?.value
    expect(facts(ingestion()).map((f) => f.value)).toEqual(['41.5%', '0', '2', '3', '0', '0'])
    expect(value(ingestion({ queues: { ingestion: null, ai_analysis: 4 } }), 'Tasks waiting in queues')).toBe(NOT_READ)
    expect(value(ingestion({ queues: {} }), 'Tasks waiting in queues')).toBe(NOT_READ)
    expect(value(ingestion({ redis: { used_pct: null } }), 'Redis memory used')).toBe(NOT_READ)
    expect(value(ingestion({ recent: {} }), 'Rejected this minute')).toBe(NOT_READ)
    expect(value(ingestion({ ai_pipeline: { pending_dispatches: null } }), 'AI pipeline runs waiting')).toBe(NOT_READ)
    expect(ingestionStatus('overload')).toEqual({ word: 'Overloaded', tone: 'danger' })
    expect(ingestionStatus('unknown').tone).toBe('danger')
    expect(ingestionStatus('later')).toEqual({ word: 'later', tone: 'danger' })
  })

  it('formats durations and build values', () => {
    expect([uptime(45), uptime(720), uptime(15_120), uptime(273_600), uptime(-1)]).toEqual(['45s', '12m', '4h 12m', '3d 4h', NOT_READ])
    expect([expiresIn(725), expiresIn(60), expiresIn(45)]).toEqual(['12m left', '1m left', '45s left'])
    expect([buildValue('abc1234'), buildValue('unknown'), buildValue(undefined)]).toEqual(['abc1234', 'Not recorded', 'Not recorded'])
    expect([builtAt('unknown'), builtAt(undefined), builtAt('yesterday')]).toEqual(['Not recorded', 'Not recorded', 'yesterday'])
    expect(builtAt('2026-09-17T08:00:00Z')).toBe(formatCompactDateTime('2026-09-17T08:00:00Z'))
    expect(builtAt('2026-09-17T08:00:00Z')).not.toContain('T08')
  })
})

describe('SystemHealthPage', () => {
  it('tells a non-admin who can open it, and requests nothing for them', async () => {
    perms.isAdmin = false
    renderPage()
    expect(screen.getByText(ADMIN_ONLY)).toBeInTheDocument()
    expect(document.querySelector('[data-system-health]')).toBeNull()
    await new Promise((r) => setTimeout(r, 20))
    expect(http.getData).not.toHaveBeenCalled()
  })

  it('shows the verdict, the build and each dependency for an admin, with one request per read', async () => {
    renderPage()
    await waitFor(() => expect(within(panel('logging')).getByText(NO_OVERRIDES)).toBeInTheDocument())

    const status = within(panel('status'))
    expect(status.getByText('Working')).toHaveAttribute('data-tone', 'success')
    expect(status.getByText('Every service that was checked is working.')).toBeInTheDocument()
    const fact = (label: string) => panel('status').querySelector(`[data-fact="${label}"] dd`)?.textContent
    expect([fact('Version'), fact('Build'), fact('Built'), fact('Environment'), fact('API process running for')])
      .toEqual(['0.2.0', 'abc1234', 'Not recorded', 'production', '1d 1h'])
    expect([...panel('dependencies').querySelectorAll('[data-dependency]')].map((r) => r.getAttribute('data-dependency')))
      .toEqual(['postgres', 'mongo', 'redis', 'minio', 'ollama', 'chromadb'])
    expect([requested(SIGNALS), requested(LOG_LEVELS), requested(INGESTION)]).toEqual([1, 1, 1])
    expect(http.getData).toHaveBeenCalledWith(SIGNALS, { suppressToast: true })
  })

  it('after a failed health poll says Unknown and shows no dependency as current', async () => {
    shell.health = shellHealth(details(), true)
    renderPage()
    const status = within(panel('status'))
    expect(status.getByText('Unknown')).toHaveAttribute('data-tone', 'danger')
    expect(status.getByText(HEALTH_UNREACHABLE)).toBeInTheDocument()
    expect(panel('status').querySelector('[data-fact]')).toBeNull()
    expect(panel('dependencies')).toBeNull()
  })

  it('names a failing required store in the verdict and its row', () => {
    shell.health = shellHealth(details({ postgres: { status: 'error', detail: 'check failed; see the server log' } }))
    renderPage()
    expect(within(panel('status')).getByText('A required service is not working: PostgreSQL.')).toBeInTheDocument()
    const row = within(panel('dependencies').querySelector('[data-dependency="postgres"]') as HTMLElement)
    expect(row.getByText('Failing')).toHaveAttribute('data-tone', 'danger')
    expect(row.getByText('check failed; see the server log')).toBeInTheDocument()
  })

  it('lists active alerts with a runbook link that opens safely in a new tab', async () => {
    answers[SIGNALS] = signals({
      source: 'prometheus', total: 61, firing: 60, pending: 1, max_listed: 50,
      alerts: [
        alert('ApiDown', { severity: 'critical', summary: 'No API pod answers', runbook_url: 'https://docs.example/runbooks#api-down' }),
        alert('QueueSlow', { state: 'pending', severity: 'critical' }),
      ],
    })
    renderPage()
    const alerts = panel('alerts')
    await waitFor(() => expect(within(alerts).getByText('60 alerts are firing, 1 pending.')).toBeInTheDocument())

    const down = within(alerts.querySelector('[data-alert="ApiDown"]') as HTMLElement)
    expect(down.getByText('critical')).toHaveAttribute('data-tone', 'danger')
    expect(down.getByText('No API pod answers')).toBeInTheDocument()
    const runbook = down.getByRole('link', { name: /Runbook/ })
    expect(runbook).toHaveAttribute('href', 'https://docs.example/runbooks#api-down')
    expect(runbook).toHaveAttribute('target', '_blank')
    expect(runbook).toHaveAttribute('rel', 'noopener noreferrer')
    const slow = within(alerts.querySelector('[data-alert="QueueSlow"]') as HTMLElement)
    expect(slow.getByText('Pending')).toHaveAttribute('data-tone', 'neutral')
    expect(slow.queryByRole('link')).toBeNull()
    expect(within(alerts).getByText('Showing the first 2 of 61.')).toBeInTheDocument()
  })

  it.each([
    ['not_configured', 'Alerts are not read: no Prometheus address is set (PROMETHEUS_URL).'],
    ['offline_mode', 'Alerts are not read while offline mode is on (AI_OFFLINE_MODE).'],
    ['unavailable', 'Prometheus did not answer, so it is not known whether an alert is firing.'],
  ])('says why the alert list was not read (%s) and never "no alert"', async (source, line) => {
    answers[SIGNALS] = signals(notRead(source))
    renderPage()
    await waitFor(() => expect(within(panel('alerts')).getByText(line)).toBeInTheDocument())
    expect(panel('alerts').textContent).not.toMatch(/No alert/)
    expect(panel('alerts').querySelector('[data-alert]')).toBeNull()
  })

  it('links a configured tool and names the setting of one that is not set', async () => {
    answers[SIGNALS] = signals(notRead('not_configured'), { dashboards: 'http://grafana.internal:3001/d/testlookup', logs: 'javascript:alert(1)' })
    renderPage()
    await waitFor(() => expect(panel('tools').querySelector('[data-tool="dashboards"]')).not.toBeNull())

    const dashboards = within(panel('tools').querySelector('[data-tool="dashboards"]') as HTMLElement).getByRole('link', { name: /Dashboards/ })
    expect(dashboards).toHaveAttribute('href', 'http://grafana.internal:3001/d/testlookup')
    expect(dashboards).toHaveAttribute('target', '_blank')
    expect(dashboards).toHaveAttribute('rel', 'noopener noreferrer')
    for (const id of ['alerts', 'logs', 'traces']) {
      const item = within(panel('tools').querySelector(`[data-tool="${id}"]`) as HTMLElement)
      expect(item.queryByRole('link'), id).toBeNull()
      expect(item.getByText(toolNotSet(`OBSERVABILITY_${id.toUpperCase()}_URL`))).toBeInTheDocument()
    }
    expect(panel('tools').querySelectorAll('a')).toHaveLength(1)
  })

  it('shows ingestion numbers, and an unread one as "Not read"', async () => {
    answers[INGESTION] = ingestion({ status: 'unknown', redis: { used_pct: null }, queues: { ingestion: null } })
    renderPage()
    await waitFor(() => expect(within(panel('ingestion')).getByText('Unknown')).toHaveAttribute('data-tone', 'danger'))
    const fact = (label: string) => panel('ingestion').querySelector(`[data-fact="${label}"] dd`)?.textContent
    expect([fact('Redis memory used'), fact('Tasks waiting in queues'), fact('Live sessions')]).toEqual([NOT_READ, NOT_READ, '2'])
  })

  it('lists a temporary log level with the time it has left', async () => {
    answers[LOG_LEVELS] = logLevels([{ logger: 'app.services.ingestion_pipeline', level: 'DEBUG', expires_in_seconds: 725, set_by: 'u1' }])
    renderPage()
    await waitFor(() => expect(panel('logging').querySelector('[data-log-override]')).not.toBeNull())
    const override = within(panel('logging').querySelector('[data-log-override="app.services.ingestion_pipeline"]') as HTMLElement)
    expect(override.getByText('DEBUG')).toBeInTheDocument()
    expect(override.getByText('12m left')).toBeInTheDocument()
    expect(panel('logging').querySelector('[data-fact="Level set at start-up"] dd')?.textContent).toBe('INFO')
    expect(within(panel('logging')).queryByText(NO_OVERRIDES)).toBeNull()
  })

  it('a failed read is said in its own panel, with a Retry, while the other panels load', async () => {
    answers[SIGNALS] = new Error('boom')
    renderPage()
    await waitFor(() => expect(within(panel('alerts')).getByText(SIGNALS_ERROR)).toBeInTheDocument())
    expect(within(panel('tools')).getByText(SIGNALS_ERROR)).toBeInTheDocument()
    // No HTTP answer at all: the shared "we could not look" wording, with a Retry.
    expect(within(panel('alerts')).getByTestId('system-health-alerts-unavailable')).toHaveTextContent("Can't reach the server")
    await waitFor(() => expect(within(panel('ingestion')).getByText('Accepting')).toBeInTheDocument())
    expect(within(panel('status')).getByText('Working')).toBeInTheDocument()
    expect(panel('alerts').textContent).not.toMatch(/No alert/)

    answers[SIGNALS] = signals({ source: 'prometheus', total: 0, firing: 0, pending: 0, max_listed: 50, alerts: [] })
    fireEvent.click(within(panel('alerts')).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(within(panel('alerts')).getByText('No alert is firing or pending.')).toBeInTheDocument())
    expect(panel('tools').querySelectorAll('[data-tool]')).toHaveLength(4)
  })

  it('a malformed answer is a failed read, not an empty panel', async () => {
    answers[INGESTION] = { queues: {} }
    answers[SIGNALS] = { tools: [], alerts: notRead('prometheus') }
    renderPage()
    await waitFor(() => expect(within(panel('ingestion')).getByText(INGESTION_ERROR)).toBeInTheDocument())
    await waitFor(() => expect(within(panel('alerts')).getByText(SIGNALS_ERROR)).toBeInTheDocument())
    expect(panel('ingestion').querySelector('[data-fact]')).toBeNull()
    // The server DID answer: this is not worded as an outage.
    expect(within(panel('ingestion')).getByText(MALFORMED_ANSWER)).toBeInTheDocument()
    expect(panel('ingestion').textContent).not.toMatch(/reach the server/)
    answers[INGESTION] = ingestion()
    fireEvent.click(within(panel('ingestion')).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(within(panel('ingestion')).getByText('Accepting')).toBeInTheDocument())
  })

  it('a refusal shows its status and offers no Retry that cannot help', async () => {
    answers[LOG_LEVELS] = Object.assign(new Error('Request failed with status code 403'), {
      isAxiosError: true, response: { status: 403, data: { detail: 'Administrator role required.' } },
    })
    renderPage()
    const refused = await within(panel('logging')).findByTestId('system-health-logging-unavailable')
    expect(refused).toHaveTextContent('Administrator role required.')
    expect(refused).toHaveTextContent('HTTP 403')
    expect(within(panel('logging')).queryByRole('button', { name: 'Retry' })).toBeNull()
  })

  it('Refresh reads every panel again', async () => {
    renderPage()
    await waitFor(() => expect(requested(INGESTION)).toBe(1))
    await waitFor(() => expect(within(panel('logging')).getByText(NO_OVERRIDES)).toBeInTheDocument())
    answers[LOG_LEVELS] = logLevels([{ logger: 'app.core.x', level: 'DEBUG', expires_in_seconds: 30, set_by: 'u1' }])

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))

    await waitFor(() => expect([requested(SIGNALS), requested(LOG_LEVELS), requested(INGESTION)]).toEqual([2, 2, 2]))
    await waitFor(() => expect(within(panel('logging')).getByText('30s left')).toBeInTheDocument())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled())
  })
})
