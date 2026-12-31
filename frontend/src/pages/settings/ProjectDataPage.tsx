/**
 * Project Data Management — ADMIN-only destructive controls.
 *
 * Two reset modes:
 *   • runs  — drops every TestRun (+ cascaded test_cases, ai_analyses,
 *             clusters, agent pipeline rows). Keeps the project's
 *             test_suites / canonical_test_cases catalog so the next
 *             ingest can re-link.
 *   • full  — runs the ``runs`` deletes plus every project-scoped
 *             catalog/RAG/policy/baseline table. Returns the project
 *             to a green-field state.
 *
 * Two-step confirmation: clicking a button opens a typed confirmation that
 * requires typing the project name verbatim before the Delete button enables.
 * Matches the GitHub repo-delete UX. The backend re-validates the typed
 * name; the frontend gate is a forcing function against autopilot
 * clicks, not a security check.
 *
 * W27b PAN-06: the typed confirmation renders IN THE PAGE, inside the Danger
 * zone right under the row whose button opened it (it was a modal dialog),
 * one at a time; it keeps its field, its exact-match rule and `aria-disabled`.
 *
 * W24 ADM-05 (phase 1): two cards ABOVE the Danger zone — Export settings and
 * catalog (QA lead or ADMIN with the project) and Import as a new project
 * (ADMIN). The page reads the newest export / import and hands each card its
 * read's error; a QA lead sees the Export card only (no Import card, no
 * Danger-zone control, no imports read). The reset flow is unchanged.
 */
