import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import useSWR from 'swr'
import {
  AlertTriangle, CheckCircle, Circle, FlaskConical, GitBranch, Brain, Key, Radio, RefreshCw, SkipForward, RotateCcw,
} from 'lucide-react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import EmptyState from '@/components/ui/EmptyState'
import DataUnavailable from '@/components/ui/DataUnavailable'
import CliUploadPanel from '@/components/onboarding/CliUploadPanel'
import { CLI_UPLOAD_PANEL_ID } from '@/components/onboarding/cliUploadCommands'
import type { Project } from '@/types/projects'
import { onboardingService, type OnboardingStep } from '@/services/onboardingService'
import { useProjectStore, ALL_PROJECTS_ID } from '@/store/projectStore'
import { useOnboardingStatus } from '@/hooks/useOnboardingStatus'
import WorkflowTimeline from '@/components/workflow/WorkflowTimeline'
import Disclosure from '@/components/ui/Disclosure'
import { buildOnboardingWorkflow } from '@/components/workflow/workflowPresets'
import { formatDay } from '@/utils/formatters'
import { usePermissions } from '@/hooks/usePermissions'

const STEP_ICONS: Record<string, React.ElementType> = {
  create_project: FlaskConical,
  upload_run: GitBranch,
  connect_jira: Key,
  connect_telemetry: Radio,
  view_intelligence: Brain,
}

const STEP_LINKS: Record<string, string> = {
  create_project: '/projects',
  upload_run: '/runs',
  connect_jira: '/settings/integrations',
  connect_telemetry: '/settings/integrations',
  view_intelligence: '/runs',
}

