/**
 * TM-6 L1 — the folder column of the Cases tab: the project's folders as a
 * tree beside the list. Choosing one filters the list by it; test cases and
 * folders are moved by dragging them onto a folder.
 *
 * The buttons over the tree work on the chosen folder: add one in it, rename
 * it, move it, delete it. Each opens its form in the column, one at a time,
 * and a refusal is said there in the server's sentence. TESTER changes
 * folders; deleting one and making the first ones from the suites move many
 * test cases at once and need QA_ENGINEER, as the server asks.
 */
import { useEffect, useId, useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, Folder, FolderInput, FolderOpen, FolderPlus, Pencil, Trash2 } from 'lucide-react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { refreshTestCaseFolders } from '@/hooks/useTestCaseFolders'
import { errorSentence } from '@/services/testCaseEditingService'
import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import type { TestCaseFolder, TestCaseFolderList } from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'
import FolderSelect from './FolderSelect'
import {
  ALL_CASES_LABEL,
  FOLDERS_FAILED,
  FOLDERS_TITLE,
  FOLDER_DELETE_FAILED,
  FOLDER_MAX_DEPTH,
  FOLDER_NAME_MAX,
  FOLDER_SAVE_FAILED,
  NO_FOLDER,
  NO_FOLDERS_TEXT,
  NO_FOLDER_LABEL,
  SUBFOLDERS_LABEL,
  TOP_LABEL,
  above,
  canMoveFolder,
  deleteConsequence,
  folderById,
  moveTargets,
  nameProblem,
  parentsOf,
  rowCount,
  shownPath,
  visibleFolders,
} from './folderModel'

/** What is being dragged over the tree. */
export type FolderDrag = { kind: 'cases'; count: number } | { kind: 'folder'; id: string }

export interface FolderTreeProps {
  projectId: string
  data: TestCaseFolderList | undefined
  failed: boolean
  onRetry: () => void
  /** The folder filter: a folder's id, NO_FOLDER, or null (all test cases). */
  selected: string | null
  subfolders: boolean
  onSelect: (folder: string | null, subfolders: boolean) => void
  /** TESTER or above, in one project. */
  canWrite: boolean
  /** QA_ENGINEER or above: deleting a folder, and folders from the suites. */
  canReorganise: boolean
  /** What the list drags; the tree tells about its own folders through `onDrag`. */
  drag: FolderDrag | null
  onDrag: (drag: FolderDrag | null) => void
  /** Test cases were dropped on a folder (null = No folder). */
  onDropCases: (to: TestCaseFolder | null) => void
  onSetUp: () => void
  /** A folder with test cases was deleted: the list shows where they are now. */
  onCasesMoved: () => void
}

type Form = 'add' | 'rename' | 'move' | 'delete'

const ROW = 'group flex h-7 w-full items-center gap-1 rounded pr-2 text-left text-xs'
const TOOL =
  'inline-flex h-6 w-6 items-center justify-center rounded text-[var(--color-text-muted)] hover:bg-[var(--color-bg-hover)] ' +
  'hover:text-[var(--color-text)] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent'
/** A folder held over for this long opens, so that a drop reaches what is in it. */
const OPEN_AFTER_MS = 600

function rowClass(selected: boolean, target: boolean): string {
  return clsx(
    ROW,
    selected ? 'bg-[var(--color-accent-bg-soft)] font-medium text-[var(--color-text)]' : 'text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]',
    target && 'ring-1 ring-inset ring-[var(--color-accent)]',
  )
}

/** A folder's name typed here, with its two buttons. */
function NameForm({ label, initial, action, busy, refusal, onSubmit, onCancel }: {
  label: string
  initial: string
  action: string
  busy: boolean
  refusal: string | null
  onSubmit: (name: string) => void
  onCancel: () => void
}) {
  const [name, setName] = useState(initial)
  const [problem, setProblem] = useState<string | null>(null)
  const said = problem ?? refusal
  return (
    <form
      className="flex flex-col gap-1.5"
      onSubmit={(event) => {
        event.preventDefault()
        const wrong = nameProblem(name)
        setProblem(wrong)
        if (!wrong) onSubmit(name.trim())
      }}
    >
      <label className="block text-2xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">
        {label}
        <input
          autoFocus
          className="input mt-1 w-full py-1 text-xs"
          maxLength={FOLDER_NAME_MAX}
          value={name}
          disabled={busy}
          onChange={(event) => { setName(event.target.value); setProblem(null) }}
          onKeyDown={(event) => { if (event.key === 'Escape') { event.stopPropagation(); onCancel() } }}
        />
      </label>
      {said && <p role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{said}</p>}
      <div className="flex justify-end gap-1.5">
        <button type="button" className="btn-secondary btn-sm" onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="submit" className="btn-primary btn-sm inline-flex items-center gap-1.5" disabled={busy}>
          {busy && <LoadingSpinner size="sm" />}{action}
        </button>
      </div>
    </form>
  )
}

