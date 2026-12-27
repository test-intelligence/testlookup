/**
 * TM-5 X4 — the files of a test plan run's result: the list with its previews
 * and downloads, and the ways in (choose or drop). A picture is shown under
 * its name; everything else is downloaded. Nothing is read from the server
 * before it is asked for: every read of a file is kept in the audit log.
 */
import { useEffect, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { Download, FileText, Film, Image as ImageIcon, Paperclip, X } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { refreshPlanRuns } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlanRunFile, TestPlanRunFileRules } from '@/types/test-management'
import { downloadRunFile, readRunFile, sentenceOf } from './runFileActions'
import { fmtDateTime } from './format'
import { NOT_SCANNED, NOT_SCANNED_TEXT, acceptedTypes, isPicture, rulesText, sizeText } from './runResultModel'

const ICON_BUTTON =
  'inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-[var(--color-text-muted)] ' +
  'hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] disabled:opacity-50'

const holdsFiles = (event: DragEvent): boolean => Array.from(event.dataTransfer?.types ?? []).includes('Files')

/** Dropping files on an element; `over`: files are held above it. Off: the element takes none. */
export function useFileDrop(on: boolean, onFiles: (files: File[]) => void) {
  // Entering a child fires a leave of its parent: count them.
  const depth = useRef(0)
  const [over, setOver] = useState(false)
  if (!on) return { over: false, handlers: {} }
  const stop = () => { depth.current = 0; setOver(false) }
  return {
    over,
    handlers: {
      onDragEnter: (event: DragEvent) => { if (holdsFiles(event)) { depth.current += 1; setOver(true) } },
      onDragLeave: (event: DragEvent) => { if (holdsFiles(event) && --depth.current <= 0) stop() },
      onDragOver: (event: DragEvent) => { if (holdsFiles(event)) event.preventDefault() },
      onDrop: (event: DragEvent) => {
        if (!holdsFiles(event)) return
        event.preventDefault()
        stop()
        onFiles(Array.from(event.dataTransfer.files))
      },
    },
  }
}

/** Opens the file chooser. */
export function AttachButton({ rules, disabled, busyText, onFiles }: {
  rules: TestPlanRunFileRules
  disabled: boolean
  /** Shown instead of the label while files are sent. */
  busyText?: string | null
  onFiles: (files: File[]) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <input
        ref={input} type="file" multiple hidden aria-label="Files to attach" accept={acceptedTypes(rules)}
        onChange={(event) => { onFiles(Array.from(event.target.files ?? [])); event.target.value = '' }}
      />
      <button
        type="button" className="btn-ghost btn-sm inline-flex items-center gap-1" disabled={disabled} title={rulesText(rules)}
        onClick={() => input.current?.click()}
      >
        {busyText ? <LoadingSpinner size="sm" /> : <Paperclip aria-hidden="true" className="h-3.5 w-3.5" />} {busyText ?? 'Attach files'}
      </button>
    </>
  )
}

/** A picture, read when it is first opened and kept until its row goes: hiding it and opening it again reads nothing. */
function usePicture(runId: string, file: TestPlanRunFile) {
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const held = useRef<string | null>(null)
  const gone = useRef(false)
  useEffect(() => {
    gone.current = false
    return () => {
      gone.current = true
      if (held.current) URL.revokeObjectURL(held.current)
    }
  }, [])

  function toggle() {
    setOpen(!open)
    if (open || held.current) return
    setProblem(null)
    readRunFile(runId, file).then(
      (blob) => {
        if (gone.current || held.current) return
        held.current = URL.createObjectURL(blob)
        setUrl(held.current)
      },
      (error: unknown) => { if (!gone.current) setProblem(sentenceOf(error)) },
    )
  }

  let shown: ReactNode = null
  if (open && problem) shown = <p role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)]">{problem}</p>
  else if (open && !url) shown = <div className="py-2"><LoadingSpinner size="sm" /></div>
  else if (open && url) {
    shown = <img src={url} alt={file.file_name} data-run-picture={file.id} className="max-h-[28rem] max-w-full rounded border border-[var(--color-border)] object-contain" />
  }
  return { open, toggle, shown }
}

function FileRow({ runId, file, removable }: { runId: string; file: TestPlanRunFile; removable: boolean }) {
  const { open, toggle, shown } = usePicture(runId, file)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState<'download' | 'remove' | null>(null)
  const picture = isPicture(file)
  const Icon = picture ? ImageIcon : file.media_type.startsWith('video/') ? Film : FileText

  async function download() {
    setBusy('download')
    try {
      await downloadRunFile(runId, file)
    } catch (error) {
      toast.error(sentenceOf(error))
    }
    setBusy(null)
  }

  async function remove() {
    setBusy('remove')
    try {
      await testManagementService.removePlanRunFile(runId, file.id)
      toast.success(`${file.file_name} removed`)
    } catch (error) {
      toast.error(errorSentence(error, 'The file could not be removed. Try again.'))
      setBusy(null)
      setAsking(false)
    }
    void refreshPlanRuns()
  }

  return (
    <li className="space-y-1" data-run-file={file.id}>
      <div className="flex items-center gap-1.5 text-xs">
        <Icon aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-[var(--color-text-muted)]" />
        <button
          type="button" className="min-w-0 truncate text-left text-[var(--color-accent-ink)] hover:underline" disabled={busy !== null}
          title={`${file.file_name}, attached ${fmtDateTime(file.uploaded_at)}${file.uploaded_by_name ? ` by ${file.uploaded_by_name}` : ''}`}
          aria-expanded={picture ? open : undefined} onClick={() => (picture ? toggle() : void download())}
        >
          {file.file_name}
        </button>
        <span className="shrink-0 text-[var(--color-text-muted)]">{sizeText(file.size_bytes)}</span>
        {file.scan_status === 'not_scanned' && (
          <span className="shrink-0 text-[var(--color-text-muted)]" title={NOT_SCANNED_TEXT}>· {NOT_SCANNED}</span>
        )}
        <span className="ml-auto flex shrink-0 items-center">
          <button type="button" className={ICON_BUTTON} aria-label={`Download ${file.file_name}`} title="Download" disabled={busy !== null} onClick={() => void download()}>
            {busy === 'download' ? <LoadingSpinner size="sm" /> : <Download aria-hidden="true" className="h-3.5 w-3.5" />}
          </button>
          {removable && (
            <button type="button" className={ICON_BUTTON} aria-label={`Remove ${file.file_name}`} title="Remove" disabled={busy !== null} onClick={() => setAsking(true)}>
              <X aria-hidden="true" className="h-3.5 w-3.5" />
            </button>
          )}
        </span>
      </div>
      {asking && (
        <InlineConfirm
          message={<>Remove <strong className="[overflow-wrap:anywhere]">{file.file_name}</strong>? It is deleted.</>} confirmLabel="Remove" tone="danger"
          busy={busy === 'remove'} onConfirm={() => void remove()} onCancel={() => setAsking(false)} testId="run-file-remove"
        />
      )}
      {shown}
    </li>
  )
}

/** `editable`: the run is open and the reader may record results in it. */
export function RunFileList({ runId, files, editable }: { runId: string; files: TestPlanRunFile[]; editable: boolean }) {
  if (files.length === 0) return null
  return (
    <ul aria-label="Files" className="m-0 list-none space-y-1 pl-0">
      {files.map((file) => <FileRow key={file.id} runId={runId} file={file} removable={editable && file.can_remove} />)}
    </ul>
  )
}
