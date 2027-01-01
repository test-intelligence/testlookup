/**
 * Settings › System › System health: `/settings/system-health`, admin-only.
 *
 * One page that answers "is it working, and where do I look": the dependency checks the shell already polls,
 * the alerts the operator's Prometheus holds, links to their dashboards / alerts / logs / traces, the
 * ingestion gate, and the log level in force.
 *
 *  - Status and Dependencies read the shell's `/health/details` poll (`useSystemHealth`, the same SWR key: no
 *    second request). A failed poll reads "Unknown", never the last good answer.
 *  - Active alerts, Monitoring tools: ONE `GET /api/v1/admin/system-health/signals`.
 *  - Ingestion: `GET /health/ingestion`. Logging: `GET /api/v1/admin/log-levels` (read-only here).
 *
 * A non-admin who opens the URL reads who can, and the page requests nothing for them. Each panel shows its
 * own failed read (`DataUnavailable`: the reason, the HTTP status, a Retry when one can help; a readable-but-
 * malformed answer is said as that, not as an outage); one failing does not blank the others. A number the server could not read is
 * the words "Not read". Every name, sentence and address is React text; a link opens in a new tab with
 * `rel="noopener noreferrer"` and only when it passed `httpLink`.
 */
import { useState, type ReactNode } from 'react'
import { ExternalLink } from 'lucide-react'
import { useSWRConfig } from 'swr'
import { helpTopicParam } from '@/components/help/helpTopics'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import PageHeader from '@/components/ui/PageHeader'
import { Panel } from '@/components/ui/PanelHeader'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import { usePermissions } from '@/hooks/usePermissions'
import { useSystemHealth } from '@/hooks/useSystemHealth'
import {
  MALFORMED_ANSWER, MalformedAnswer, useIngestionHealth, useLogLevels, useSystemSignals, type Read,
} from '@/hooks/useSystemSignals'
import type { ActiveAlerts, IngestionHealth, LogLevels, ToolLink } from '@/types/systemSignals'
import { formatCompactDateTime } from '@/utils/formatters'
import {
  ADMIN_ONLY, ALERTS_TITLE, DEPENDENCIES_TITLE, INGESTION_ERROR, INGESTION_TITLE, LOGGING_ERROR, LOGGING_TITLE,
  NO_OVERRIDES, PAGE_SUBTITLE, PAGE_TITLE, REFERENCE_HINT, REFRESH, SIGNALS_ERROR, STATUS_TITLE, TONE_CLASS,
  TOOLS_TITLE, TOOL_LABEL, alertTone, alertsCutLine, alertsLine, buildValue, builtAt, dependencyRows, expiresIn,
  ingestionFacts, ingestionStatus, toolNotSet, uptime, verdict, type Fact, type Tone,
} from './systemHealthModel'

const HELP_TOPIC = helpTopicParam('/settings/system-health')
const HINT = 'm-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]'
const SENTENCE = 'm-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]'
const LINK = 'inline-flex items-center gap-1 text-[var(--color-accent-ink)] hover:underline'

export default function SystemHealthPage() {
  const { isAdmin } = usePermissions()
  if (!isAdmin) {
    return (
      <div className="space-y-4">
        <PageHeader compact title={PAGE_TITLE} subtitle={PAGE_SUBTITLE} helpTopic={HELP_TOPIC} />
        <p data-system-health-admin-only="" className="m-0 text-sm text-[var(--color-text-secondary)]">{ADMIN_ONLY}</p>
      </div>
    )
  }
  return <SystemHealthForAdmin />
}

