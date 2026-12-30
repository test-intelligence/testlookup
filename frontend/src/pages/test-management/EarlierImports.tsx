/**
 * TM-1 I7 — the project's imports, under the Import form: the file, who
 * imported it and when, what came of it, its report, and **Undo** for a QA
 * lead. An import or an undo in progress shows how far it is, whoever started
 * it. Nothing is rendered for a project that has imported nothing.
 */
import { useState } from 'react'
import { Download, Undo2 } from 'lucide-react'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import { usePermissions } from '@/hooks/usePermissions'
import { caseImportService } from '@/services/caseImportService'
import { useAuthStore } from '@/store/authStore'
import type { CaseImport } from '@/types/test-library'
import { downloadBlob } from '@/utils/download'
import { formatCompactDateTime } from '@/utils/formatters'
import {
  ACTION_FAILED,
  CANCEL_IMPORT_LABEL,
  CANCEL_UNDO_LABEL,
  EARLIER_TITLE,
  MORE_IMPORTS_LABEL,
  UNDO_ADMIN_TEXT,
  UNDO_CONFIRM_LABEL,
  UNDO_LABEL,
  importResult,
  isLiveStatus,
  percentDone,
  progressText,
  reportFileName,
  stoppedLine,
  undoProgressText,
  undoQuestion,
  undoneLine,
} from './caseImportModel'
import { serverSentence } from './importCasesModel'
import ImportProgress from './ImportProgress'

export interface EarlierImportsProps {
  items: readonly CaseImport[]
  total: number
  onCancel: (importId: string) => Promise<void>
  onUndo: (importId: string) => Promise<void>
  onMore: () => Promise<void>
}

export default function EarlierImports({ items, total, onCancel, onUndo, onMore }: EarlierImportsProps) {
  const { isQaLead, isAdmin } = usePermissions()
  const me = useAuthStore((state) => state.user?.id)
  const [asking, setAsking] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<{ id: string; message: string } | null>(null)
  if (!items.length) return null

  async function run(id: string, action: () => Promise<void>) {
    setBusy(true)
    setFailed(null)
    try {
      await action()
    } catch (error) {
      setFailed({ id, message: serverSentence(error, ACTION_FAILED) })
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }
  const report = (job: CaseImport) => run(job.id, async () => downloadBlob(await caseImportService.report(job.id), reportFileName(job)))

  return (
    <div className="space-y-2 border-t border-[var(--color-border)] pt-4" data-earlier-imports="">
      <h3 className="m-0 text-sm font-semibold text-[var(--color-text)]">{EARLIER_TITLE}</h3>
      <div className="rounded-md border border-[var(--color-border)]">
        <Table density="dense" className="table-fixed">
          <thead>
            <tr>
              <Th>File</Th>
              <Th>Imported</Th>
              <Th className="w-[42%]">Result</Th>
              <Th className="w-52"><span className="sr-only">Actions</span></Th>
            </tr>
          </thead>
          <tbody>
            {items.map((job) => {
              const live = isLiveStatus(job.status)
              const undoing = job.undo && isLiveStatus(job.undo.status) ? job.undo : null
              const undone = undoneLine(job.undo)
              const stopped = stoppedLine(job)
              const mayCancel = isQaLead || job.requested_by_id === me
              return (
                <Tr key={job.id} interactive={false} data-import-item={job.id} data-status={job.status}>
                  <Td className="min-w-0 align-top font-medium [overflow-wrap:anywhere]">{job.file_name}</Td>
                  <Td className="min-w-0 align-top text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
                    <p className="m-0">{formatCompactDateTime(job.requested_at)}</p>
                    {job.requested_by && <p className="m-0">by {job.requested_by}</p>}
                  </Td>
                  <Td className="min-w-0 space-y-1 align-top [overflow-wrap:anywhere]">
                    {live ? (
                      <ImportProgress
                        text={progressText(job)} percent={percentDone(job)} cancelling={job.cancelling || busy}
                        cancelLabel={CANCEL_IMPORT_LABEL}
                        onCancel={mayCancel ? () => void run(job.id, () => onCancel(job.id)) : undefined}
                      />
                    ) : (
                      <p className="m-0 tabular-nums" data-import-result="">{importResult(job)}</p>
                    )}
                    {stopped && <p className="m-0 text-xs text-[var(--color-text-muted)]" data-import-stopped="">{stopped}</p>}
                    {undoing && (
                      <ImportProgress
                        text={undoProgressText(undoing)} percent={percentDone(undoing)} cancelling={undoing.cancelling || busy}
                        cancelLabel={CANCEL_UNDO_LABEL}
                        onCancel={isQaLead ? () => void run(job.id, () => onCancel(job.id)) : undefined}
                      />
                    )}
                    {undone && <p className="m-0 text-xs text-[var(--color-text-secondary)]" data-import-undone="">{undone}</p>}
                    {asking === job.id && (
                      <InlineConfirm
                        stacked message={undoQuestion(job)} confirmLabel={UNDO_CONFIRM_LABEL} busy={busy}
                        onCancel={() => setAsking(null)} onConfirm={() => void run(job.id, () => onUndo(job.id))}
                      />
                    )}
                    {failed?.id === job.id && (
                      <p role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)]">{failed.message}</p>
                    )}
                    {isQaLead && !isAdmin && job.apply_status && job.can_undo && (
                      <p className="m-0 text-xs text-[var(--color-text-muted)]">{UNDO_ADMIN_TEXT}</p>
                    )}
                  </Td>
                  <Td className="align-top">
                    <span className="flex flex-wrap justify-end gap-1">
                      {!live && (
                        <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" disabled={busy} onClick={() => void report(job)}>
                          <Download aria-hidden="true" className="h-3.5 w-3.5" />
                          Report
                        </button>
                      )}
                      {job.can_undo && isQaLead && (isAdmin || !job.apply_status) && (
                        <button
                          type="button" data-import-undo="" className="btn-ghost btn-sm inline-flex items-center gap-1.5"
                          disabled={busy || asking === job.id} onClick={() => { setFailed(null); setAsking(job.id) }}
                        >
                          <Undo2 aria-hidden="true" className="h-3.5 w-3.5" />
                          {UNDO_LABEL}
                        </button>
                      )}
                    </span>
                  </Td>
                </Tr>
              )
            })}
          </tbody>
        </Table>
      </div>
      {total > items.length && (
        <button type="button" className="btn-ghost btn-sm" disabled={busy} onClick={() => void run('more', onMore)}>{MORE_IMPORTS_LABEL}</button>
      )}
      {failed?.id === 'more' && <p role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)]">{failed.message}</p>}
    </div>
  )
}
