/**
 * TM-7 — add a requirement, or edit one. The key is asked for only when a new
 * one is added: it is what the test cases link, so it never changes. A
 * refusal is shown here in the server's sentence.
 */
import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { refreshRequirements } from '@/hooks/useRequirements'
import { requirementsService } from '@/services/requirementsService'
import { errorSentence } from '@/services/testCaseEditingService'
import type { Requirement } from '@/types/requirements'
import { REQUIREMENT_KEY_MAX, REQUIREMENT_TITLE_MAX, keyProblem } from './requirementsModel'
import { webAddress } from './requirementMatrixModel'
import { ModalWrap } from './tmUi'

const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'
const LINK_PROBLEM = 'The link must be a web address that starts with http:// or https://.'

interface RequirementFormProps {
  projectId: string
  /** The requirement to edit; without it a new one is added. */
  requirement?: Requirement
  /** A key the project knows and nobody added: it is filled in and stays. */
  knownKey?: string
  onClose: () => void
  onSaved: (requirement: Requirement) => void
}

export default function RequirementForm({ projectId, requirement, knownKey, onClose, onSaved }: RequirementFormProps) {
  const id = useId()
  const [key, setKey] = useState(requirement?.key ?? knownKey ?? '')
  const [title, setTitle] = useState(requirement?.title ?? '')
  const [description, setDescription] = useState(requirement?.description ?? '')
  const [link, setLink] = useState(requirement?.external_url ?? '')
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const fixedKey = Boolean(requirement || knownKey)
  const change = (set: (value: string) => void) => (event: { target: { value: string } }) => { set(event.target.value); setRefusal(null) }

  async function submit() {
    if (saving || !key.trim()) return
    const problem = keyProblem(key) ?? (link.trim() && !webAddress(link.trim()) ? LINK_PROBLEM : null)
    if (problem) { setRefusal(problem); return }
    setSaving(true)
    setRefusal(null)
    const facts = { title: title.trim() || null, description: description.trim() || null, external_url: link.trim() || null }
    try {
      const saved = requirement
        ? await requirementsService.update(requirement.id, facts)
        : await requirementsService.create({ project_id: projectId, key: key.trim(), ...facts })
      toast.success(requirement ? `${saved.key} saved` : `${saved.key} added`)
      void refreshRequirements()
      onSaved(saved)
    } catch (error) {
      setRefusal(errorSentence(error, 'The requirement could not be saved. Try again.'))
      setSaving(false)
    }
  }

  return (
    <ModalWrap title={requirement ? `Edit ${requirement.key}` : 'Add requirement'} onClose={onClose} width="max-w-3xl">
      <form className="space-y-4" data-requirement-form="" onSubmit={(event) => { event.preventDefault(); void submit() }}>
        <div className="grid grid-cols-3 gap-4">
          <div>
            <label htmlFor={`${id}-key`} className={LABEL}>Key *</label>
            <input
              id={`${id}-key`} className="input w-full font-mono" maxLength={REQUIREMENT_KEY_MAX} value={key} readOnly={fixedKey}
              title={fixedKey ? 'The key is what the test cases link, so it does not change.' : undefined} placeholder="REQ-PAY-07" onChange={change(setKey)}
            />
          </div>
          <div className="col-span-2">
            <label htmlFor={`${id}-title`} className={LABEL}>Title</label>
            <input id={`${id}-title`} className="input w-full" maxLength={REQUIREMENT_TITLE_MAX} value={title} onChange={change(setTitle)} />
          </div>
        </div>
        <div>
          <label htmlFor={`${id}-description`} className={LABEL}>Description</label>
          <textarea id={`${id}-description`} className="input w-full h-32 resize-y" maxLength={20_000} value={description} onChange={change(setDescription)} />
        </div>
        <div>
          <label htmlFor={`${id}-link`} className={LABEL}>Link</label>
          <input
            id={`${id}-link`} className="input w-full" maxLength={1000} value={link} placeholder="https://" onChange={change(setLink)}
          />
        </div>
        {refusal && <p role="alert" className="mt-0 text-sm text-[var(--ui-danger-ink)]" data-requirement-refusal="">{refusal}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" className="btn-primary flex items-center gap-2" disabled={saving || !key.trim()}>
            {saving && <LoadingSpinner size="sm" />} {requirement ? 'Save' : 'Add requirement'}
          </button>
        </div>
      </form>
    </ModalWrap>
  )
}
