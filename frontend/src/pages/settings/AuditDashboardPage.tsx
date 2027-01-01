import { useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { clsx } from 'clsx';
import PageHeader from '@/components/ui/PageHeader';
import WorkflowTimeline from '@/components/workflow/WorkflowTimeline';
import Disclosure from '@/components/ui/Disclosure';
import { buildAuditWorkflow } from '@/components/workflow/workflowPresets';
import { exportAuditCSV } from '../../services/auditDashboardService';
import {
  useAuditCategories,
  useAuditEvents,
  useProjectObservability,
} from '@/hooks/useAuditDashboard';
import { useProjectStore, ALL_PROJECTS_ID } from '../../store/projectStore';
import { snapToAllowed, useTimeWindowStore } from '../../store/timeWindowStore';
import { formatCompactDateTime } from '@/utils/formatters'
import { helpTopicParam } from '@/components/help/helpTopics'
import { usePermissions } from '@/hooks/usePermissions'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import RoleInProjectNote from '@/components/ui/RoleInProjectNote'
import AuditIntegrityCard from './AuditIntegrityCard'
import AuditProtectionCard from './AuditProtectionCard'
import { auditRowNote } from './auditDashboardModel'

const HELP_TOPIC = helpTopicParam('/settings/audit')

/**
 * The dropdown's windows. Audit starts at a week, offers 14d like every
 * windowed page (WIN-01), and participates in the shared preference so the
 * user doesn't keep flipping the window every time they navigate.
 */
const AUDIT_OPTIONS = [7, 14, 30, 90] as const;

type Tab = 'events' | 'observability';

const SOURCE_COLORS: Record<string, string> = {
  access: 'bg-[var(--color-bg-secondary)]/60 text-[var(--color-text)]',
  settings: 'bg-[var(--status-flaky-bg)]/40 text-[var(--status-flaky-ink)]',
  test_management: 'bg-[var(--color-accent-muted)]/40 text-[var(--color-accent-ink)]',
  identity: 'bg-[var(--status-skipped-bg)]/40 text-[var(--status-skipped-ink)]',
  report: 'bg-[var(--status-passed-bg)]/40 text-[var(--status-passed-ink)]',
  notification: 'bg-[var(--color-bg-card)] text-[var(--color-text-secondary)]',
  release: 'bg-[var(--status-failed-bg)]/40 text-[var(--status-failed-ink)]',
};

export default function AuditDashboardPage() {
  const [tab, setTab] = useState<Tab>('events');
  // The page is QA lead; the CSV export is ADMIN on the API
  // (`GET /audit-dashboard/export`), so a QA lead's click answered 403.
  const { isAdmin } = usePermissions();
  const canExport = isAdmin;
  const activeProjectId = useProjectStore(s => s.activeProjectId);
  const projectId: string | undefined = activeProjectId === ALL_PROJECTS_ID ? undefined : (activeProjectId ?? undefined);

  // With a project picked both reads are its QA leads'; All Projects answers with the projects the reader leads.
  const { holds: leadsHere, waiting, lowerHere } = useRoleInProject('QA_LEAD', projectId);

  // Events tab
  const [selectedCategory, setSelectedCategory] = useState('');
  // Global shared time window, snapped to AUDIT_OPTIONS.
  const storedDays = useTimeWindowStore(s => s.days);
  const setStoredDays = useTimeWindowStore(s => s.setDays);
  const days = snapToAllowed(storedDays, AUDIT_OPTIONS);
  const setDays = setStoredDays;

  // Data fetches are SWR hooks — each owns its loading/data/error state and
  // re-fetches when its keyed params (project, category, day window) change,
  // so the page no longer drives state from a tab-keyed load-on-mount effect.
  const { categories } = useAuditCategories();
  const { events, total, isLoading } = useAuditEvents(
    { projectId, category: selectedCategory, days },
    tab === 'events' && leadsHere,
  );
  const loading = isLoading || waiting;
  const { observability: obs } = useProjectObservability(projectId, tab === 'observability' && leadsHere);

  const workflow = useMemo(
    () => buildAuditWorkflow(obs, events),
    [obs, events],
  );

  const handleExport = async () => {
    try {
      await exportAuditCSV({ project_id: projectId, category: selectedCategory || undefined, days });
      toast.success('Audit export downloaded');
    } catch { toast.error('Export failed'); }
  };

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Audit dashboard"
        subtitle="Unified view of security actions, configuration changes, and tenant metrics."
        helpTopic={HELP_TOPIC}
        actions={
          <button
            onClick={handleExport}
            disabled={!canExport}
            title={canExport ? undefined : 'Admin role required'}
            className="px-4 py-2 bg-[var(--color-bg-card)] text-[var(--color-text)] rounded-lg hover:bg-[var(--color-bg-hover)] text-sm disabled:opacity-50 disabled:cursor-not-allowed"
          >
            Export CSV
          </button>
        }
      />

      {/* TM-4 A6, A4: what the database enforces for the records below, and whether they still match their
          checkpoints, whichever project is picked. */}
      {isAdmin && <AuditProtectionCard />}
      {isAdmin && <AuditIntegrityCard />}

      <div className="flex gap-1 border-b border-[var(--color-border)]">
        {([
          { key: 'events' as Tab, label: 'Audit Events' },
          { key: 'observability' as Tab, label: 'Project Observability' },
        ]).map(t => (
          <button key={t.key} onClick={() => setTab(t.key)}
            className={clsx('px-4 py-2 text-sm font-medium rounded-t-lg', tab === t.key ? 'bg-[var(--color-bg-secondary)] text-[var(--color-text)] border-b-2 border-[var(--color-border)]' : 'text-[var(--color-text-muted)] hover:text-[var(--color-text)]')}>
            {t.label}
          </button>
        ))}
      </div>

      {lowerHere && (
        <RoleInProjectNote what={tab === 'events' ? 'The audit events of a project are' : 'The metrics of a project are'} />
      )}

      {/* Events Tab */}
      {tab === 'events' && !lowerHere && (
        <div className="space-y-4">
          <div className="flex gap-2 items-center flex-wrap">
            <select value={selectedCategory} onChange={e => setSelectedCategory(e.target.value)}
              className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm">
              <option value="">All categories</option>
              {categories.map(c => <option key={c.key} value={c.key}>{c.key} — {c.description}</option>)}
            </select>
            <select value={days} onChange={e => setDays(parseInt(e.target.value))}
              className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm">
              {AUDIT_OPTIONS.map(n => <option key={n} value={n}>Last {n} days</option>)}
            </select>
            <span className="text-xs text-[var(--color-text-muted)]">{total} events</span>
          </div>

          {loading ? <div className="text-[var(--color-text-muted)] text-center py-8">Loading…</div> : (
            <div className="space-y-1">
              {events.length === 0 && <div className="text-center py-8 text-[var(--color-text-muted)]">No audit events found for this filter.</div>}
              {events.map((ev, i) => {
                // W25a HYG-06 (a): a live session's one `ws_session` row says what it holds, in words.
                const note = auditRowNote(ev);
                return (
                <div key={i} className="bg-[var(--color-bg-secondary)] rounded px-3 py-2 flex justify-between items-center gap-3 text-sm">
                  <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5">
                    <span className={clsx('px-2 py-0.5 rounded text-2xs font-medium', SOURCE_COLORS[ev.source] || 'bg-[var(--color-bg-card)] text-[var(--color-text-muted)]')}>
                      {ev.source}
                    </span>
                    <span className="text-[var(--color-text-secondary)] font-mono text-xs">{ev.action}</span>
                    {ev.actor_name && <span className="text-[var(--color-text-muted)] text-xs">by {ev.actor_name}</span>}
                    {note && <span data-audit-note="" className="text-[var(--color-text-muted)] text-xs">{note}</span>}
                  </div>
                  <span className="shrink-0 text-[var(--color-text-muted)] text-xs">{ev.created_at ? formatCompactDateTime(ev.created_at) : '—'}</span>
                </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Observability Tab */}
      {tab === 'observability' && !lowerHere && (
        <div className="space-y-4">
          {!projectId ? (
            <div className="text-center py-8 text-[var(--color-text-muted)]">Select a project to view tenant-scoped observability metrics.</div>
          ) : obs ? (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--color-text)]">{obs.total_runs}</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Runs ({obs.period_days}d)</div>
              </div>
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--status-passed-ink)]">{obs.avg_pass_rate?.toFixed(1) ?? 'N/A'}%</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Avg Pass Rate</div>
              </div>
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--status-failed-ink)]">{obs.failed_runs}</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Failed Runs</div>
              </div>
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--status-flaky-ink)]">{obs.ai_analyses_count}</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Analyses</div>
              </div>
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--status-broken-ink)]">{obs.release_decisions_count}</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Release Decisions</div>
              </div>
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--color-accent-ink)]">{obs.total_tests}</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Total Tests</div>
              </div>
              <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                <div className="text-2xl font-bold text-[var(--color-text-secondary)]">{obs.audit_events_count}</div>
                <div className="text-xs text-[var(--color-text-muted)] mt-1">Audit Events</div>
              </div>
            </div>
          ) : (
            <div className="text-[var(--color-text-muted)] text-center py-8">Loading…</div>
          )}
        </div>
      )}

      {/* The audit stage flow, built from the events and metrics above:
          collapsed at the bottom of the page. The feed lists the newest audit
          rows at their own recorded times (HON-06). */}
      <Disclosure title="Pipeline" defaultOpen={false}>
        <WorkflowTimeline
          title="Tenant audit flow"
          subtitle="Access events, configuration changes, quality rollups, and scoped exports"
          stages={workflow.stages}
          events={workflow.events}
          stageOrder={workflow.stageOrder}
          showInspector
          showEventFeed
        />
      </Disclosure>
    </div>
  );
}
