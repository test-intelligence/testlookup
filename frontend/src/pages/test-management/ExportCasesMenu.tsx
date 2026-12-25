/**
 * TM-2 E1 — the Cases toolbar's **Export**: one button that opens the formats
 * (`exportCasesModel`). Every format is written under the list's own filters,
 * so the file holds what the table shows.
 *
 * The request is a blob read through the shared client (the token rides the
 * header, never the URL) and the file is handed over by `downloadBlob`. A
 * refusal — the all-fields workbook refuses a case whose steps do not fit one
 * Excel cell — is toasted in the server's own sentence, which names the format
 * to use instead; the shared toast is suppressed, because the error body of a
 * blob request is a Blob it cannot read.
 */
import { useRef, useState } from 'react'
import { FileSpreadsheet } from 'lucide-react'
import toast from 'react-hot-toast'
import { HeaderPopover } from '@/components/ui/HeaderPopover'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { api } from '@/services/api'
import { blobErrorSentence, testManagementService } from '@/services/testManagementService'
import { downloadBlob } from '@/utils/download'
import {
  CASE_EXPORT_OPTIONS,
  EXPORT_BUSY_TEXT,
  EXPORT_FAILED,
  EXPORT_MENU_LABEL,
  EXPORT_SCOPE_TEXT,
  type CaseExportOption,
} from './exportCasesModel'

export interface ExportCasesMenuProps {
  projectId: string | null
  /** The list's filters, as the list read sends them. */
  params?: Record<string, unknown>
  /** Beside the case panel the toolbar is narrow: the icon alone, the name in the tooltip. */
  compact?: boolean
}

const ITEM =
  'flex w-full flex-col items-start gap-0.5 rounded px-2.5 py-1.5 text-left hover:bg-[var(--color-bg-hover)] disabled:cursor-not-allowed disabled:opacity-50'

export default function ExportCasesMenu({ projectId, params, compact = false }: ExportCasesMenuProps) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)

  async function run(option: CaseExportOption) {
    setOpen(false)
    if (busy) return
    setBusy(true)
    try {
      const url = option.id === 'excel'
        ? testManagementService.exportCasesExcelUrl(projectId, params)
        : testManagementService.exportCasesV2Url(projectId, option.id, params)
      const response = await api.get<Blob>(url, { responseType: 'blob', suppressToast: true })
      downloadBlob(new Blob([response.data], { type: option.mime }), option.fileName)
    } catch (error) {
      toast.error(await blobErrorSentence(error, EXPORT_FAILED))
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
        disabled={busy}
        className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-sm text-[var(--color-text-muted)] hover:text-[var(--color-text)] border rounded-md transition-colors disabled:cursor-progress disabled:opacity-70"
        style={{ borderColor: 'var(--color-border)' }}
        title={busy ? EXPORT_BUSY_TEXT : EXPORT_MENU_LABEL}
        aria-label="Export"
        aria-haspopup="menu"
        aria-expanded={open}
        data-export-cases=""
      >
        {busy ? <LoadingSpinner size="sm" /> : <FileSpreadsheet aria-hidden="true" className="h-3.5 w-3.5" />}
        {!compact && ' Export'}
      </button>
      <HeaderPopover anchorRef={triggerRef} open={open} onClose={() => setOpen(false)} width={300} ariaLabel={EXPORT_MENU_LABEL}>
        <div className="p-1">
          {CASE_EXPORT_OPTIONS.map((option) => (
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
          <p className="m-0 border-t border-[var(--color-border)] px-2.5 pb-1 pt-1.5 text-xs text-[var(--color-text-faint)]">
            {EXPORT_SCOPE_TEXT}
          </p>
        </div>
      </HeaderPopover>
    </>
  )
}
