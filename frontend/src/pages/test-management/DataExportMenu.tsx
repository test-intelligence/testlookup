/**
 * TM-2 E2 / E3 / E5 — one small Export button that opens its formats
 * (`dataExportModel`): a case's version history, a plan's results, the
 * requirement links.
 *
 * As the Cases Export menu does: the request is a blob read through the shared
 * client (the token rides the header, never the URL), the file is handed over
 * by `downloadBlob` under the name the server sent, and a refusal is toasted in
 * the server's own sentence (the shared toast is suppressed, because the error
 * body of a blob request is a Blob it cannot read).
 */
import { useRef, useState } from 'react'
import { Download } from 'lucide-react'
import toast from 'react-hot-toast'
import { HeaderPopover } from '@/components/ui/HeaderPopover'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { blobErrorSentence, testManagementService } from '@/services/testManagementService'
import { downloadBlob } from '@/utils/download'
import type { DataExportOption } from './dataExportModel'

export interface DataExportMenuProps {
  /** The button's text. */
  label: string
  /** The menu's accessible name and the button's tooltip. */
  menuLabel: string
  options: readonly DataExportOption[]
  /** One line under the formats: what the file holds. */
  note?: string
  /** Toasted when the server sent no sentence of its own. */
  failedText: string
  /** `button` beside other buttons; `link` inside a panel's text. */
  tone?: 'button' | 'link'
  /** Greyed out while another export of the same host runs. */
  disabled?: boolean
  /** Marks the trigger for tests and walks: `data-data-export="<name>"`. */
  name: string
}

const ITEM =
  'flex w-full flex-col items-start gap-0.5 rounded px-2.5 py-1.5 text-left hover:bg-[var(--color-bg-hover)] disabled:cursor-not-allowed disabled:opacity-50'
const TONE = {
  button: 'btn-secondary flex items-center gap-1.5 text-xs whitespace-nowrap disabled:cursor-progress',
  link: 'inline-flex items-center gap-1 text-xs text-[var(--color-accent-ink)] hover:underline disabled:opacity-50 disabled:no-underline',
}

export default function DataExportMenu({
  label, menuLabel, options, note, failedText, tone = 'button', disabled = false, name,
}: DataExportMenuProps) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)

  async function run(option: DataExportOption) {
    setOpen(false)
    if (busy) return
    setBusy(true)
    try {
      const file = await testManagementService.downloadDataExport(option.url, option.fileName)
      downloadBlob(new Blob([file.blob], { type: option.mime }), file.fileName)
    } catch (error) {
      toast.error(await blobErrorSentence(error, failedText))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((was) => !was)}
        disabled={busy || disabled}
        className={TONE[tone]}
        title={menuLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        data-data-export={name}
      >
        {busy ? <LoadingSpinner size="sm" /> : <Download aria-hidden="true" className="h-3.5 w-3.5" />}
        {busy ? 'Exporting…' : label}
      </button>
      <HeaderPopover anchorRef={triggerRef} open={open} onClose={() => setOpen(false)} width={280} ariaLabel={menuLabel}>
        <div className="p-1">
          {options.map((option) => (
            <button
              key={option.id}
              type="button"
              role="menuitem"
              data-export-format={option.id}
              onClick={() => void run(option)}
              className={ITEM}
            >
              <span className="text-sm text-[var(--color-text)]">{option.label}</span>
              <span className="text-xs text-[var(--color-text-muted)]">{option.hint}</span>
            </button>
          ))}
          {note && (
            <p className="m-0 border-t border-[var(--color-border)] px-2.5 pb-1 pt-1.5 text-xs text-[var(--color-text-faint)]">
              {note}
            </p>
          )}
        </div>
      </HeaderPopover>
    </>
  )
}
