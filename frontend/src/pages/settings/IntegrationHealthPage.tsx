import { useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { clsx } from 'clsx';
import PageHeader from '@/components/ui/PageHeader';
import WorkflowTimeline from '@/components/workflow/WorkflowTimeline';
import Disclosure from '@/components/ui/Disclosure';
import { buildIntegrationHealthWorkflow } from '@/components/workflow/workflowPresets';
import {
  useHealthTrends,
  useIntegrationStatusAll,
  useProviderHistory,
  refreshIntegrationHealth,
} from '@/hooks/useIntegrationHealth';
import { usePermissions } from '@/hooks/usePermissions';
import { triggerProbe } from '../../services/integrationHealthService';
import { formatCompactDateTime } from '@/utils/formatters'
import { helpTopicParam } from '@/components/help/helpTopics'
import IntegrationHealthProjectRows from './IntegrationHealthProjectRows';
import {
  ROLE_LINE,
  globalRows,
  historyOptionLabel,
  historyOptionValue,
  historyRows,
  parseHistoryOption,
  rowKey,
} from './integrationHealthModel';

const HELP_TOPIC = helpTopicParam('/settings/integration-health')

// W29a UIX-07: a probe's health is a UI meaning (success / warning / danger),
// not a test result. "degraded" is the warning hue (it was skipped-gold); the
// chip's text is its family's ink on the tint (UIX-03). A skipped probe is a
// workflow state and stays neutral (§0.8).
const STATUS_COLORS: Record<string, string> = {
  healthy: 'bg-[var(--ui-success-bg)]/40 text-[var(--ui-success-ink)]',
  degraded: 'bg-[var(--ui-warning-bg)]/40 text-[var(--ui-warning-ink)]',
  down: 'bg-[var(--ui-danger-bg)]/40 text-[var(--ui-danger-ink)]',
  auth_error: 'bg-[var(--ui-danger-bg)]/40 text-[var(--ui-danger-ink)]',
  timeout: 'bg-[var(--ui-warning-bg)]/40 text-[var(--ui-warning-ink)]',
  unknown: 'bg-[var(--color-bg-card)] text-[var(--color-text-muted)]',
  skipped: 'bg-[var(--color-bg-card)] text-[var(--color-text-muted)]',
};

type Tab = 'status' | 'trends' | 'history';

export default function IntegrationHealthPage() {
  // W10 INT-04 (D-14): every /integration-health route is QA lead and above, so
  // below that the page says so and asks nothing (it used to toast 403s).
  const { canAccessManagement: allowed } = usePermissions();
  const [tab, setTab] = useState<Tab>('status');
  // The History select's value: a provider (deployment-wide) or `provider:projectId`.
  const [selectedProvider, setSelectedProvider] = useState<string>('');
  const [probing, setProbing] = useState(false);
  const selected = parseHistoryOption(selectedProvider);

  // `?scope=all`: the deployment-wide rows, each project's GitHub / GitLab row, the paused webhooks.
  const { statuses, isLoading: statusLoading } = useIntegrationStatusAll(allowed);
  const { trends, isLoading: trendsLoading } = useHealthTrends(allowed && tab === 'trends');
  const { history, isLoading: historyLoading } = useProviderHistory(selected.provider, allowed && tab === 'history', 7, selected.projectId);
  const globals = useMemo(() => globalRows(statuses), [statuses]);
  const historyChoices = useMemo(() => historyRows(statuses), [statuses]);
  const selectedLabel = historyChoices.find(r => historyOptionValue(r) === selectedProvider);

  const loading =
    tab === 'status' ? statusLoading : tab === 'trends' ? trendsLoading : historyLoading;

  const handleProbe = async (provider?: string, projectId?: string) => {
    setProbing(true);
    try {
      // A project row probes that project's integration only; otherwise today's call.
      if (projectId) await triggerProbe(provider, projectId);
      else await triggerProbe(provider);
      toast.success(provider ? `Probed ${provider}` : 'All integrations probed');
      refreshIntegrationHealth();
    } catch { toast.error('Probe failed'); }
    finally { setProbing(false); }
  };

  const tabs: { key: Tab; label: string }[] = [
    { key: 'status', label: 'Current Status' },
    { key: 'trends', label: 'Trends (7d)' },
    { key: 'history', label: 'Probe History' },
  ];

  // The workflow timeline is the deployment-wide picture: global rows (and a global history) only.
  const workflow = useMemo(
    () => buildIntegrationHealthWorkflow(globals, selected.projectId ? [] : history, selected.projectId ? '' : selected.provider),
    [globals, history, selected.projectId, selected.provider],
  );

  if (!allowed) {
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Integration health"
          subtitle="Active health probes for Jira, Splunk, GitHub, Slack, Teams, SMTP, and more."
          helpTopic={HELP_TOPIC}
        />
        <p data-health-role-line="" className="text-sm text-[var(--color-text-muted)]">{ROLE_LINE}</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Integration health"
        subtitle="Active health probes for Jira, Splunk, GitHub, Slack, Teams, SMTP, and more."
        helpTopic={HELP_TOPIC}
        actions={
          <button onClick={() => handleProbe()} disabled={probing}
            className="btn-primary">
            {probing ? 'Probing...' : 'Probe All Now'}
          </button>
        }
      />

      <div className="flex gap-1 border-b border-[var(--color-border)]">
        {tabs.map(t => (
          <button key={t.key} onClick={() => setTab(t.key)}
            className={clsx('px-4 py-2 text-sm font-medium rounded-t-lg', tab === t.key ? 'bg-[var(--color-bg-secondary)] text-[var(--color-text)] border-b-2 border-[var(--color-border)]' : 'text-[var(--color-text-muted)] hover:text-[var(--color-text)]')}>
            {t.label}
          </button>
        ))}
      </div>

      {loading ? <div className="text-[var(--color-text-muted)] text-center py-8">Loading…</div> : (
        <>
          {/* Current Status */}
          {tab === 'status' && (
            <div className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {statuses.length === 0 && <div className="col-span-full text-center py-8 text-[var(--color-text-muted)]">No health data yet. Click "Probe All Now" to start.</div>}
              {globals.map(s => (
                <div key={rowKey(s)} className="bg-[var(--color-bg-secondary)] rounded-lg p-4">
                  <div className="flex justify-between items-center mb-2">
                    <span className="text-[var(--color-text)] font-medium capitalize">{s.provider}</span>
                    <span className={clsx('px-2 py-0.5 rounded text-xs font-medium', STATUS_COLORS[s.status] || STATUS_COLORS.unknown)}>
                      {s.status}
                    </span>
                  </div>
                  <div className="space-y-1 text-xs text-[var(--color-text-muted)]">
                    {s.response_ms != null && <p>Latency: <span className="text-[var(--color-text-secondary)]">{s.response_ms}ms</span></p>}
                    {s.message && <p className="truncate" title={s.message}>{s.message}</p>}
                    {s.consecutive_failures > 0 && (
                      <p className="text-[var(--status-failed-ink)]">Consecutive failures: {s.consecutive_failures}</p>
                    )}
                    {s.last_checked_at && <p>Last checked: {formatCompactDateTime(s.last_checked_at)}</p>}
                  </div>
                  <button onClick={() => handleProbe(s.provider)} disabled={probing}
                    className="mt-2 text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)]">
                    Probe now
                  </button>
                </div>
              ))}
            </div>
            {/* W10 INT-04: each project's GitHub / GitLab integration, then the paused webhooks. */}
            <IntegrationHealthProjectRows rows={statuses} probing={probing} onProbe={(provider, projectId) => { void handleProbe(provider, projectId) }} />
            </div>
          )}

          {/* Trends */}
          {tab === 'trends' && (
            <div className="space-y-2">
              {trends.length === 0 && <div className="text-center py-8 text-[var(--color-text-muted)]">No trend data available.</div>}
              <div className="bg-[var(--color-bg-hover)]/50 rounded-lg px-4 py-2 grid grid-cols-8 gap-2 text-xs text-[var(--color-text-muted)] font-medium">
                <span>Provider</span><span>Uptime</span><span>Healthy</span><span>Degraded</span><span>Down</span><span>Timeout</span><span>Auth failed</span><span>Avg Latency</span>
              </div>
              {trends.map(t => (
                <div key={t.provider} className="bg-[var(--color-bg-secondary)] rounded-lg px-4 py-3 grid grid-cols-8 gap-2 items-center text-sm">
                  <span className="text-[var(--color-text)] capitalize font-medium">{t.provider}</span>
                  <span className={clsx('font-mono', t.uptime_pct >= 99 ? 'text-[var(--status-passed-ink)]' : t.uptime_pct >= 90 ? 'text-[var(--ui-warning-ink)]' : 'text-[var(--status-failed-ink)]')}>
                    {t.uptime_pct}%
                  </span>
                  <span className="text-[var(--status-passed-ink)] text-xs">{t.healthy}</span>
                  <span className="text-[var(--ui-warning-ink)] text-xs">{t.degraded}</span>
                  <span className="text-[var(--status-failed-ink)] text-xs">{t.down}</span>
                  <span className="text-[var(--status-broken-ink)] text-xs">{t.timeout ?? 0}</span>
                  <span className="text-[var(--status-broken-ink)] text-xs">{t.auth_error ?? 0}</span>
                  <span className="text-[var(--color-text-muted)] text-xs">{t.avg_response_ms}ms</span>
                </div>
              ))}
            </div>
          )}

          {/* History */}
          {tab === 'history' && (
            <div className="space-y-4">
              <div className="flex gap-2">
                <select value={selectedProvider} onChange={e => setSelectedProvider(e.target.value)}
                  className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm">
                  <option value="">Select provider...</option>
                  {historyChoices.map(s => <option key={rowKey(s)} value={historyOptionValue(s)}>{historyOptionLabel(s)}</option>)}
                </select>
              </div>
              {!selectedProvider && <div className="text-center py-8 text-[var(--color-text-muted)]">Select a provider to view probe history.</div>}
              {selectedProvider && history.length === 0 && <div className="text-center py-8 text-[var(--color-text-muted)]">No history for {selectedLabel ? historyOptionLabel(selectedLabel) : selected.provider}.</div>}
              {history.map(h => (
                <div key={h.id} className="bg-[var(--color-bg-secondary)] rounded px-3 py-2 flex justify-between items-center text-sm">
                  <div className="flex items-center gap-3">
                    <span className={clsx('px-2 py-0.5 rounded text-xs', STATUS_COLORS[h.status] || STATUS_COLORS.unknown)}>{h.status}</span>
                    <span className="text-[var(--color-text-muted)] text-xs">{h.response_ms != null ? `${h.response_ms}ms` : '—'}</span>
                    {h.auth_valid === false && <span className="text-[var(--status-failed-ink)] text-xs">Auth failed</span>}
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-[var(--color-text-muted)] text-xs truncate max-w-64">{h.message}</span>
                    <span className="text-[var(--color-text-muted)] text-xs">{h.checked_at ? formatCompactDateTime(h.checked_at) : '—'}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* The probe → validate → roll-up stage flow, built from the statuses
          above: collapsed at the bottom of the page. */}
      <Disclosure title="Pipeline" defaultOpen={false}>
        <WorkflowTimeline
          title="Health workflow"
          subtitle="Probe providers, validate payloads, and roll up the tenant health picture"
          stages={workflow.stages}
          events={workflow.events}
          stageOrder={workflow.stageOrder}
          showInspector
        />
      </Disclosure>
    </div>
  );
}
