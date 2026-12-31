import { useState } from 'react'
import { Navigate } from 'react-router-dom'
import { SETTINGS_ROOT } from '@/components/layout/settingsNav'
import { Database, Loader2, Plus, RefreshCw, Trash2, AlertTriangle, CheckCircle2, XCircle } from 'lucide-react'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import { serverReason } from '@/services/apiErrors'
import { api } from '@/services/api'
import { useSeedStatus } from '@/hooks/useSeedStatus'
import { helpTopicParam } from '@/components/help/helpTopics'

const HELP_TOPIC = helpTopicParam('/settings/seed-data')

type SeedAction = 'load' | 'reset' | 'delete' | null

/**
 * Development builds only, like its card on the Settings page (UX redesign P2):
 * loading or deleting demo data is not an action for a production install. The
 * route stays (routes are never deleted); a production build sends it to
 * Settings.
 */
export default function SeedDataPage() {
  // A redirect, not a back control (that one belongs to AppLayout's bar).
  if (!import.meta.env.DEV) return <Navigate to={SETTINGS_ROOT} replace />
  return <SeedDataPageBody />
}

function SeedDataPageBody() {
  const { seeded, isLoading: loading, isError, refresh } = useSeedStatus()
  const [running, setRunning] = useState<SeedAction>(null)
  const [lastOutput, setLastOutput] = useState<string | null>(null)

  const handleAction = async (action: SeedAction) => {
    if (!action) return
    setRunning(action)
    setLastOutput(null)
    try {
      // The catch below reports a refusal, so the shared error toast stays out of it (it showed the reason twice).
      const quiet = { suppressToast: true }
      let res
      if (action === 'load') {
        res = await api.post('/api/v1/dev/seed', undefined, quiet)
      } else if (action === 'reset') {
        res = await api.post('/api/v1/dev/seed/reset', undefined, quiet)
      } else {
        res = await api.delete('/api/v1/dev/seed', quiet)
      }
      toast.success(res.data.message)
      setLastOutput(res.data.output || null)
      await refresh()
    } catch (err: unknown) {
      const detail = serverReason(err)
      toast.error(detail ?? 'Operation failed')
    } finally {
      setRunning(null)
    }
  }

  const actionLabel: Record<string, string> = {
    load: 'Loading seed data...',
    reset: 'Resetting seed data...',
    delete: 'Deleting seed data...',
  }

  // No form fields here (three actions and a status), so no second column (UX
  // redesign P5): only the max-w-2xl cap goes.
  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Seed data"
        subtitle="Manage demo data for the development environment"
        helpTopic={HELP_TOPIC}
      />

      {/* Dev environment warning */}
      <div className="flex items-start gap-3 rounded-lg border px-4 py-3"
        style={{ borderColor: 'var(--color-border)', background: 'color-mix(in srgb, var(--ui-warning) 8%, transparent)' }}>
        <AlertTriangle className="h-4 w-4 text-[var(--status-broken-ink)] mt-0.5 flex-shrink-0" />
        <div className="text-sm text-[var(--status-broken-ink)]">
          <p className="font-medium">Development environment only</p>
          <p className="text-[var(--status-broken-ink)]/70 mt-0.5">
            These controls are only available in the dev environment. Seed data includes demo users,
            projects, test runs, AI analysis, defects, and coverage snapshots.
          </p>
        </div>
      </div>

      {/* Status card */}
      <section className="card space-y-4">
        {/* W40 F-1: the panel title role; its `m-0` beats `space-y-*`'s zero-specificity margin, so `mb-*` keeps the gap. */}
        <h2 className={`${PANEL_TITLE_CLASS} mb-4 flex items-center gap-2`}>
          <Database className="h-4 w-4 text-[var(--color-text-muted)]" />
          Seed Data Status
        </h2>

        {loading ? (
          <div className="flex items-center gap-2 text-sm text-[var(--color-text-muted)]">
            <Loader2 className="h-4 w-4 animate-spin" />
            Checking status...
          </div>
        ) : isError ? (
          <div className="flex items-center gap-2 text-sm text-[var(--status-failed-ink)]">
            <XCircle className="h-4 w-4" />
            Unable to check seed status — API may be unavailable
          </div>
        ) : seeded ? (
          <div className="flex items-center gap-2 text-sm text-[var(--status-passed-ink)]">
            <CheckCircle2 className="h-4 w-4" />
            Seed data is loaded
          </div>
        ) : (
          <div className="flex items-center gap-2 text-sm text-[var(--color-text-muted)]">
            <XCircle className="h-4 w-4" />
            No seed data present
          </div>
        )}
      </section>

      {/* Actions card */}
      <section className="card space-y-4">
        <h2 className={`${PANEL_TITLE_CLASS} mb-4`}>
          Actions
        </h2>

        {running && (
          <div className="flex items-center gap-2 text-sm text-[var(--status-broken-ink)] bg-[var(--status-broken-bg)]/20 border border-[var(--status-broken-bd)]/30 rounded-lg px-4 py-3">
            <Loader2 className="h-4 w-4 animate-spin" />
            {actionLabel[running]}
            <span className="text-[var(--status-broken-ink)]/60 ml-1">This may take a minute.</span>
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          {/* Load */}
          <button
            className="btn-primary flex items-center justify-center gap-2 py-2.5"
            onClick={() => handleAction('load')}
            disabled={running !== null}
          >
            {running === 'load'
              ? <Loader2 className="h-4 w-4 animate-spin" />
              : <Plus className="h-4 w-4" />}
            Load Seed Data
          </button>

          {/* Reset */}
          <button
            className="flex items-center justify-center gap-2 py-2.5 px-4 rounded-lg text-sm font-medium transition-colors border"
            style={{
              borderColor: 'var(--color-border)',
              color: 'var(--color-text)',
              background: 'var(--color-bg-secondary)',
            }}
            onClick={() => handleAction('reset')}
            disabled={running !== null}
          >
            {running === 'reset'
              ? <Loader2 className="h-4 w-4 animate-spin" />
              : <RefreshCw className="h-4 w-4" />}
            Reset Seed Data
          </button>

          {/* Delete */}
          <button
            className="flex items-center justify-center gap-2 py-2.5 px-4 rounded-lg text-sm font-medium transition-colors border border-[var(--status-failed-bd)]/50 text-[var(--status-failed-ink)] hover:bg-[var(--status-failed-bg)]/20"
            onClick={() => handleAction('delete')}
            disabled={running !== null || seeded === false}
          >
            {running === 'delete'
              ? <Loader2 className="h-4 w-4 animate-spin" />
              : <Trash2 className="h-4 w-4" />}
            Delete Seed Data
          </button>
        </div>

        <div className="text-xs text-[var(--color-text-faint)] space-y-1">
          <p><strong>Load</strong> — Idempotent: skips if data already exists.</p>
          <p><strong>Reset</strong> — Wipes and regenerates all seed data from scratch.</p>
          <p><strong>Delete</strong> — Removes all seed data without re-seeding.</p>
        </div>
      </section>

      {/* Output log */}
      {lastOutput && (
        <section className="card space-y-3">
          <h2 className={`${PANEL_TITLE_CLASS} mb-3`}>
            Output
          </h2>
          <pre className="text-xs text-[var(--color-text-muted)] bg-[var(--color-bg-secondary)] rounded-lg p-4 overflow-x-auto max-h-64 whitespace-pre-wrap">
            {lastOutput}
          </pre>
        </section>
      )}
    </div>
  )
}
