/**
 * TM-1 I4 — keeping a mapping for the project's next file: saved under a name
 * (every member can use it), and, for the person who saved the one in use,
 * updated or deleted. The server's refusal is shown here.
 */
import { useId, useState, type FormEvent } from 'react'
import toast from 'react-hot-toast'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { createSavedView, deleteSavedView, updateSavedView, type SavedView } from '@/services/savedViewsService'
import { useAuthStore } from '@/store/authStore'
import type { ImportMapping } from '@/types/test-library'
import { CASE_VIEW_PAGE, VIEW_NAME_MAX, isMine, nameProblem } from './caseViewsModel'
import { serverSentence } from './importCasesModel'
import {
  DELETE_FAILED,
  DELETE_LABEL,
  NAME_PROBLEM,
  SAVE_FAILED,
  SAVE_HINT,
  SAVE_LABEL,
  isEmptyMapping,
  mappingFilters,
  sameMapping,
  savedMapping,
} from './importMappingModel'

export interface SaveMappingProps {
  projectId: string
  mapping: ImportMapping
  /** The saved mapping this import started from. */
  chosen: SavedView | null
  /** After a save, an update (the row) or a delete (null). */
  onSaved: (view: SavedView | null) => Promise<void>
  busy: boolean
}

export default function SaveMapping({ projectId, mapping, chosen, onSaved, busy }: SaveMappingProps) {
  const userId = useAuthStore((state) => state.user?.id ?? null)
  const nameId = useId()
  const [open, setOpen] = useState<'name' | 'delete' | null>(null)
  const [name, setName] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const mine = chosen && isMine(chosen, userId) ? chosen : null
  const empty = isEmptyMapping(mapping)
  const changed = mine !== null && !empty && !sameMapping(mapping, savedMapping(mine))
  const off = busy || sending

  async function run(action: () => Promise<SavedView | null>, done: string, fallback: string) {
    setSending(true)
    setError(null)
    try {
      await onSaved(await action())
      toast.success(done)
      setOpen(null)
    } catch (err) {
      setError(serverSentence(err, fallback))
    } finally {
      setSending(false)
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const written = name.trim()
    if (nameProblem(written)) {
      setError(NAME_PROBLEM)
      return
    }
    void run(() => createSavedView(
      { project_id: projectId, name: written, page: CASE_VIEW_PAGE, filters: mappingFilters(mapping), is_shared: true },
      { suppressToast: true },
    ), `Saved the mapping “${written}”`, SAVE_FAILED)
  }

  if (empty && !mine) return null
  return (
    <div className="space-y-2 border-t border-[var(--color-border)] pt-3" data-import-mapping-save="">
      {open === 'name' ? (
        <form onSubmit={save} className="flex flex-wrap items-center gap-2">
          <label htmlFor={nameId} className="text-sm text-[var(--color-text)]">Name</label>
          <input
            id={nameId} className="input !w-72 !py-1" value={name} maxLength={VIEW_NAME_MAX} disabled={off} autoFocus
            onChange={(event) => setName(event.target.value)}
          />
          <button type="submit" className="btn-secondary btn-sm" disabled={off}>Save</button>
          <button type="button" className="btn-ghost btn-sm" disabled={off} onClick={() => { setOpen(null); setError(null) }}>Cancel</button>
          <p className="m-0 basis-full text-xs text-[var(--color-text-muted)]">{SAVE_HINT}</p>
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {!empty && (
            <button type="button" className="btn-secondary btn-sm" disabled={off} onClick={() => { setName(''); setError(null); setOpen('name') }}>{SAVE_LABEL}</button>
          )}
          {changed && (
            <button
              type="button" className="btn-secondary btn-sm max-w-xs truncate" disabled={off}
              onClick={() => void run(
                () => updateSavedView(mine.id, { filters: mappingFilters(mapping) }, { suppressToast: true }),
                `Updated the mapping “${mine.name}”`, SAVE_FAILED,
              )}
            >
              Update “{mine.name}”
            </button>
          )}
          {mine && open !== 'delete' && (
            <button type="button" className="btn-ghost btn-sm max-w-xs truncate" disabled={off} onClick={() => { setError(null); setOpen('delete') }}>
              {DELETE_LABEL} “{mine.name}”
            </button>
          )}
        </div>
      )}
      {mine && open === 'delete' && (
        <InlineConfirm
          message={<>Delete the mapping “<strong className="break-words">{mine.name}</strong>” for the whole project?</>}
          confirmLabel={DELETE_LABEL} tone="danger" busy={sending} onCancel={() => setOpen(null)}
          onConfirm={() => void run(async () => { await deleteSavedView(mine.id); return null }, `Deleted the mapping “${mine.name}”`, DELETE_FAILED)}
        />
      )}
      {error && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]">{error}</p>}
    </div>
  )
}
