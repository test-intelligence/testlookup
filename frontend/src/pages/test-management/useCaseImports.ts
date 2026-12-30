/**
 * TM-1 I3, I7 — the project's imports as the Import section shows them: the
 * check or import this person started (`current`), and the list of earlier ones.
 *
 * - The list is read once when the section opens. A check left behind on an
 *   earlier visit comes back as `current`.
 * - A project has at most one job in progress, so one import is read again
 *   every two seconds until it, or its undo, is over.
 * - `onChanged` runs when an import or an undo that changed a case is over.
 *
 * The actions reject with the server's refusal; the caller shows its sentence.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import toast from 'react-hot-toast'
import { caseImportService } from '@/services/caseImportService'
import type { CaseImport, ImportMapping, ImportMode } from '@/types/test-library'
import { IMPORT_POLL_MS, IMPORTS_PAGE, changedCount, isLive, isLiveStatus, undoToast } from './caseImportModel'
import { importToast } from './importCasesModel'

export interface CaseImportsState {
  /** The person's own check, or the import they started here. */
  current: CaseImport | null
  items: CaseImport[]
  total: number
  start: (file: File, mode: ImportMode, applyStatus: boolean, mapping?: ImportMapping) => Promise<void>
  apply: () => Promise<void>
  cancel: (importId: string) => Promise<void>
  undo: (importId: string) => Promise<void>
  /** Let go of `current`: a check that waits is removed, an import stays in the list. */
  dismiss: () => void
  reload: () => void
  more: () => Promise<void>
}

export function useCaseImports(projectId: string, onChanged: (count: number) => void): CaseImportsState {
  const [current, setCurrent] = useState<CaseImport | null>(null)
  const [items, setItems] = useState<CaseImport[]>([])
  const [total, setTotal] = useState(0)
  const changed = useRef(onChanged)
  useEffect(() => { changed.current = onChanged })

  const put = useCallback((job: CaseImport) => {
    setCurrent((was) => (was?.id === job.id ? job : was))
    if (job.kind !== 'import') return
    setItems((was) => (was.some((one) => one.id === job.id) ? was.map((one) => (one.id === job.id ? job : one)) : [job, ...was]))
  }, [])

  /** Read the first page again. Without it the form works as before, so a failed read says nothing. */
  const [reads, setReads] = useState(0)
  useEffect(() => {
    let left = false
    caseImportService.list(projectId, IMPORTS_PAGE).then((answer) => {
      if (left) return
      setItems(answer.items)
      setTotal(answer.total)
      // Only the first read brings a check back: a later one follows an import made here.
      if (reads === 0 && answer.check) setCurrent((was) => was ?? answer.check)
    }, () => undefined)
    return () => { left = true }
  }, [projectId, reads])

  const live = isLive(current) ? current : items.find(isLive) ?? null
  const liveId = live?.id ?? null
  const undoing = isLiveStatus(live?.undo?.status)
  useEffect(() => {
    if (!liveId) return undefined
    let left = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const again = () => { timer = setTimeout(() => void read(), IMPORT_POLL_MS) }
    const read = async () => {
      let next: CaseImport
      try {
        next = await caseImportService.get(liveId)
      } catch (error) {
        if (left) return
        if ((error as { response?: { status?: number } }).response?.status === 404) {
          setCurrent((was) => (was?.id === liveId ? null : was))
          setItems((was) => was.filter((one) => one.id !== liveId))
        } else again()
        return
      }
      if (left) return
      put(next)
      if (isLive(next)) {
        again()
        return
      }
      if (undoing && next.undo) {
        if (next.undo.status === 'succeeded') toast.success(undoToast(next.undo))
        changed.current(next.undo.deprecated + next.undo.restored)
      } else if (next.kind === 'import' && changedCount(next) > 0) {
        if (next.status === 'succeeded') toast.success(importToast(next.summary.created ?? 0, next.summary.updated ?? 0))
        changed.current(changedCount(next))
      }
    }
    again()
    return () => {
      left = true
      if (timer) clearTimeout(timer)
    }
  }, [liveId, undoing, put])

  const start = useCallback(async (file: File, mode: ImportMode, applyStatus: boolean, mapping?: ImportMapping) => {
    setCurrent(await caseImportService.start(projectId, file, mode, applyStatus, ...(mapping ? [mapping] : [])))
  }, [projectId])

  const apply = useCallback(async () => {
    if (!current) return
    const job = await caseImportService.apply(current.id)
    put(job)
    setTotal((was) => was + 1)
  }, [current, put])

  const cancel = useCallback(async (importId: string) => put(await caseImportService.cancel(importId)), [put])
  const undo = useCallback(async (importId: string) => put(await caseImportService.undo(importId)), [put])

  const dismiss = useCallback(() => {
    // A check that waits holds its file for a day: nobody needs it now. The server removes it then anyway.
    if (current?.status === 'checked') caseImportService.cancel(current.id).catch(() => undefined)
    setCurrent(null)
  }, [current])

  const reload = useCallback(() => setReads((was) => was + 1), [])

  const more = useCallback(async () => {
    const answer = await caseImportService.list(projectId, IMPORTS_PAGE, items.length)
    setItems((was) => [...was, ...answer.items.filter((one) => !was.some((held) => held.id === one.id))])
    setTotal(answer.total)
  }, [projectId, items.length])

  return { current, items, total, start, apply, cancel, undo, dismiss, reload, more }
}
