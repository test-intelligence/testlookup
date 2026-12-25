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
 *
 * TM-2 E2: a QA lead with one project chosen also gets **Version history**,
 * every saved version of the same cases (`canExportHistory`; the server asks
 * for QA lead and one project).
 *
 * TM-2 E4: a direct export holds 10,000 cases (50,000 versions). Above that
 * the server answers `export_too_large` and the same selection is exported in
 * the background (`useCaseExportJob`): the menu shows the export in progress
 * and, once it is ready, its Download button. The plain Excel workbook is not
 * written in the background; its all-fields form is, and the toast says so.
 */
import { useRef, useState } from 'react'
import { FileSpreadsheet } from 'lucide-react'
import toast from 'react-hot-toast'
import { HeaderPopover } from '@/components/ui/HeaderPopover'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { api } from '@/services/api'
import { blobErrorDetail, testManagementService } from '@/services/testManagementService'
import { downloadBlob } from '@/utils/download'
import {
  BACKGROUND_BUSY_TEXT,
  BACKGROUND_DOWNLOAD_LABEL,
  BACKGROUND_HEADING,
  BACKGROUND_NEEDS_PROJECT,
  BACKGROUND_STARTED,
  BACKGROUND_STARTED_ALL_FIELDS,
  backgroundFormat,
  exportRefusal,
  isLive,
  isReady,
  statusLine,
} from './caseExportJobModel'
import {
  CASES_HISTORY_HEADING,
  CASES_HISTORY_NOTE,
  HISTORY_EXPORT_FAILED,
  casesHistoryExportOptions,
  type DataExportOption,
} from './dataExportModel'
import {
  CASE_EXPORT_OPTIONS,
  EXPORT_BUSY_TEXT,
  EXPORT_FAILED,
  EXPORT_MENU_LABEL,
  EXPORT_SCOPE_TEXT,
  type CaseExportOption,
} from './exportCasesModel'
import { useCaseExportJob } from './useCaseExportJob'

export interface ExportCasesMenuProps {
  projectId: string | null
  /** The list's filters, as the list read sends them. */
  params?: Record<string, unknown>
  /** Beside the case panel the toolbar is narrow: the icon alone, the name in the tooltip. */
  compact?: boolean
  /** QA lead with one project chosen: also offer the version history of the same cases. */
  canExportHistory?: boolean
}

const ITEM =
  'flex w-full flex-col items-start gap-0.5 rounded px-2.5 py-1.5 text-left hover:bg-[var(--color-bg-hover)] disabled:cursor-not-allowed disabled:opacity-50'

export default function ExportCasesMenu({ projectId, params, compact = false, canExportHistory = false }: ExportCasesMenuProps) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const background = useCaseExportJob(projectId)
  const backgroundLine = statusLine(background.job)
  const preparing = isLive(background.job)

  /** A refused direct export: too large is exported in the background, anything else is said. */
  async function refused(error: unknown, kind: 'cases' | 'history', optionId: string, fallback: string) {
    const refusal = exportRefusal(await blobErrorDetail(error))
    if (refusal.code !== 'export_too_large') {
      toast.error(refusal.message ?? fallback)
      return
    }
    if (!projectId) {
      toast.error(BACKGROUND_NEEDS_PROJECT)
      return
    }
    await background.start(kind, backgroundFormat(optionId), params, optionId === 'excel' ? BACKGROUND_STARTED_ALL_FIELDS : BACKGROUND_STARTED)
  }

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
      await refused(error, 'cases', option.id, EXPORT_FAILED)
    } finally {
      setBusy(false)
    }
  }

  async function runHistory(option: DataExportOption) {
    setOpen(false)
    if (busy) return
    setBusy(true)
    try {
      const file = await testManagementService.downloadDataExport(option.url, option.fileName)
      downloadBlob(new Blob([file.blob], { type: option.mime }), file.fileName)
    } catch (error) {
      await refused(error, 'history', option.id, HISTORY_EXPORT_FAILED)
    } finally {
      setBusy(false)
    }
  }

  function toggle() {
    // Opening the menu is when an export started earlier is looked for.
    if (!open) background.resume()
    setOpen((was) => !was)
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={toggle}
        disabled={busy}
        className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-sm text-[var(--color-text-muted)] hover:text-[var(--color-text)] border rounded-md transition-colors disabled:cursor-progress disabled:opacity-70"
        style={{ borderColor: 'var(--color-border)' }}
        title={busy ? EXPORT_BUSY_TEXT : preparing ? BACKGROUND_BUSY_TEXT : EXPORT_MENU_LABEL}
        aria-label="Export"
        aria-haspopup="menu"
        aria-expanded={open}
        data-export-cases=""
      >
        {busy || preparing ? <LoadingSpinner size="sm" /> : <FileSpreadsheet aria-hidden="true" className="h-3.5 w-3.5" />}
        {!compact && ' Export'}
      </button>
      <HeaderPopover anchorRef={triggerRef} open={open} onClose={() => setOpen(false)} width={300} ariaLabel={EXPORT_MENU_LABEL}>
        <div className="p-1">
          {backgroundLine && (
            <div role="group" aria-label={BACKGROUND_HEADING} data-export-background={background.job?.status ?? ''} className="mb-1 border-b border-[var(--color-border)] px-2.5 pb-2 pt-1">
              <p className="m-0 text-2xs font-semibold uppercase tracking-wide text-[var(--color-text-faint)]">{BACKGROUND_HEADING}</p>
              <p className="m-0 pt-0.5 text-xs text-[var(--color-text-muted)]" role="status">{backgroundLine}</p>
              {isReady(background.job) && (
                <button
                  type="button"
                  className="btn-secondary btn-sm mt-1.5"
                  onClick={() => void background.download()}
                  disabled={background.working}
                  title={background.job?.file_name ?? undefined}
                >
                  {BACKGROUND_DOWNLOAD_LABEL}
                </button>
              )}
            </div>
          )}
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
          {canExportHistory && (
            <div role="group" aria-label={CASES_HISTORY_HEADING} data-export-history="" className="mt-1 border-t border-[var(--color-border)] pt-1">
              <p className="m-0 px-2.5 pb-0.5 pt-1 text-2xs font-semibold uppercase tracking-wide text-[var(--color-text-faint)]">
                {CASES_HISTORY_HEADING}
              </p>
              {casesHistoryExportOptions(projectId, params).map((option) => (
                <button
                  key={option.id}
                  type="button"
                  role="menuitem"
                  data-export-format={option.id}
                  onClick={() => void runHistory(option)}
                  className={ITEM}
                >
                  <span className="text-sm text-[var(--color-text)]">{option.label}</span>
                  <span className="text-xs text-[var(--color-text-muted)]">{option.hint}</span>
                </button>
              ))}
              <p className="m-0 px-2.5 pb-1 pt-0.5 text-xs text-[var(--color-text-faint)]">{CASES_HISTORY_NOTE}</p>
            </div>
          )}
        </div>
      </HeaderPopover>
    </>
  )
}
