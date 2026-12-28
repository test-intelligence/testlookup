/**
 * TM-6 L1 — what the Cases tab does with folders: the project's tree, the
 * folder filter as it may be sent, whether the column shows, and what is
 * being dragged. The tab keeps the filter itself in the URL with its others.
 */
import { useCallback, useEffect, useRef, useState, type DragEvent } from 'react'
import toast from 'react-hot-toast'
import { refreshTestCaseFolders, useTestCaseFolders } from '@/hooks/useTestCaseFolders'
import { errorSentence, testCaseEditingService } from '@/services/testCaseEditingService'
import type { TestCaseFolder } from '@/types/test-library'
import type { ManagedTestCase, TestCaseBulkResponse } from '@/types/test-management'
import { bulkRequestFor } from './bulkActionModel'
import type { CaseFilterState } from './caseFilterState'
import { MOVE_FAILED, NO_FOLDER, casesMovingText, folderById, movedText } from './folderModel'
import type { FolderDrag } from './FolderTree'

const COLUMN_KEY = 'tl.tm.folders'
const NONE: readonly TestCaseFolder[] = []

export interface CaseFoldersOptions {
  /** The `test_case_folders` flag. */
  enabled: boolean
  projectId: string | null
  /** TESTER or above, in one project. */
  canWrite: boolean
  /** A case is open beside the list: there is no room for the column. */
  caseOpen: boolean
  filters: CaseFilterState
  applyFilters: (next: CaseFilterState) => void
  onMoved: (result: TestCaseBulkResponse) => void
}

/** The text that follows the pointer, in place of a picture of the whole row. */
function dragText(event: DragEvent, text: string) {
  if (typeof event.dataTransfer.setDragImage !== 'function') return
  const label = document.createElement('div')
  label.textContent = text
  label.className = 'btn-secondary btn-sm fixed -left-[1000px] top-0 max-w-[20rem] truncate'
  document.body.appendChild(label)
  event.dataTransfer.setDragImage(label, 12, 12)
  setTimeout(() => label.remove(), 0)
}

export function useCaseFolders({ enabled, projectId, canWrite, caseOpen, filters, applyFilters, onMoved }: CaseFoldersOptions) {
  const on = enabled && Boolean(projectId)
  const { data, error, isValidating, mutate } = useTestCaseFolders(projectId, on)
  const items = data?.items ?? NONE
  const [shown, setShown] = useState(() => localStorage.getItem(COLUMN_KEY) !== '0')
  const [drag, setDrag] = useState<FolderDrag | null>(null)
  const [dragged, setDragged] = useState<ManagedTestCase[]>([])

  const wanted = on ? filters.folder : null
  const known = wanted === null || wanted === NO_FOLDER || folderById(items, wanted) !== null
  // A folder that is gone, or another project's: the filter goes too, so the list never answers a refusal.
  const lost = !known && Boolean(data) && !isValidating
  // What the tree asked for and the address does not say yet. After a deletion the tree is read again before the address
  // has changed, and the folder above, already asked for, must not be cleared as if it were the lost one.
  const asked = useRef(false)
  useEffect(() => { asked.current = false }, [wanted])
  useEffect(() => {
    if (lost && !asked.current) applyFilters({ ...filters, folder: null, subfolders: true })
  }, [applyFilters, filters, lost])
  const choose = useCallback((folder: string | null, subfolders: boolean) => {
    if (folder !== wanted) asked.current = true
    applyFilters({ ...filters, folder, subfolders })
  }, [applyFilters, filters, wanted])

  const refresh = useCallback(() => { if (on) void refreshTestCaseFolders() }, [on])

  const toggleShown = useCallback(() => setShown((was) => {
    localStorage.setItem(COLUMN_KEY, was ? '0' : '1')
    return !was
  }), [])

  const startDrag = useCallback((event: DragEvent, cases: ManagedTestCase[]) => {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', cases.map((tc) => tc.title).join('\n'))
    dragText(event, casesMovingText(cases))
    setDragged(cases)
    setDrag({ kind: 'cases', count: cases.length })
  }, [])

  async function dropCases(to: TestCaseFolder | null) {
    const moving = dragged
    setDrag(null)
    if (!projectId || moving.length === 0) return
    try {
      const result = await testCaseEditingService.bulkUpdate(
        bulkRequestFor(projectId, moving, { action: 'move_to_folder', folder: to?.id ?? NO_FOLDER }),
      )
      const text = movedText(result, to)
      if (result.changed > 0) toast.success(text)
      else toast(text)
      onMoved(result)
    } catch (failure) {
      toast.error(errorSentence(failure, MOVE_FAILED))
    }
  }

  // A viewer has nothing to do with an empty tree, so none is shown.
  const useful = on && (canWrite || items.length > 0)
  return {
    on,
    data,
    items,
    failed: Boolean(error) && !data,
    retry: () => { void mutate() },
    refresh,
    /** The filter as the list and the exports take it. */
    filter: known || !data ? wanted : null,
    /** False while it is not known whether the project has the folder the address names. */
    ready: known || Boolean(data) || Boolean(error),
    choose,
    canShow: useful && !caseOpen,
    column: useful && !caseOpen && shown,
    toggleShown,
    drag,
    setDrag,
    startDrag,
    dropCases,
  }
}
