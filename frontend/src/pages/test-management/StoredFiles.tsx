/**
 * Stored files, those of a test plan run's result (TM-5 X4) and of a test case
 * (TM-6 L4): the row with its preview and download, and the ways in (choose or
 * drop). A picture is shown under its name; everything else is downloaded.
 * Nothing is read from the server before it is asked for: every read of a file
 * is kept in the audit log.
 */
import { useEffect, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { Download, FileText, Film, Image as ImageIcon, Paperclip, X } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { downloadBlob } from '@/utils/download'
import { sentenceOf } from './fileActions'
import { NOT_SCANNED, NOT_SCANNED_TEXT, acceptedTypes, isPicture, rulesText, sizeText, type FileLimits } from './fileModel'
import { fmtDateTime } from './format'

/** What both kinds of file say of themselves. */
export interface StoredFile {
  id: string
  file_name: string
  media_type: string
  size_bytes: number
  /** `clean`; `not_scanned`: no malware scanner is set up. */
  scan_status: string
  uploaded_by_name?: string | null
  uploaded_at: string
}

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
export function AttachButton({ limits, disabled, busyText, onFiles }: {
  limits: FileLimits
  disabled: boolean
  /** Shown instead of the label while files are sent. */
  busyText?: string | null
  onFiles: (files: File[]) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <input
        ref={input} type="file" multiple hidden aria-label="Files to attach" accept={acceptedTypes(limits)}
        onChange={(event) => { onFiles(Array.from(event.target.files ?? [])); event.target.value = '' }}
      />
      <button
        type="button" className="btn-ghost btn-sm inline-flex items-center gap-1" disabled={disabled} title={rulesText(limits)}
        onClick={() => input.current?.click()}
      >
        {busyText ? <LoadingSpinner size="sm" /> : <Paperclip aria-hidden="true" className="h-3.5 w-3.5" />} {busyText ?? 'Attach files'}
      </button>
    </>
  )
}

/** A picture, read when it is first opened and kept until its row goes: hiding it and opening it again reads nothing. */
function usePicture(file: StoredFile, read: () => Promise<Blob>) {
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
    read().then(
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
    shown = <img src={url} alt={file.file_name} data-file-picture={file.id} className="max-h-[28rem] max-w-full rounded border border-[var(--color-border)] object-contain" />
  }
  return { open, toggle, shown }
}

interface FileRowProps {
  file: StoredFile
  /** Its bytes, or a rejection with the sentence to show. */
  read: () => Promise<Blob>
  /** Without it the file cannot be removed. */
  onRemove?: {
    /** Asked first; without it the file goes at once. */
    question?: ReactNode
    /** Answers whether the file is gone. */
    run: () => Promise<boolean> | boolean
    disabled?: boolean
  }
}

export function FileRow({ file, read, onRemove }: FileRowProps) {
  const { open, toggle, shown } = usePicture(file, read)
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState<'download' | 'remove' | null>(null)
  const picture = isPicture(file)
  const Icon = picture ? ImageIcon : file.media_type.startsWith('video/') ? Film : FileText

  async function download() {
    setBusy('download')
    try {
      downloadBlob(await read(), file.file_name)
    } catch (error) {
      toast.error(sentenceOf(error))
    }
    setBusy(null)
  }

  async function remove() {
    if (!onRemove) return
    setBusy('remove')
    if (await onRemove.run()) return
    setBusy(null)
    setAsking(false)
  }

  return (
    <li className="space-y-1" data-file={file.id}>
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
          {onRemove && (
            <button
              type="button" className={ICON_BUTTON} aria-label={`Remove ${file.file_name}`} title="Remove" disabled={busy !== null || onRemove.disabled}
              onClick={() => (onRemove.question ? setAsking(true) : void remove())}
            >
              <X aria-hidden="true" className="h-3.5 w-3.5" />
            </button>
          )}
        </span>
      </div>
      {asking && onRemove?.question && (
        <InlineConfirm
          message={onRemove.question} confirmLabel="Remove" tone="danger" busy={busy === 'remove'}
          onConfirm={() => void remove()} onCancel={() => setAsking(false)} testId="file-remove"
        />
      )}
      {shown}
    </li>
  )
}
