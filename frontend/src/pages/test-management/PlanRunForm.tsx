/**
 * The form of a test plan run (TM-5): a new run of a plan, or an open run's
 * name, release, build and environment. Every field is optional on a new run:
 * its name is its number. With several environments, one run is started for
 * each. A refusal is shown here in the server's sentence.
 */
import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import useSWR from 'swr'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useReleases } from '@/hooks/useReleases'
import { refreshPlanRuns, useTestEnvironments } from '@/hooks/useTestManagement'
import { releasesService } from '@/services/releasesService'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import type { TestEnvironment, TestPlanRun, TestPlanRunDetail, TestPlanRunFields, TestPlanRunStart } from '@/types/test-management'
import { ENVIRONMENTS_PER_START, NEW_RUN_TEXT, environmentType, environmentsChosenText, leftText, startedText } from './planRunsModel'
import { ModalWrap } from './tmUi'

const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'

/** The environments a new run is started on: any number of them, up to the most one start takes. */
function EnvironmentChoices({ environments, chosen, onChange }: { environments: TestEnvironment[]; chosen: string[]; onChange: (ids: string[]) => void }) {
  const full = chosen.length >= ENVIRONMENTS_PER_START
  return (
    <fieldset className="m-0 border-0 p-0" data-plan-run-environments="">
      <legend className={LABEL}>Environments (optional)</legend>
      <div className="grid max-h-44 grid-cols-3 gap-x-4 gap-y-1.5 overflow-y-auto rounded-md border border-[var(--color-border)] p-3">
        {environments.map((one) => {
          const on = chosen.includes(one.id)
          return (
            <label key={one.id} className="flex min-w-0 items-start gap-2 text-sm text-[var(--color-text)]">
              <input
                type="checkbox" className="mt-[3.5px] shrink-0" checked={on} disabled={!on && full}
                onChange={() => onChange(on ? chosen.filter((id) => id !== one.id) : [...chosen, one.id])}
              />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                {one.name} <span className="text-xs text-[var(--color-text-muted)]">{environmentType(one.type)}</span>
              </span>
            </label>
          )
        })}
      </div>
      <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)]" data-plan-run-environments-said="">{environmentsChosenText(chosen.length)}</p>
    </fieldset>
  )
}

interface PlanRunFormProps {
  projectId: string
  planId: string
  /** The run to change; none: a new one. */
  run?: TestPlanRun
  /** For a new run: the plan's newest run, which stops being the one the plan shows. */
  before?: TestPlanRun | null
  onClose: () => void
  /** The saved run; how many were started, for a new one. */
  onSaved: (run: TestPlanRunDetail, started?: number) => void
}