export default function FolderTree({
  projectId, data, failed, onRetry, selected, subfolders, onSelect, canWrite, canReorganise,
  drag, onDrag, onDropCases, onSetUp, onCasesMoved,
}: FolderTreeProps) {
  const folders = useMemo(() => data?.items ?? [], [data])
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set(above(folders, selected)))
  const [form, setForm] = useState<Form | null>(null)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [moveTo, setMoveTo] = useState('')
  const moveId = useId()
  const [over, setOver] = useState<string | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const chosen = folderById(folders, selected)
  const parents = useMemo(() => parentsOf(folders), [folders])
  const rows = useMemo(() => visibleFolders(folders, open), [folders, open])
  const dragged = drag?.kind === 'folder' ? folderById(folders, drag.id) : null

  // The chosen folder is in view: what is above it opens (a link, a saved view, a folder just added). Only when
  // that changes, so a folder closed by hand stays closed when the counts are read again.
  const wayDown = [...above(folders, selected), selected ?? ''].join(' ')
  const [openedFor, setOpenedFor] = useState(wayDown)
  if (openedFor !== wayDown) {
    setOpenedFor(wayDown)
    setOpen(new Set([...open, ...above(folders, selected)]))
  }
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current) }, [])

  function show(next: Form | null) {
    setForm(next)
    setRefusal(null)
    setMoveTo('')
  }

  function choose(folder: string | null) {
    show(null)
    onSelect(folder, true)
  }

  function toggle(id: string) {
    setOpen((was) => {
      const next = new Set(was)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }

  /** Runs one change and reads the tree again; a refusal stays in the open form (or is toasted for a drop). */
  async function save(change: () => Promise<unknown>, fallback: string, dropped = false): Promise<boolean> {
    if (busy) return false
    setBusy(true)
    setRefusal(null)
    try {
      await change()
      await refreshTestCaseFolders()
      if (!dropped) show(null)
      return true
    } catch (error) {
      const sentence = errorSentence(error, fallback)
      if (dropped) toast.error(sentence)
      else setRefusal(sentence)
      return false
    } finally {
      setBusy(false)
    }
  }

  async function add(name: string) {
    let made: TestCaseFolder | null = null
    const saved = await save(async () => { made = await testCaseFoldersService.create(projectId, name, chosen?.id ?? null) }, FOLDER_SAVE_FAILED)
    if (saved && made) onSelect((made as TestCaseFolder).id, true)
  }

  async function remove(folder: TestCaseFolder) {
    let moved = 0
    const done = await save(async () => {
      moved = (await testCaseFoldersService.remove(folder.id)).cases_moved
      // Before the tree is read again: the filter must not name a folder it no longer has.
      choose(folder.parent_id ?? null)
    }, FOLDER_DELETE_FAILED)
    if (!done) return
    toast.success(`Folder ${folder.name} deleted`)
    if (moved > 0) onCasesMoved()
  }

  /** Whether what is dragged can be dropped here: `to` null is the top for a folder, and no folder for test cases. */
  const takes = (to: TestCaseFolder | null): boolean => {
    if (!drag || busy) return false
    return drag.kind === 'cases' || (dragged !== null && canMoveFolder(folders, dragged, to))
  }

  function drop(to: TestCaseFolder | null) {
    setOver(null)
    if (drag?.kind === 'cases') onDropCases(to)
    else if (dragged) {
      void save(() => testCaseFoldersService.update(dragged.id, { parent_id: to?.id ?? null }), FOLDER_SAVE_FAILED, true)
      onDrag(null)
    }
  }

  /** The handlers of a row that takes a drop. `key` names it while it is held over. */
  const target = (key: string, to: TestCaseFolder | null, takesIt: boolean) => ({
    onDragOver: (event: DragEvent) => {
      if (!takesIt) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
    },
    onDragEnter: () => {
      if (timer.current) clearTimeout(timer.current)
      if (takesIt) setOver(key)
      if (drag && to && parents.has(to.id) && !open.has(to.id)) timer.current = setTimeout(() => setOpen((was) => new Set([...was, to.id])), OPEN_AFTER_MS)
    },
    onDragLeave: (event: DragEvent) => {
      if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
      if (timer.current) clearTimeout(timer.current)
      setOver((was) => (was === key ? null : was))
    },
    onDrop: (event: DragEvent) => {
      event.preventDefault()
      if (timer.current) clearTimeout(timer.current)
      if (takesIt) drop(to)
    },
  })

  const held = (key: string): boolean => drag !== null && over === key

  const plainRow = (key: string, value: string | null, label: string, count: ReactNode, to: Parameters<typeof target>) => (
    <button
      type="button" data-folder-row={key} aria-current={selected === value ? 'true' : undefined}
      className={clsx(rowClass(selected === value, held(key)), 'pl-2')} onClick={() => choose(value)} {...target(...to)}
    >
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {count}
    </button>
  )

  if (!data) {
    return (
      <div className="p-3 text-xs text-[var(--color-text-muted)]" data-folder-tree="">
        {failed ? (
          <>
            <p role="alert" className="m-0">{FOLDERS_FAILED}</p>
            <button type="button" className="btn-secondary btn-sm mt-2" onClick={onRetry}>Retry</button>
          </>
        ) : <LoadingSpinner size="sm" />}
      </div>
    )
  }

  const full = chosen !== null && chosen.depth >= FOLDER_MAX_DEPTH
  const addTitle = full ? 'Folders go at most 6 levels deep' : chosen ? `New folder in ${chosen.name}` : 'New folder'
  return (
    <div className="flex flex-col gap-1 p-2" data-folder-tree="">
      <div className="flex h-7 items-center gap-0.5 pl-2">
        <h4 className="m-0 flex-1 text-xs font-semibold text-[var(--color-text)]">{FOLDERS_TITLE}</h4>
        {canWrite && (
          <>
            {chosen && (
              <>
                <button type="button" className={TOOL} title={`Rename ${chosen.name}`} aria-label={`Rename ${chosen.name}`} onClick={() => show('rename')}>
                  <Pencil className="h-3.5 w-3.5" />
                </button>
                <button type="button" className={TOOL} title={`Move ${chosen.name}`} aria-label={`Move ${chosen.name}`} onClick={() => show('move')}>
                  <FolderInput className="h-3.5 w-3.5" />
                </button>
                {canReorganise && (
                  <button type="button" className={TOOL} title={`Delete ${chosen.name}`} aria-label={`Delete ${chosen.name}`} onClick={() => show('delete')}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </>
            )}
            <button type="button" className={TOOL} title={addTitle} aria-label={addTitle} disabled={full} onClick={() => show('add')}>
              <FolderPlus className="h-3.5 w-3.5" />
            </button>
          </>
        )}
      </div>

      {form && (
        <div className={form === 'delete' ? undefined : 'rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-2'} data-folder-form={form}>
          {form === 'add' && (
            <NameForm
              key={`add-${chosen?.id ?? ''}`} label={chosen ? `New folder in ${shownPath(chosen.path)}` : 'New folder'} initial="" action="Add"
              busy={busy} refusal={refusal} onSubmit={(name) => void add(name)} onCancel={() => show(null)}
            />
          )}
          {form === 'rename' && chosen && (
            <NameForm
              key={`rename-${chosen.id}`} label={`New name for ${chosen.name}`} initial={chosen.name} action="Rename" busy={busy} refusal={refusal}
              onSubmit={(name) => void save(() => testCaseFoldersService.update(chosen.id, { name }), FOLDER_SAVE_FAILED)} onCancel={() => show(null)}
            />
          )}
          {form === 'move' && chosen && (
            <div className="flex flex-col gap-1.5">
              <label htmlFor={moveId} className="block text-2xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">Move {chosen.name} to</label>
              <FolderSelect
                id={moveId} className="input w-full py-1 text-xs" folders={moveTargets(folders, chosen)} value={moveTo} onChange={setMoveTo} disabled={busy}
                before={[{ value: '', label: 'Choose a folder' }, ...(chosen.parent_id ? [{ value: NO_FOLDER, label: TOP_LABEL }] : [])]}
              />
              {refusal && <p role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
              <div className="flex justify-end gap-1.5">
                <button type="button" className="btn-secondary btn-sm" onClick={() => show(null)} disabled={busy}>Cancel</button>
                <button
                  type="button" className="btn-primary btn-sm inline-flex items-center gap-1.5" disabled={busy || !moveTo}
                  onClick={() => void save(() => testCaseFoldersService.update(chosen.id, { parent_id: moveTo === NO_FOLDER ? null : moveTo }), FOLDER_SAVE_FAILED)}
                >
                  {busy && <LoadingSpinner size="sm" />}Move
                </button>
              </div>
            </div>
          )}
          {form === 'delete' && chosen && (
            <>
              <InlineConfirm
                message={<>Delete <strong>{chosen.name}</strong>? {deleteConsequence(folders, chosen)}</>}
                confirmLabel="Delete" tone="danger" stacked busy={busy} onConfirm={() => void remove(chosen)} onCancel={() => show(null)}
              />
              {refusal && <p role="alert" className="m-0 mt-1.5 text-xs text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
            </>
          )}
        </div>
      )}

      <nav aria-label={FOLDERS_TITLE} className="max-h-[36rem] overflow-y-auto" onDragEnd={() => { setOver(null); onDrag(null) }}>
        {plainRow('all', null, ALL_CASES_LABEL, null, ['all', null, drag?.kind === 'folder' && takes(null)])}
        {rows.map((folder) => {
          const opened = open.has(folder.id)
          const here = selected === folder.id
          return (
            <div key={folder.id} className="flex items-center" style={{ paddingLeft: (folder.depth - 1) * 12 }}>
              {parents.has(folder.id) ? (
                <button
                  type="button" className="inline-flex h-7 w-5 flex-shrink-0 items-center justify-center text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
                  aria-label={`${opened ? 'Close' : 'Open'} ${folder.name}`} aria-expanded={opened} onClick={() => toggle(folder.id)}
                >
                  {opened ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                </button>
              ) : <span className="w-5 flex-shrink-0" />}
              <button
                type="button" title={shownPath(folder.path)} data-folder-row={folder.path} aria-current={here ? 'true' : undefined}
                className={clsx(rowClass(here, held(folder.id)), 'min-w-0 flex-1 pl-1')}
                onClick={() => choose(folder.id)}
                draggable={canWrite}
                onDragStart={(event) => {
                  event.dataTransfer.effectAllowed = 'move'
                  event.dataTransfer.setData('text/plain', folder.name)
                  onDrag({ kind: 'folder', id: folder.id })
                }}
                {...target(folder.id, folder, takes(folder))}
              >
                {here ? <FolderOpen className="h-3.5 w-3.5 flex-shrink-0" /> : <Folder className="h-3.5 w-3.5 flex-shrink-0" />}
                <span className="min-w-0 flex-1 truncate">{folder.name}</span>
                <span className="flex-shrink-0 tabular-nums text-[var(--color-text-muted)]">
                  {formatNumber(rowCount(folder, here ? subfolders : true))}
                </span>
              </button>
            </div>
          )
        })}
        {folders.length > 0 && plainRow(
          NO_FOLDER, NO_FOLDER, NO_FOLDER_LABEL,
          <span className="flex-shrink-0 tabular-nums text-[var(--color-text-muted)]">{formatNumber(data.without_folder)}</span>,
          [NO_FOLDER, null, drag?.kind === 'cases' && takes(null)],
        )}
      </nav>

      {chosen && parents.has(chosen.id) && (
        <label className="flex items-center gap-1.5 px-2 text-xs text-[var(--color-text-secondary)]">
          <input type="checkbox" checked={subfolders} onChange={(event) => onSelect(chosen.id, event.target.checked)} />
          {SUBFOLDERS_LABEL}
        </label>
      )}
      {folders.length === 0 && (
        <p className="m-0 px-2 pb-1 text-xs text-[var(--color-text-muted)]" data-folders-empty="">{NO_FOLDERS_TEXT}</p>
      )}
      {canWrite && canReorganise && (folders.length === 0 || (selected === NO_FOLDER && data.without_folder > 0)) && (
        <div className="px-2 pb-1">
          <button type="button" className="btn-secondary btn-sm" onClick={onSetUp}>Create from suites</button>
        </div>
      )}
    </div>
  )
}