function SystemHealthForAdmin() {
  const health = useSystemHealth()
  const signals = useSystemSignals()
  const ingestion = useIngestionHealth()
  const logLevels = useLogLevels()
  const { mutate: mutateKey } = useSWRConfig()
  const [refreshing, setRefreshing] = useState(false)

  const refresh = async () => {
    setRefreshing(true)
    try {
      // 'system-health' is the shell's `/health/details` key (`useSystemHealth`).
      await Promise.allSettled([mutateKey('system-health'), signals.refresh(), ingestion.refresh(), logLevels.refresh()])
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <div className="space-y-4" data-system-health="">
      <PageHeader
        compact
        title={PAGE_TITLE}
        subtitle={PAGE_SUBTITLE}
        helpTopic={HELP_TOPIC}
        actions={
          <button type="button" className="btn-secondary" onClick={() => void refresh()} disabled={refreshing}>
            {refreshing ? 'Refreshing…' : REFRESH}
          </button>
        }
      />
      <StatusPanel health={health} />
      <DependenciesPanel health={health} />
      <ReadPanel title={ALERTS_TITLE} name="alerts" read={signals} error={SIGNALS_ERROR}>
        {(data) => <Alerts alerts={data.alerts} />}
      </ReadPanel>
      <ReadPanel title={TOOLS_TITLE} name="tools" read={signals} error={SIGNALS_ERROR}>
        {(data) => <Tools tools={data.tools} />}
      </ReadPanel>
      <ReadPanel title={INGESTION_TITLE} name="ingestion" read={ingestion} error={INGESTION_ERROR}>
        {(data) => <Ingestion ingestion={data} />}
      </ReadPanel>
      <ReadPanel title={LOGGING_TITLE} name="logging" read={logLevels} error={LOGGING_ERROR}>
        {(data) => <Logging levels={data} />}
      </ReadPanel>
    </div>
  )
}

function Pill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span data-tone={tone} className={`badge whitespace-nowrap ${TONE_CLASS[tone]}`}>{children}</span>
}

function Facts({ facts }: { facts: Fact[] }) {
  return (
    <dl className="m-0 grid grid-cols-[minmax(0,1fr)_auto] gap-x-6 gap-y-1.5 text-sm sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]">
      {facts.map((fact) => (
        <div key={fact.label} className="contents" data-fact={fact.label}>
          <dt className="min-w-0 text-[var(--color-text-secondary)]">{fact.label}</dt>
          <dd className="m-0 min-w-0 tabular-nums text-[var(--color-text)] [overflow-wrap:anywhere]">{fact.value}</dd>
        </div>
      ))}
    </dl>
  )
}

/** A panel over one read: its own spinner, its own failed-read line with a Retry, or the body. */
function ReadPanel<T>({ title, name, read, error, children }: {
  title: string
  name: string
  read: Read<T>
  error: string
  children: (data: T) => ReactNode
}) {
  return (
    <div data-system-health-panel={name}>
      <Panel title={title}>
        <div className="flex flex-col gap-3 p-4">
          {read.data ? (
            children(read.data)
          ) : read.error ? (
            <div className="flex flex-col gap-2" data-system-health-error="">
              <p className="m-0 text-sm font-medium text-[var(--color-text)]">{error}</p>
              {read.error instanceof MalformedAnswer ? (
                <div className="flex flex-wrap items-center gap-3" role="alert">
                  <p className={HINT}>{MALFORMED_ANSWER}</p>
                  <button type="button" className="btn-secondary btn-sm" onClick={() => void read.refresh()}>Retry</button>
                </div>
              ) : (
                <DataUnavailable error={read.error} onRetry={() => void read.refresh()} testId={`system-health-${name}-unavailable`} />
              )}
            </div>
          ) : (
            <div className="flex justify-center py-4"><LoadingSpinner /></div>
          )}
        </div>
      </Panel>
    </div>
  )
}

function StatusPanel({ health }: { health: ReturnType<typeof useSystemHealth> }) {
  const { data, isUnreachable } = health
  const loading = !data && !isUnreachable
  const state = verdict(data, isUnreachable)
  return (
    <div data-system-health-panel="status">
      <Panel title={STATUS_TITLE} actions={loading ? undefined : <Pill tone={state.tone}>{state.word}</Pill>}>
        <div className="flex flex-col gap-3 p-4">
          {loading ? (
            <div className="flex justify-center py-4"><LoadingSpinner /></div>
          ) : (
            <>
              <p className={SENTENCE} data-system-health-verdict="">{state.line}</p>
              {data && !isUnreachable && (
                <Facts
                  facts={[
                    { label: 'Version', value: data.version },
                    { label: 'Build', value: buildValue(data.build?.revision) },
                    { label: 'Built', value: builtAt(data.build?.built_at) },
                    { label: 'Environment', value: data.env },
                    { label: 'API process running for', value: uptime(data.uptime_seconds) },
                    { label: 'Checked', value: formatCompactDateTime(data.timestamp) },
                  ]}
                />
              )}
            </>
          )}
        </div>
      </Panel>
    </div>
  )
}

