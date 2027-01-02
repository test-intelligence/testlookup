import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import { updateDefect } from '@/services/defectService'
import type { DefectPatchBody } from '@/types/defectTriage'
import type { DefectActionFormProps } from './DefectRowActions'
import { describeTriageFailure } from './defectTriage'
import TriageDialog, { TriageConflict } from './TriageDialog'

const OPTIONS = [
  { value: 'CRITICAL', label: 'P0 — Blocker' },
  { value: 'HIGH', label: 'P1 — High' },
  { value: 'MEDIUM', label: 'P2 — Medium' },
  { value: 'LOW', label: 'P3 — Low' },
  { value: null, label: 'Not set' },
] as const

type Severity = Exclude<DefectPatchBody['severity'], undefined>

export default function DefectSeverityDialog({
  defect, onUpdated, onClose, slot,
}: Omit<DefectActionFormProps, 'action'>) {
  const id = useId()
  const current = OPTIONS.find(o => o.value === defect.severity)?.value ?? null
  const [selected, setSelected] = useState<Severity>(current)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const canSave = !busy && selected !== current && Boolean(defect.project_id)

  async function save() {
    if (!canSave || !defect.project_id) return
    setBusy(true)
    setError(null)
    try {
      const result = await updateDefect(defect.project_id, defect.id, { severity: selected }, { suppressToast: true })
      onUpdated(result.defect)
      toast.success(selected === null ? 'Severity cleared' : 'Severity updated')
      onClose()
    } catch (err) {
      setError(describeTriageFailure(err).message)
      setBusy(false)
    }
  }

  return (
    <TriageDialog title="Change severity" testId="defect-severity-dialog" busy={busy} onClose={onClose} slot={slot}>
      <fieldset className="mt-4 space-y-1.5" disabled={busy}>
        <legend className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]">Severity</legend>
        {OPTIONS.map(option => (
          <label key={option.label} className="flex items-center gap-2 text-sm text-[var(--color-text)]">
            <input type="radio" name={id} value={option.value ?? ''} checked={selected === option.value}
              onChange={() => { setSelected(option.value); setError(null) }} />
            {option.label}
          </label>
        ))}
      </fieldset>
      <p className="mt-2 text-xs text-[var(--color-text-secondary)]">
        Choosing Not set clears the severity and may leave a release gate unevaluated.
        {defect.jira_ticket_id && ' Jira priority stays unchanged.'}
      </p>
      <TriageConflict message={error} />
      <div className="mt-4 flex justify-end gap-2">
        <button type="button" className="btn-secondary" disabled={busy} onClick={onClose}>Cancel</button>
        <button type="button" className="btn-primary" disabled={!canSave} onClick={() => void save()}>
          {busy ? 'Saving…' : 'Save'}
        </button>
      </div>
    </TriageDialog>
  )
}
