/**
 * The name of one saved version of a test case, for example "release 2.4"
 * (TM-3 V6): the label when it has one; otherwise, for someone who may edit the
 * case, "Add label", which opens a small form in the card. A label is set once,
 * so the form says so before it is saved, and a refusal is shown in words.
 */
import { useId, useState } from 'react'
import { Tag } from 'lucide-react'
import { errorSentence, testCaseEditingService } from '@/services/testCaseEditingService'
import type { TestCaseVersion } from '@/types/test-management'

export const LABEL_MAX = 60
export const LABEL_NOTE = 'A label is set once and cannot be changed later.'
const LABEL_FAILED = 'The label could not be saved.'

interface CaseVersionLabelProps {
  caseId: string
  version: Pick<TestCaseVersion, 'version' | 'label'>
  canLabel: boolean
  onLabelled: () => void
}

export default function CaseVersionLabel({ caseId, version, canLabel, onLabelled }: CaseVersionLabelProps) {
  const fieldId = useId()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refused = error && (
    <span role="alert" className="w-full text-xs text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{error}</span>
  )
  if (version.label) {
    return (
      <>
        <span
          className="inline-flex max-w-full items-center gap-1 rounded-full border border-[var(--color-accent)] px-1.5 py-0.5 text-2xs font-semibold text-[var(--color-accent-ink)]"
          data-version-label=""
        >
          <Tag className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span className="[overflow-wrap:anywhere]">{version.label}</span>
        </span>
        {/* Someone else named it while the form was open: their label, and why this one was not saved. */}
        {refused}
      </>
    )
  }
  if (!canLabel) return null
  if (!open) {
    return (
      <button
        type="button"
        className="text-xs text-[var(--color-accent-ink)] hover:underline"
        aria-label={`Add label to v${version.version}`}
        onClick={() => { setText(''); setError(null); setOpen(true) }}
      >
        Add label
      </button>
    )
  }

  const save = async () => {
    const label = text.trim()
    if (!label || saving) return
    setSaving(true)
    setError(null)
    try {
      await testCaseEditingService.labelVersion(caseId, version.version, label)
      setOpen(false)
      onLabelled()
    } catch (err) {
      setError(errorSentence(err, LABEL_FAILED))
      // Someone named this version meanwhile: the list shows their label.
      if ((err as { response?: { status?: number } } | null)?.response?.status === 409) onLabelled()
    } finally {
      setSaving(false)
    }
  }

  return (
    <form
      className="flex w-full flex-wrap items-center gap-2"
      data-version-label-form=""
      onSubmit={(event) => { event.preventDefault(); void save() }}
    >
      <label htmlFor={fieldId} className="text-xs text-[var(--color-text-muted)]">Label for v{version.version}</label>
      <input
        id={fieldId}
        className="input w-56 py-1 text-xs"
        value={text}
        maxLength={LABEL_MAX}
        placeholder="e.g. release 2.4"
        autoFocus
        disabled={saving}
        onChange={(event) => setText(event.target.value)}
      />
      <button type="submit" className="btn-primary px-3 py-1 text-xs" disabled={saving || !text.trim()}>
        {saving ? 'Saving…' : 'Save label'}
      </button>
      <button type="button" className="btn-secondary px-3 py-1 text-xs" disabled={saving} onClick={() => setOpen(false)}>Cancel</button>
      <span className="text-xs text-[var(--color-text-muted)]">{LABEL_NOTE}</span>
      {refused}
    </form>
  )
}