function StepCard({
  step,
  onSkip,
  onRestore,
  canSkip = true,
  canConfigureIntegrations = false,
}: {
  step: OnboardingStep
  onSkip: () => void
  onRestore: () => void
  canSkip?: boolean
  canConfigureIntegrations?: boolean
}) {
  const navigate = useNavigate()
  const Icon = STEP_ICONS[step.key] ?? Circle
  const isDone = step.status === 'completed'
  const isSkipped = step.status === 'skipped'
  const needsLead = ['connect_jira', 'connect_telemetry'].includes(step.key) && !canConfigureIntegrations

  return (
    <div className={clsx(
      'card flex items-center gap-4 transition-all',
      isDone && 'border-[var(--status-passed-bd)]/40 bg-[var(--status-passed-bg)]/10',
    )}>
      <div className={clsx(
        'p-2.5 rounded-xl shrink-0',
        isDone ? 'bg-[var(--status-passed-bg)]/20' : 'bg-[var(--color-bg-secondary)]',
        isSkipped && 'opacity-50',
      )}>
        {isDone
          ? <CheckCircle className="h-5 w-5 text-[var(--status-passed-ink)]" />
          : <Icon className="h-5 w-5 text-[var(--color-text-muted)]" />}
      </div>
      <div className={clsx('flex-1 min-w-0', isSkipped && 'opacity-50')}>
        <p className={clsx('font-medium', isDone ? 'text-[var(--status-passed-ink)]' : 'text-[var(--color-text)]')}>{step.label}</p>
        <p className="text-xs text-[var(--color-text-muted)] mt-0.5">{step.description}</p>
        {needsLead && (
          <p className="text-xs text-[var(--color-text-muted)] mt-1">
            A QA Lead or Administrator must configure this integration. Ask your project lead to complete this step.
          </p>
        )}
        {step.completed_at && (
          <p className="text-2xs text-[var(--color-text-faint)] mt-1">
            Completed {formatDay(step.completed_at)}
          </p>
        )}
      </div>
      {!isDone && !isSkipped && !needsLead && (
        <div className="flex items-center gap-2 shrink-0">
          <button
            onClick={() => navigate(STEP_LINKS[step.key] ?? '/overview')}
            className="btn-primary btn-sm"
          >
            Set Up
          </button>
          {canSkip && (
            <button
              onClick={onSkip}
              className="p-1.5 text-[var(--color-text-faint)] hover:text-[var(--color-text-muted)] transition-colors"
              title="Skip this step"
            >
              <SkipForward className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}
      {isDone && !isSkipped && !needsLead && (
        <button
          onClick={() => navigate(STEP_LINKS[step.key] ?? '/overview')}
          className="text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text-secondary)] transition-colors shrink-0"
        >
          View →
        </button>
      )}
      {isSkipped && canSkip && (
        <button
          onClick={onRestore}
          className="flex items-center gap-1.5 px-3 py-1.5 text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors shrink-0"
          title="Restore this skipped step"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          Restore
        </button>
      )}
    </div>
  )
}

/** Who may create a project: `POST /api/v1/projects` takes it from a QA lead or an administrator. */
const CREATE_PROJECT_ROLES = 'Only a QA lead or an administrator can create a project.'

/**
 * No project at all: the checklist's first step, on its own (issue 987). The
 * other steps are a project's, so they are named, not drawn at 0%.
 */
function CreateProjectStep({ canCreate }: { canCreate: boolean }) {
  const navigate = useNavigate()
  return (
    <div className="space-y-3" data-testid="onboarding-no-project">
      <div className="card flex items-center gap-4">
        <div className="p-2.5 rounded-xl shrink-0 bg-[var(--color-bg-secondary)]">
          <FlaskConical className="h-5 w-5 text-[var(--color-text-muted)]" />
        </div>
        <div className="flex-1 min-w-0">
          <h2 className="font-medium text-[var(--color-text)]">Step 1: Create a project</h2>
          <span className="block text-xs text-[var(--color-text-muted)] mt-0.5">
            You are in no project yet. Runs, failures and defects each belong to one project.
          </span>
          {!canCreate && (
            <span className="block text-xs text-[var(--color-text-muted)] mt-1">
              {CREATE_PROJECT_ROLES} Ask one of them to create a project and add you to it.
            </span>
          )}
        </div>
        {canCreate && (
          <button onClick={() => navigate('/projects')} className="btn-primary btn-sm shrink-0">
            Create a project
          </button>
        )}
      </div>
      <p className="text-xs text-[var(--color-text-muted)]">
        The next steps appear here once a project exists: upload test results, connect Jira and telemetry, and open
        a run's analysis.
      </p>
    </div>
  )
}

/**
 * All Projects, with several to choose from: the picker stands where the
 * checklist would (issue 987; the page used to draw "Setup Progress 0%" over
 * no steps here). Choosing one selects it for the whole app, exactly as the
 * project picker in the top bar does.
 */
function ProjectChoice({
  projects,
  selectedId,
  canCreate,
  onChoose,
}: {
  projects: readonly Project[]
  /** The project selected now, when the reader came here from its checklist. */
  selectedId: string | null
  canCreate: boolean
  onChoose: (project: Project) => void
}) {
  const navigate = useNavigate()
  return (
    <section className="card" aria-labelledby="onboarding-choose-title" data-testid="onboarding-project-choice">
      <h2 id="onboarding-choose-title" className="text-base font-semibold text-[var(--color-text)]">
        Choose a project to see its setup steps
      </h2>
      <span className="block text-sm text-[var(--color-text-muted)] mt-1">
        Each project has its own checklist. Choosing one here also selects it in the project picker at the top.
      </span>
      <div className="mt-4 flex flex-wrap gap-2 max-h-64 overflow-y-auto">
        {projects.map((project) => (
          <button key={project.id} type="button" onClick={() => onChoose(project)} className="btn-secondary btn-sm">
            {project.name}
            {project.id === selectedId && <span className="text-[var(--color-text-muted)]"> (selected now)</span>}
          </button>
        ))}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm text-[var(--color-text-muted)]">
        {canCreate ? (
          <>
            <span>Starting something new?</span>
            <button type="button" onClick={() => navigate('/projects')} className="btn-ghost btn-sm">
              Create a project
            </button>
          </>
        ) : (
          <span>{CREATE_PROJECT_ROLES}</span>
        )}
      </div>
    </section>
  )
}

export default function OnboardingPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const activeProject = useProjectStore(s => s.activeProject)
  const listedProjects = useProjectStore(s => s.projects)
  const setActiveProject = useProjectStore(s => s.setActiveProject)
  const refreshProjects = useProjectStore(s => s.refreshProjects)
  // Skip and Restore change the whole team's checklist: the server takes them
  // from a QA lead only (S-D-7), so lower roles get no button that would fail.
  // Creating a project has the same floor (`POST /api/v1/projects`).
  const { isQaLead, canViewSettings } = usePermissions()
  const selectedId = activeProjectId && activeProjectId !== ALL_PROJECTS_ID ? activeProjectId : null
  /** The reader asked for the list of projects again ("Choose another project"). */
  const [choosing, setChoosing] = useState(false)

  // Issue 987: with All Projects selected (the default) the page read no
  // status and drew "Setup Progress 0%" over no steps. It now asks which
  // projects this person has: none -> the first step, one -> that project's
  // checklist, several -> a picker. Read through the store, so the top bar's
  // own read of the list is shared, not repeated.
  const projectsRead = useSWR<Project[]>(
    selectedId ? null : 'getting-started-projects',
    () => refreshProjects(),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  )
  const projects = projectsRead.data ?? listedProjects ?? []
  const onlyProject = !selectedId && projectsRead.data?.length === 1 ? projectsRead.data[0] : null
  const project: { id: string; name: string } | null = selectedId
    ? { id: selectedId, name: activeProject?.name ?? projects.find(p => p.id === selectedId)?.name ?? 'this project' }
    : onlyProject
  const showChoice = choosing || (!selectedId && !onlyProject)
  const projectId = showChoice ? null : project?.id ?? null
  const { status, error: statusError, isLoading: loading, mutate } = useOnboardingStatus(projectId)
  const workflow = buildOnboardingWorkflow(status)

  // `/getting-started#upload-from-the-cli` (the Home first-run card) lands on the panel.
  const listLoading = !selectedId && projectsRead.isLoading
  const panelDrawn = !listLoading && !loading
  useEffect(() => {
    if (!panelDrawn || location.hash !== `#${CLI_UPLOAD_PANEL_ID}`) return
    document.getElementById(CLI_UPLOAD_PANEL_ID)?.scrollIntoView?.({ block: 'start' })
  }, [panelDrawn, location.hash])

  if (listLoading) return <div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>

  if (!selectedId && !projectsRead.data) {
    return (
      <div className="space-y-6">
        <PageHeader title="Getting started" subtitle="Set up your project" />
        <DataUnavailable error={projectsRead.error} onRetry={() => void projectsRead.mutate()} testId="onboarding-projects-unavailable" />
      </div>
    )
  }

  if (!selectedId && projects.length === 0) {
    return (
      <div className="space-y-6">
        <PageHeader title="Getting started" subtitle="Start by creating a project" />
        <CreateProjectStep canCreate={isQaLead} />
      </div>
    )
  }

  if (showChoice) {
    return (
      <div className="space-y-6">
        <PageHeader title="Getting started" subtitle="Choose a project to see its setup steps" />
        <ProjectChoice
          projects={projects}
          selectedId={selectedId}
          canCreate={isQaLead}
          onChoose={(chosen) => {
            setActiveProject(chosen)
            setChoosing(false)
          }}
        />
        <CliUploadPanel />
      </div>
    )
  }

  if (loading) return <div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>

  const steps = status?.steps ?? []
  const progressPct = status?.progress_pct ?? 0
  // progress_pct is the share of the steps NOT skipped that are done
  // (onboarding_service._summarise, D-127), so it reads 100% once every open
  // step is done. The breakdown line says how many were done and how many only
  // skipped, derived from the step statuses (an older server counted skips as done).
  const doneCount = steps.filter(s => s.status === 'completed').length
  const skippedCount = steps.filter(s => s.status === 'skipped').length
  const totalCount = status?.total_count ?? steps.length

  async function handleSkip(stepKey: string) {
    if (!projectId) return
    try {
      const updated = await onboardingService.skipStep(projectId, stepKey)
      mutate(updated, { revalidate: false })
    } catch {
      toast.error('Failed to skip step')
    }
  }

  async function handleRestore(stepKey: string) {
    if (!projectId) return
    try {
      const updated = await onboardingService.restoreStep(projectId, stepKey)
      mutate(updated, { revalidate: false })
    } catch {
      toast.error('Failed to restore step')
    }
  }

  const projectLine = (
    <div className="flex flex-wrap items-center justify-between gap-3" data-testid="onboarding-project-line">
      <span className="text-sm text-[var(--color-text-secondary)]">
        Setup steps for <strong className="font-semibold text-[var(--color-text)]">{project?.name}</strong>
        {onlyProject ? ' (your only project)' : ''}
      </span>
      {projects.length > 1 && (
        <button type="button" onClick={() => setChoosing(true)} className="btn-ghost btn-sm">
          Choose another project
        </button>
      )}
    </div>
  )

  // A checklist with no steps is a failed read, never "0%": the request failed,
  // or the server answered its own error with an empty list (routers/onboarding.py).
  if (steps.length === 0) {
    return (
      <div className="space-y-6">
        <PageHeader title="Getting started" subtitle="Complete these steps to set up your project" />
        {projectLine}
        {statusError ? (
          <DataUnavailable error={statusError} onRetry={() => void mutate()} testId="onboarding-steps-unavailable" />
        ) : (
          <EmptyState
            role="alert"
            testId="onboarding-steps-unavailable"
            tone="warning"
            icon={<AlertTriangle className="h-6 w-6" />}
            title="The setup steps could not be loaded"
            description={`The server returned no checklist for ${project?.name ?? 'this project'}. Retry in a moment.`}
            action={
              <button type="button" onClick={() => void mutate()} className="btn-secondary btn-sm inline-flex items-center gap-1.5">
                <RefreshCw className="h-3.5 w-3.5" /> Retry
              </button>
            }
          />
        )}
        <CliUploadPanel projectName={project?.name} />
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Getting started"
        subtitle="Complete these steps to set up your project"
      />

      {projectLine}

      {/* Progress bar */}
      <div className="card">
        <div className="flex items-center justify-between mb-2">
          <span className="text-sm text-[var(--color-text-secondary)] font-medium">Setup Progress</span>
          <span className="text-sm font-bold text-[var(--color-text)]">{progressPct}%</span>
        </div>
        {/*
          role=progressbar makes the setup bar an actual progress indicator for
          assistive tech instead of an anonymous styled div. aria-valuenow tracks
          the visible fill (progressPct), and aria-valuetext carries the same
          done-vs-skipped nuance the sighted breakdown line below shows — the
          bar reads 100% once every step not skipped is done, and a
          screen-reader user deserves that distinction too, not a bare "100%".
        */}
        <div
          className="w-full h-2 bg-[var(--color-bg-secondary)] rounded-full overflow-hidden"
          role="progressbar"
          aria-label="Setup progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={progressPct}
          aria-valuetext={
            totalCount > 0
              ? `${progressPct}% — ${doneCount} of ${totalCount} ${totalCount === 1 ? 'step' : 'steps'} completed` +
                (skippedCount > 0 ? `, ${skippedCount} skipped` : '')
              : `${progressPct}%`
          }
        >
          <div
            className={clsx(
              'h-full rounded-full transition-all duration-500',
              progressPct === 100 ? 'bg-[var(--status-passed-bg)]' : 'bg-[var(--color-bg-hover)]',
            )}
            style={{ width: `${progressPct}%` }}
          />
        </div>
        {totalCount > 0 && (
          <p className="text-xs text-[var(--color-text-muted)] mt-2">
            <span className="font-medium text-[var(--color-text-secondary)]">
              {doneCount} of {totalCount}
            </span>{' '}
            {totalCount === 1 ? 'step' : 'steps'} completed
            {skippedCount > 0 && (
              <span className="text-[var(--color-text-faint)]">
                {' · '}{skippedCount} skipped
              </span>
            )}
          </p>
        )}
        {status?.is_complete && (
          <p className="text-xs text-[var(--status-passed-ink)] mt-2">
            Setup complete — you're ready to use all features.
          </p>
        )}
      </div>

      {/* Steps */}
      <div className="space-y-3">
        {steps.map(step => (
          <StepCard
            key={step.key}
            step={step}
            canSkip={!!projectId && isQaLead}
            canConfigureIntegrations={canViewSettings}
            onSkip={() => handleSkip(step.key)}
            onRestore={() => handleRestore(step.key)}
          />
        ))}
      </div>

      {/* Done CTA */}
      {status?.is_complete && (
        <div className="flex justify-center pt-4">
          <button
            onClick={() => navigate('/runs')}
            className="btn-primary flex items-center gap-2 text-sm"
          >
            <GitBranch className="h-4 w-4" />
            Go to Runs
          </button>
        </div>
      )}

      <CliUploadPanel projectName={project?.name} />

      {/* The same steps as a stage flow: collapsed at the bottom of the page. */}
      <Disclosure title="Pipeline" defaultOpen={false}>
        <WorkflowTimeline
          title="Activation workflow"
          subtitle="Create a project, connect data, and open a run's analysis"
          stages={workflow.stages}
          events={workflow.events}
          stageOrder={workflow.stageOrder}
          showInspector
        />
      </Disclosure>
    </div>
  )
}
