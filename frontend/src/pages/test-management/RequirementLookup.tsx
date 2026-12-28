/**
 * TM-7 R3 — where the project's requirement keys are looked up. Every member
 * reads the line; `requirement.write` chooses Jira, GitHub, GitLab or nowhere
 * and can ask for a look-up now. A tracker the project has no connection to
 * says why and cannot be chosen.
 */
import { useEffect, useId, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { refreshRequirements, useRequirementLookup } from '@/hooks/useRequirements'
import { requirementsService } from '@/services/requirementsService'
import { errorSentence } from '@/services/testCaseEditingService'
import type { RequirementLookup as Lookup, RequirementTrackerName } from '@/types/requirements'
import { LOOKUP_EVERY_SECONDS, LOOKUP_INTRO, LOOKUP_NOWHERE, LOOKUP_WAIT_MS, lookupLine } from './requirementMatrixModel'
import { ModalWrap } from './tmUi'

function LookupForm({ lookup, onClose, onChosen }: { lookup: Lookup; onClose: () => void; onChosen: (next: Lookup) => void }) {
  const name = useId()
  const [tracker, setTracker] = useState<RequirementTrackerName | ''>(lookup.tracker ?? '')
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function save() {
    setSaving(true)
    setRefusal(null)
    try {
      onChosen(await requirementsService.setLookup(lookup.project_id, tracker || null))
    } catch (error) {
      setRefusal(errorSentence(error, 'The choice could not be saved. Try again.'))
      setSaving(false)
    }
  }

  return (
    <ModalWrap title="Look up requirements" onClose={onClose}>
      <div className="space-y-4" data-requirement-lookup-form="">
        <p className="mt-0 text-sm text-[var(--color-text-secondary)]">{LOOKUP_INTRO}</p>
        <fieldset className="mt-0 space-y-2 border-0 p-0" disabled={saving}>
          <legend className="mb-1 p-0 text-xs text-[var(--color-text-muted)]">Look up in</legend>
          {[{ tracker: '' as const, name: LOOKUP_NOWHERE, available: true, reason: null }, ...lookup.trackers].map((option) => {
            // One that is chosen and no longer connected can be kept or left, never chosen anew.
            const usable = option.available || option.tracker === (lookup.tracker ?? '')
            return (
              <label key={option.tracker || 'nowhere'} className="flex items-start gap-2 text-sm text-[var(--color-text)]">
                <input
                  type="radio" className="mt-1" name={name} value={option.tracker} checked={tracker === option.tracker} disabled={!usable}
                  onChange={() => { setTracker(option.tracker); setRefusal(null) }}
                />
                <span className="min-w-0">
                  <span className={usable ? undefined : 'text-[var(--color-text-muted)]'}>{option.name}</span>
                  {option.reason && <span className="block text-xs text-[var(--color-text-muted)]">{option.reason}</span>}
                </span>
              </label>
            )
          })}
        </fieldset>
        {refusal && <p role="alert" className="mt-0 text-sm text-[var(--ui-danger-ink)]">{refusal}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button
            type="button" className="btn-primary flex items-center gap-2" onClick={() => void save()}
            disabled={saving || tracker === (lookup.tracker ?? '')}
          >
            {saving && <LoadingSpinner size="sm" />} Save
          </button>
        </div>
      </div>
    </ModalWrap>
  )
}

export default function RequirementLookup({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const [editing, setEditing] = useState(false)
  const [asking, setAsking] = useState(false)
  /** What was known when a look-up was asked for; null when none is awaited. */
  const [awaited, setAwaited] = useState<{ checkedAt: string | null; error: string | null } | null>(null)
  const { data: lookup, mutate } = useRequirementLookup(projectId, awaited ? LOOKUP_EVERY_SECONDS : 0, (answer) => {
    if (!awaited || ((answer.checked_at ?? null) === awaited.checkedAt && (answer.error ?? null) === awaited.error)) return
    setAwaited(null)
    void refreshRequirements()
  })

  // A look-up that takes longer is not waited for: the next visit shows what it found.
  useEffect(() => {
    if (!awaited) return undefined
    const stop = setTimeout(() => setAwaited(null), LOOKUP_WAIT_MS)
    return () => clearTimeout(stop)
  }, [awaited])

  // Off, or not read: a reader has nothing to see here, and no error of an extra line hides the requirements.
  if (!lookup || (!lookup.tracker && !canEdit)) return null

  async function lookUpNow() {
    if (!lookup) return
    setAsking(true)
    try {
      await requirementsService.lookUpNow(projectId)
      setAwaited({ checkedAt: lookup.checked_at ?? null, error: lookup.error ?? null })
    } catch (error) {
      toast.error(errorSentence(error, 'The look-up could not be started. Try again.'))
    } finally {
      setAsking(false)
    }
  }

  if (editing) {
    return (
      <LookupForm
        lookup={lookup} onClose={() => setEditing(false)}
        onChosen={(next) => {
          setEditing(false)
          void mutate(next, { revalidate: false })
          void refreshRequirements()
          if (next.tracker) setAwaited({ checkedAt: next.checked_at ?? null, error: next.error ?? null })
        }}
      />
    )
  }
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-[var(--color-text-secondary)]" data-requirement-lookup={lookup.tracker ?? 'off'}>
      <p className="m-0 min-w-0">{awaited ? 'Looking up titles and status…' : lookupLine(lookup)}</p>
      {canEdit && (
        <>
          {lookup.tracker && (
            <button
              type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" disabled={asking || awaited !== null}
              onClick={() => void lookUpNow()}
            >
              {asking || awaited ? <LoadingSpinner size="sm" /> : <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />} Look up now
            </button>
          )}
          <button type="button" className="btn-ghost btn-sm" onClick={() => setEditing(true)}>{lookup.tracker ? 'Change' : 'Look up in a tracker'}</button>
        </>
      )}
    </div>
  )
}
