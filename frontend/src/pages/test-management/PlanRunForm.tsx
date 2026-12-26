/**
 * The form of a test plan run (TM-5): a new run of a plan, or an open run's
 * name, release and build. Every field is optional on a new run: its name is
 * its number. A refusal is shown here in the server's sentence.
 */
import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useReleases } from '@/hooks/useReleases'
import { refreshPlanRuns } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlanRun, TestPlanRunDetail, TestPlanRunFields } from '@/types/test-management'
import { NEW_RUN_TEXT, leftText } from './planRunsModel'
import { ModalWrap } from './tmUi'

const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'

interface PlanRunFormProps {
  projectId: string
  planId: string
  /** The run to change; none: a new one. */
  run?: TestPlanRun
  /** For a new run: the plan's newest run, which stops being the one the plan shows. */
  before?: TestPlanRun | null
  onClose: () => void
  onSaved: (run: TestPlanRunDetail) => void
}

export default function PlanRunForm({ projectId, planId, run, before = null, onClose, onSaved }: PlanRunFormProps) {
  const id = useId()
  const [name, setName] = useState(run?.name ?? '')
  const [releaseId, setReleaseId] = useState(run?.release_id ?? '')
  const [build, setBuild] = useState(run?.build ?? '')
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const { data: releases } = useReleases()
  const choices = (releases?.items ?? []).filter((release) => release.project_id === projectId)
  const unfinished = !run && before?.state === 'open' ? leftText(before.counts) : null

  async function submit() {
    setSaving(true)
    setRefusal(null)
    try {
      const saved = run
        ? await testManagementService.updatePlanRun(run.id, { name: name.trim(), release_id: releaseId || null, build: build.trim() || null })
        : await testManagementService.startPlanRun(planId, {
          ...(name.trim() ? { name: name.trim() } : {}),
          ...(releaseId ? { release_id: releaseId } : {}),
          ...(build.trim() ? { build: build.trim() } : {}),
        } satisfies TestPlanRunFields)
      toast.success(run ? 'Run updated' : `${saved.name} started`)
      void refreshPlanRuns()
      onSaved(saved)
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
        <div className="grid grid-cols-3 gap-4">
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
        </div>
        {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" className="btn-primary flex items-center gap-2" disabled={saving || (Boolean(run) && !name.trim())}>
            {saving && <LoadingSpinner size="sm" />} {run ? 'Save' : 'Start run'}
          </button>
        </div>
      </form>
    </ModalWrap>
  )
}