export default function PlanRunForm({ projectId, planId, run, before = null, onClose, onSaved }: PlanRunFormProps) {
  const id = useId()
  const [name, setName] = useState(run?.name ?? '')
  const [releaseId, setReleaseId] = useState(run?.release_id ?? '')
  const [build, setBuild] = useState(run?.build ?? '')
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [environmentId, setEnvironmentId] = useState(run?.environment_id ?? '')
  const [environmentIds, setEnvironmentIds] = useState<string[]>([])
  const { data: found } = useTestEnvironments(projectId)
  const environments = found?.items ?? []
  const { data: releases } = useReleases()
  // The run of a notification can belong to another project than the one in the top bar: its releases are read apart.
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const elsewhere = activeProjectId && activeProjectId !== ALL_PROJECTS_ID && activeProjectId !== projectId
  const { data: theirs } = useSWR(elsewhere ? ['releases-of-project', projectId] : null, () => releasesService.list(projectId))
  const choices = ((elsewhere ? theirs : releases)?.items ?? []).filter((release) => release.project_id === projectId)
  const unfinished = !run && before?.state === 'open' ? leftText(before.counts) : null

  async function submit() {
    setSaving(true)
    setRefusal(null)
    try {
      if (run) {
        const saved = await testManagementService.updatePlanRun(run.id, {
          name: name.trim(), release_id: releaseId || null, build: build.trim() || null,
          // Its environment can have been deleted since: the name stays on the run while none is chosen here.
          ...(environmentId !== (run.environment_id ?? '') ? { environment_id: environmentId || null } : {}),
        } satisfies TestPlanRunFields)
        toast.success('Run updated')
        void refreshPlanRuns()
        onSaved(saved)
        return
      }
      const started = await testManagementService.startPlanRun(planId, {
        ...(name.trim() ? { name: name.trim() } : {}),
        ...(releaseId ? { release_id: releaseId } : {}),
        ...(build.trim() ? { build: build.trim() } : {}),
        ...(environmentIds.length ? { environment_ids: environmentIds } : {}),
      } satisfies TestPlanRunStart)
      toast.success(startedText(started))
      void refreshPlanRuns()
      onSaved(started, started.started.length)
    } catch (error) {
      setRefusal(errorSentence(error, run ? 'The run could not be updated. Try again.' : 'The run could not be started. Try again.'))
      setSaving(false)
    }
  }

  return (
    <ModalWrap title={run ? 'Edit run' : 'Start a run'} onClose={onClose} width="max-w-3xl">
      <form className="flex flex-col gap-4" data-plan-run-form="" onSubmit={(e) => { e.preventDefault(); if (!saving) void submit() }}>
        {!run && <p className="m-0 text-sm text-[var(--color-text-secondary)]">{NEW_RUN_TEXT}</p>}
        {unfinished && (
          <p className="m-0 text-sm text-[var(--ui-warning-ink)] [overflow-wrap:anywhere]" data-plan-run-unfinished="">
            {before?.name} is still open: {unfinished}
          </p>
        )}
        <div className={run ? 'grid grid-cols-2 gap-4' : 'grid grid-cols-3 gap-4'}>
          <div>
            <label htmlFor={`${id}-name`} className={LABEL}>{run ? 'Name' : 'Name (optional)'}</label>
            <input
              id={`${id}-name`} className="input w-full" maxLength={200} value={name}
              placeholder={run ? '' : `Run ${(before?.number ?? 0) + 1}`} onChange={(e) => { setName(e.target.value); setRefusal(null) }}
            />
          </div>
          <div>
            <label htmlFor={`${id}-release`} className={LABEL}>Release (optional)</label>
            <select id={`${id}-release`} className="input w-full" value={releaseId} onChange={(e) => { setReleaseId(e.target.value); setRefusal(null) }}>
              <option value="">No release</option>
              {run?.release_id && !choices.some((release) => release.id === run.release_id) && (
                <option value={run.release_id}>{run.release_name ?? 'Its release'}</option>
              )}
              {choices.map((release) => <option key={release.id} value={release.id}>{release.name}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor={`${id}-build`} className={LABEL}>Build (optional)</label>
            <input
              id={`${id}-build`} className="input w-full" maxLength={200} value={build} placeholder="e.g. 2.4.0-rc1"
              onChange={(e) => { setBuild(e.target.value); setRefusal(null) }}
            />
          </div>
          {run && (
            <div>
              <label htmlFor={`${id}-environment`} className={LABEL}>Environment (optional)</label>
              <select id={`${id}-environment`} className="input w-full" value={environmentId} onChange={(e) => { setEnvironmentId(e.target.value); setRefusal(null) }}>
                <option value="">{run.environment_name && !run.environment_id ? `${run.environment_name} (deleted)` : 'No environment'}</option>
                {run.environment_id && !environments.some((one) => one.id === run.environment_id) && (
                  <option value={run.environment_id}>{run.environment_name ?? 'Its environment'}</option>
                )}
                {environments.map((one) => <option key={one.id} value={one.id}>{one.name}</option>)}
              </select>
            </div>
          )}
        </div>
        {!run && environments.length > 0 && (
          <EnvironmentChoices environments={environments} chosen={environmentIds} onChange={(ids) => { setEnvironmentIds(ids); setRefusal(null) }} />
        )}
        {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" className="btn-primary flex items-center gap-2" disabled={saving || (Boolean(run) && !name.trim())}>
            {saving && <LoadingSpinner size="sm" />} {run ? 'Save' : environmentIds.length > 1 ? `Start ${environmentIds.length} runs` : 'Start run'}
          </button>
        </div>
      </form>
    </ModalWrap>
  )
}
