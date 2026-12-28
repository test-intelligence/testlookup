/**
 * TM-6 L2 — new shared steps, or a change of them. Other steps are a new
 * version, and the form says which test cases it does not touch. A refusal is
 * shown here in the server's sentence.
 */
import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { sharedStepsService } from '@/services/sharedStepsService'
import { errorSentence } from '@/services/testCaseEditingService'
import type { SharedStepsDetail } from '@/types/test-library'
import StepsEditor from './StepsEditor'
import {
  DESCRIPTION_MAX, NAME_MAX, NOTHING_CHANGED, NOT_SAVED, SUMMARY_MAX, changeBody, count, createBody, formProblem, isNewVersion, type SharedStepsForm as Form,
} from './sharedStepsModel'
import { addStep, stepForms } from './stepsModel'
import { ModalWrap } from './tmUi'

const LABEL = 'block text-xs font-medium text-[var(--color-text-secondary)] mb-1'

export default function SharedStepsForm({ projectId, saved, slot, onClose, onSaved }: {
  projectId: string
  /** The shared steps to change; without them new ones are made. */
  saved?: SharedStepsDetail
  slot: InlineSlot
  onClose: () => void
  onSaved: (now: SharedStepsDetail) => void
}) {
  const id = useId()
  const [form, setForm] = useState<Form>(() => ({
    name: saved?.name ?? '', description: saved?.description ?? '', steps: saved ? stepForms(saved.steps) : addStep([]), summary: '',
  }))
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const set = (change: (was: Form) => Form) => { setForm(change); setRefusal(null) }
  const newVersion = saved !== undefined && isNewVersion(saved, form)

  async function submit() {
    const problem = formProblem(form)
    const body = saved ? changeBody(saved, form) : createBody(form)
    if (problem || !body) { setRefusal(problem ?? NOTHING_CHANGED); return }
    setSaving(true)
    setRefusal(null)
    try {
      const now = saved
        ? await sharedStepsService.update(saved.id, saved.version, body)
        : await sharedStepsService.create(projectId, createBody(form))
      toast.success(saved && now.version > saved.version ? `${now.name} saved as version ${now.version}` : `${now.name} ${saved ? 'saved' : 'added'}`)
      onSaved(now)
    } catch (error) {
      setRefusal(errorSentence(error, NOT_SAVED))
      setSaving(false)
    }
  }

  return (
    <ModalWrap title={saved ? `Edit ${saved.name}` : 'New shared steps'} onClose={onClose} width="max-w-3xl" slot={slot}>
      <form className="space-y-4" data-shared-steps-form="" onSubmit={(event) => { event.preventDefault(); void submit() }}>
        <div>
          <label htmlFor={`${id}-name`} className={LABEL}>Name *</label>
          <input
            id={`${id}-name`} className="input w-full" maxLength={NAME_MAX} placeholder="e.g. Log in" value={form.name}
            onChange={(event) => set((was) => ({ ...was, name: event.target.value }))}
          />
        </div>
        <div>
          <label htmlFor={`${id}-description`} className={LABEL}>Description (optional)</label>
          <input
            id={`${id}-description`} className="input w-full" maxLength={DESCRIPTION_MAX} placeholder="When to use them" value={form.description}
            onChange={(event) => set((was) => ({ ...was, description: event.target.value }))}
          />
        </div>
        <StepsEditor
          projectId={projectId} steps={form.steps} columns={2} canShare={false} onButton={() => slot.setDirty(true)}
          onChange={(change) => set((was) => ({ ...was, steps: change(was.steps) }))}
        />
        {saved && newVersion && (
          <div>
            <label htmlFor={`${id}-summary`} className={LABEL}>What changed (optional)</label>
            <input
              id={`${id}-summary`} className="input w-full" maxLength={SUMMARY_MAX} value={form.summary}
              onChange={(event) => set((was) => ({ ...was, summary: event.target.value }))}
            />
            <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)]" data-shared-steps-new-version="">
              Saving makes version {saved.version + 1}.
              {saved.used_by > 0 && ` ${count(saved.used_by, 'test case keeps its', 'test cases keep their')} steps until you update ${saved.used_by === 1 ? 'it' : 'them'}.`}
            </p>
          </div>
        )}
        {refusal && <p role="alert" className="text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" className="btn-primary flex items-center gap-2" disabled={saving}>
            {saving && <LoadingSpinner size="sm" />} {saved ? 'Save' : 'Add shared steps'}
          </button>
        </div>
      </form>
    </ModalWrap>
  )
}