import { Fragment, useMemo, useState } from 'react'
import { AlertTriangle, Loader2, ShieldAlert, Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import EmptyState from '@/components/ui/EmptyState'
import InlineFormSection from '@/components/ui/inPage/InlineFormSection'
import { useInlineSlot, type InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useSlotCloser } from '@/hooks/useSlotCloser'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { usePermissions } from '@/hooks/usePermissions'
import { roleAtLeast } from '@/lib/roles'
import {
  projectsService,
  type ProjectResetMode,
  type ProjectResetResponse,
} from '@/services/projectsService'
import { helpTopicParam } from '@/components/help/helpTopics'
import { formatNumber } from '@/utils/formatters'
import { useMyImports, useProjectExports } from '@/hooks/useProjectDataJobs'
import ProjectExportCard from './ProjectExportCard'
import ProjectImportCard from './ProjectImportCard'
import { newestJob, PAGE_SUBTITLE, UI_SENTENCES } from './projectDataModel'
import { serverReason } from '@/services/apiErrors'

const HELP_TOPIC = helpTopicParam('/settings/project-data')

interface ModeSpec {
  mode: ProjectResetMode
  title: string
  buttonLabel: string
  blurb: string
  deletes: string[]
  keeps: string[]
}

const MODE_SPECS: ModeSpec[] = [
  {
    mode: 'runs',
    title: 'Delete test runs',
    buttonLabel: 'Delete test runs',
    blurb:
      'Drops every TestRun in this project. Cascades to test cases, analyses, failure clusters, and agent pipeline rows. The project’s suites and canonical test catalog are kept so the next ingest re-links cleanly.',
    deletes: [
      'test_runs',
      'test_cases (CASCADE)',
      'ai_analysis (CASCADE)',
      'failure_clusters (CASCADE)',
      'agent_pipeline_runs (CASCADE)',
      'release_decisions (CASCADE)',
      // W32: no comma and no lone lowercase word — the reset guard reads those as promised TABLE names.
      'MongoDB run documents (raw results; summaries; analysis payloads; decision reports)',
    ],
    keeps: [
      'test_suites and the canonical test catalog',
      'releases, policies, perf baselines',
      'managed test cases (RAG), test plans, strategies, knowledge sources',
    ],
  },
  {
    mode: 'full',
    title: 'Reset project to fresh state',
    buttonLabel: 'Wipe project data',
    blurb:
      'Runs the test-runs delete and then also wipes the project’s catalog, RAG-authored data, releases, policies, and baselines. The project, its members, API keys, and AI/SSO config survive — everything else is reset.',
    deletes: [
      'Everything in “Delete test runs”',
      'test_suites, canonical_test_cases',
      'suite_memberships, suite_membership_events',
      'change_request_settings, change_deliveries, change_requests, change_snapshots (CASCADE)',
      'bitbucket_integrations (Bitbucket connections and credentials)',
      'generation_batches (pull requests only), generation_change_evidence (including accepted cases)',
      'releases, release_gate_policies, perf_baselines',
      'flaky_quarantine_requests',
      'managed_test_cases, test_case_files (and the files themselves), test_case_folders, test_plans, test_strategies, test_baselines, requirements',
      'knowledge_sources (cascades to chunks + batches)',
    ],
    keeps: [
      'Project row + members + API keys',
      'AI configuration, SSO configuration',
      'Feature flag overrides for this project',
      'Test case fields, templates and shared steps',
    ],
  },
]

interface ConfirmModalProps {
  spec: ModeSpec
  projectId: string
  projectName: string
  onClose: () => void
  onSuccess: (resp: ProjectResetResponse) => void
  /** W27b: the Danger zone's slot (one typed confirmation at a time; typing marks it dirty). */
  slot?: InlineSlot
}

function ResetConfirmModal({ spec, projectId, projectName, onClose, onSuccess, slot }: ConfirmModalProps) {
  const [typed, setTyped] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const matches = typed === projectName

  async function handleConfirm() {
    if (!matches || submitting) return
    setSubmitting(true)
    try {
      const resp = await projectsService.reset(projectId, {
        mode: spec.mode,
        confirmation_name: typed,
      })
      onSuccess(resp)
    } catch (err: unknown) {
      const detail =
        serverReason(err) ??
        'Reset failed'
      toast.error(detail)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <InlineFormSection
      title={
        <span className="inline-flex items-center gap-2">
          <AlertTriangle className="h-5 w-5 text-[var(--status-failed-ink)]" aria-hidden="true" />
          {spec.title}
        </span>
      }
      titleId="project-data-confirm-title"
      onClose={onClose}
      canClose={!submitting}
      slot={slot}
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
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Deleting…
              </>
            ) : (
              <>
                <Trash2 className="h-3.5 w-3.5" /> {spec.buttonLabel}
              </>
            )}
          </button>
        </>
      }
    >
      <div className="max-w-2xl">
        <p className="text-sm text-[var(--color-text-secondary)]">{spec.blurb}</p>

        <div className="mt-4 rounded border border-[var(--status-failed-bd)]/40 bg-[var(--status-failed-bg)]/10 p-3 text-xs">
          <p className="font-semibold text-[var(--status-failed-ink)]">This will permanently delete:</p>
          <ul className="mt-1 ml-4 list-disc space-y-0.5 text-[var(--status-failed-ink)]/90">
            {spec.deletes.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <p className="mt-3 font-semibold text-[var(--status-passed-ink)]">Will be kept:</p>
          <ul className="mt-1 ml-4 list-disc space-y-0.5 text-[var(--status-passed-ink)]/90">
            {spec.keeps.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>

        <div className="mt-4">
          <label htmlFor="reset-confirm-input" className="block text-xs text-[var(--color-text-muted)]">
            Type <code className="rounded bg-[var(--color-bg-secondary)] px-1 py-0.5 font-mono text-[var(--color-text)]">{projectName}</code> to confirm.
          </label>
          <input
            id="reset-confirm-input"
            autoFocus
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            disabled={submitting}
            placeholder={projectName}
            className="mt-1 w-full max-w-md rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)]"
          />
        </div>
      </div>
    </InlineFormSection>
  )
}

export default function ProjectDataPage() {
  const project = useProjectStore((s) => s.activeProject)
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID
  const { isAdmin, canAccessManagement } = usePermissions()
  // W24: export = ADMIN, or QA lead on the instance and in the selected project (the routes' rule);
  // import = ADMIN. A role that could not be read leaves the answer to the server.
  const canSeePage = Boolean(isAdmin || canAccessManagement)
  const oneProject = Boolean(canSeePage && project && !isAllProjects)
  const { permissions, error: permissionsError } = useMyPermissions(project?.id, { enabled: oneProject && !isAdmin })
  const projectRole = permissions?.project_id === project?.id ? permissions?.project_role : undefined
  const leadsProject = Boolean(isAdmin || permissionsError || roleAtLeast(projectRole, 'QA_LEAD'))
  const canExport = oneProject && leadsProject
  const exportNeedsLead = oneProject && !leadsProject && projectRole !== undefined
  const canImport = Boolean(isAdmin)

  // W27b: one typed confirmation open in the Danger zone, under its row (the key is the mode).
  const slot = useInlineSlot<ProjectResetMode>()
  const closeConfirm = useSlotCloser(slot)
  const [lastResult, setLastResult] = useState<ProjectResetResponse | null>(null)

  const projectName = project?.name ?? ''
  const projectId = project?.id ?? ''
  // The newest export of the project and the caller's newest import (no read the role may not make).
  const exportsRead = useProjectExports(canExport ? projectId : null)
  const importsRead = useMyImports(canImport)

  const canReset = useMemo(
    () => Boolean(isAdmin && project && !isAllProjects),
    [isAdmin, project, isAllProjects],
  )

  if (!canSeePage) {
    return <EmptyState title={UI_SENTENCES.below_qa_lead_title} description={UI_SENTENCES.below_qa_lead_body} />
  }

  // No form fields here (two actions behind a typed confirmation), so no
  // second column (UX redesign P5): only the max-w-3xl cap goes.
  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Project data"
        subtitle={PAGE_SUBTITLE}
        helpTopic={HELP_TOPIC}
      />

      {/* Context card */}
      <section className="card space-y-2">
        {/* W40 F-1: the panel title role. Its `m-0` beats `space-y-2`'s zero-specificity margin, so `mb-2` keeps the gap. */}
        <h2 className={`${PANEL_TITLE_CLASS} mb-2 flex items-center gap-2`}>
          <ShieldAlert className="h-4 w-4 text-[var(--color-text-muted)]" />
          Active project
        </h2>
        {project && !isAllProjects ? (
          <div className="text-sm">
            <div className="text-[var(--color-text)]">{project.name}</div>
            <div className="font-mono text-xs text-[var(--color-text-muted)]">{project.id}</div>
          </div>
        ) : (
          <div className="rounded border border-[var(--status-broken-bd)]/40 bg-[var(--status-broken-bg)]/10 px-3 py-2 text-sm text-[var(--status-broken-ink)]">
            Select a specific project from the picker — reset is per-project and not available in
            All-Projects mode.
          </div>
        )}
      </section>

      {/* Last result */}
      {lastResult && (
        <section className="card border-[var(--status-passed-bd)]/40 bg-[var(--status-passed-bg)]/10">
          {/* W40 F-1: the panel title role; the status colour stays (`!` over the role's neutral text). */}
          <h2 className={`${PANEL_TITLE_CLASS} !text-[var(--status-passed-ink)]`}>
            Reset complete ({lastResult.mode})
          </h2>
          <ul className="mt-2 ml-4 list-disc space-y-0.5 text-xs text-[var(--status-passed-ink)]/90">
            {Object.entries(lastResult.deleted).map(([table, count]) => (
              <li key={table}>
                <span className="font-mono">{table}</span>: {formatNumber(count)} row
                {count === 1 ? '' : 's'} deleted
              </li>
            ))}
            {/* W32 (W23d F-7): the run-scoped MongoDB documents; absent / null = not measured, never zeros. */}
            {lastResult.documents === null || lastResult.documents === undefined ? (
              <li data-reset-documents="unmeasured">Stored run documents: not measured</li>
            ) : (
              Object.entries(lastResult.documents)
                .filter(([, n]) => n > 0)
                .map(([collection, n]) => (
                  <li key={`documents-${collection}`} data-reset-documents={collection}>
                    <span className="font-mono">{collection}</span>: {formatNumber(n)} document{n === 1 ? '' : 's'} deleted
                  </li>
                ))
            )}
          </ul>
        </section>
      )}

      {exportNeedsLead && (
        <p className="m-0 text-sm text-[var(--color-text-muted)]">{UI_SENTENCES.export_needs_project_lead}</p>
      )}

      {/* W24: Export (QA lead of the project / ADMIN) and Import (ADMIN), above the Danger zone. */}
      {(canExport || canImport) && (
        <div className="flex flex-col gap-4" data-project-transfer="">
          {canExport && (
            <ProjectExportCard
              key={projectId}
              loadError={exportsRead.error}
              projectId={projectId}
              latest={newestJob(exportsRead.data)}
              onChanged={exportsRead.mutate}
            />
          )}
          {canImport && (
            <ProjectImportCard
              loadError={importsRead.error}
              latest={newestJob(importsRead.data)}
              onChanged={importsRead.mutate}
            />
          )}
        </div>
      )}

      {/* Danger zone (ADMIN) */}
      {isAdmin && (
        <section
          className="card space-y-4 border-[var(--status-failed-bd)]/40"
          aria-labelledby="danger-zone-heading"
        >
          {/* W40 F-1: the panel title role on the h2; it inherits the header's status colour (the icon's too). */}
          <header className="flex items-center gap-2 text-[var(--status-failed-ink)]">
            <AlertTriangle className="h-4 w-4" />
            <h2 id="danger-zone-heading" className={`${PANEL_TITLE_CLASS} !text-inherit`}>Danger zone</h2>
          </header>
          <p className="text-xs text-[var(--color-text-muted)]">
            These actions cannot be undone. A typed-name confirmation guards every reset; the backend
            re-validates and writes a settings_audit_log entry for every successful run.
          </p>

          <div className="divide-y divide-[var(--color-border)] rounded border border-[var(--status-failed-bd)]/30">
            {MODE_SPECS.map((spec) => (
              <Fragment key={spec.mode}>
              <div className="flex items-start justify-between gap-4 p-4">
                <div className="min-w-0">
                  <h3 className="text-sm font-medium text-[var(--color-text)]">{spec.title}</h3>
                  <p className="mt-0.5 text-xs text-[var(--color-text-muted)]">{spec.blurb}</p>
                </div>
                <button
                  type="button"
                  onClick={() => slot.open(spec.mode)}
                  disabled={!canReset}
                  className="inline-flex flex-shrink-0 items-center gap-1.5 rounded border border-[var(--status-failed-bd)]/60 bg-[var(--status-failed-bg)]/30 px-3 py-1.5 text-xs font-medium text-[var(--status-failed-ink)] hover:bg-[var(--status-failed-bg)]/60 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Trash2 className="h-3.5 w-3.5" /> {spec.buttonLabel}
                </button>
              </div>
              {/* W27b: the typed confirmation, right under the row whose button opened it. */}
              {slot.openKey === spec.mode && project && !isAllProjects && (
                <div data-in-page-row="" className="p-4">
                  <ResetConfirmModal
                    spec={spec}
                    projectId={projectId}
                    projectName={projectName}
                    slot={slot}
                    onClose={() => closeConfirm(spec.mode)}
                    onSuccess={(resp) => {
                      setLastResult(resp)
                      closeConfirm(spec.mode)
                      toast.success(
                        `Reset complete: ${Object.values(resp.deleted).reduce((a, b) => a + b, 0)} rows deleted`,
                      )
                    }}
                  />
                </div>
              )}
              </Fragment>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