function DependenciesPanel({ health }: { health: ReturnType<typeof useSystemHealth> }) {
  // After a failed poll the last answer is old: the Status panel says "Unknown", and no row is shown as current.
  if (!health.data || health.isUnreachable) return null
  const rows = dependencyRows(health.data)
  return (
    <div data-system-health-panel="dependencies">
      <Panel title={DEPENDENCIES_TITLE}>
        <Table density="dense">
          <thead>
            <tr>
              <Th>Service</Th>
              <Th>Needed</Th>
              <Th>Status</Th>
              <Th>Detail</Th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <Tr key={row.name} interactive={false} data-dependency={row.name}>
                <Td className="whitespace-nowrap font-medium">{row.label}</Td>
                <Td className="whitespace-nowrap text-[var(--color-text-secondary)]">{row.role}</Td>
                <Td><Pill tone={row.tone}>{row.word}</Pill></Td>
                <Td className="text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{row.detail}</Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      </Panel>
    </div>
  )
}

function Alerts({ alerts }: { alerts: ActiveAlerts }) {
  const cut = alertsCutLine(alerts)
  return (
    <>
      <p className={SENTENCE} data-system-health-alerts-line="">{alertsLine(alerts)}</p>
      {alerts.alerts.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {alerts.alerts.map((alert, index) => (
            <li
              key={`${alert.name}:${alert.active_at ?? ''}:${index}`}
              data-alert={alert.name}
              className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm"
            >
              <Pill tone={alertTone(alert.state, alert.severity)}>
                {alert.state === 'pending' ? 'Pending' : alert.severity ?? 'Firing'}
              </Pill>
              <span className="font-medium text-[var(--color-text)] [overflow-wrap:anywhere]">{alert.name}</span>
              {alert.summary && <span className="min-w-0 text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{alert.summary}</span>}
              {alert.active_at && <span className="text-xs text-[var(--color-text-muted)]">since {formatCompactDateTime(alert.active_at)}</span>}
              {alert.runbook_url && (
                <a className={LINK} href={alert.runbook_url} target="_blank" rel="noopener noreferrer">
                  Runbook <ExternalLink size={12} aria-hidden="true" />
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
      {cut && <p className={HINT} data-system-health-alerts-cut="">{cut}</p>}
    </>
  )
}

function Tools({ tools }: { tools: ToolLink[] }) {
  return (
    <>
      <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
        {tools.map((tool) => (
          <li key={tool.id} data-tool={tool.id} className="flex flex-col gap-0.5 text-sm">
            {tool.url ? (
              <a className={`${LINK} self-start font-medium`} href={tool.url} target="_blank" rel="noopener noreferrer">
                {TOOL_LABEL[tool.id].label} <ExternalLink size={12} aria-hidden="true" />
              </a>
            ) : (
              <span className="font-medium text-[var(--color-text)]">{TOOL_LABEL[tool.id].label}</span>
            )}
            <span className="text-[var(--color-text-secondary)]">{TOOL_LABEL[tool.id].description}</span>
            {!tool.url && <span className={HINT}>{toolNotSet(tool.setting)}</span>}
          </li>
        ))}
      </ul>
      <p className={HINT}>{REFERENCE_HINT}</p>
    </>
  )
}

function Ingestion({ ingestion }: { ingestion: IngestionHealth }) {
  const state = ingestionStatus(ingestion.status)
  return (
    <>
      <div><Pill tone={state.tone}>{state.word}</Pill></div>
      <Facts facts={ingestionFacts(ingestion)} />
    </>
  )
}

function Logging({ levels }: { levels: LogLevels }) {
  return (
    <>
      <Facts facts={[{ label: 'Level set at start-up', value: levels.base_level }]} />
      {levels.overrides.length === 0 ? (
        <p className={HINT}>{NO_OVERRIDES}</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-sm">
          {levels.overrides.map((override) => (
            <li key={override.logger} data-log-override={override.logger} className="flex flex-wrap items-baseline gap-x-3">
              <span className="font-mono text-[var(--color-text)] [overflow-wrap:anywhere]">{override.logger}</span>
              <span className="font-medium text-[var(--color-text)]">{override.level}</span>
              <span className="text-xs text-[var(--color-text-muted)]">{expiresIn(override.expires_in_seconds)}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}
