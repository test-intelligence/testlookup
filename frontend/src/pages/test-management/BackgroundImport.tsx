/**
 * TM-1 I3 — a large file in the Import section: its check while a worker reads
 * it, the preview it leaves (the same chips and table as a direct import, the
 * rows page by page), and the import itself. The section's footer holds the
 * buttons that move it on.
 */
import { useEffect, useState, type ReactNode } from 'react'
import { Download } from 'lucide-react'
import { caseImportService } from '@/services/caseImportService'
import type { CaseImport, ImportRowResult } from '@/types/test-library'
import { downloadBlob } from '@/utils/download'
import {
  CANCEL_CHECK_LABEL,
  CANCEL_IMPORT_LABEL,
  IMPORT_ROWS_PAGE,
  LEAVE_CHECK_TEXT,
  LEAVE_IMPORT_TEXT,
  MORE_ROWS_LABEL,
  REPORT_LABEL,
  ROWS_FAILED,
  isLiveStatus,
  modeOf,
  percentDone,
  progressText,
  reportFileName,
  stoppedLine,
  summaryChips,
} from './caseImportModel'
import { newFoldersLine } from './folderModel'
import { readAsLines } from './importMappingModel'
import { countedAs, isArchive, resultLine, serverSentence, summaryLine, type ImportOutcomeFilter } from './importCasesModel'
import ImportProgress from './ImportProgress'
import ImportRows from './ImportRows'

export interface BackgroundImportProps {
  job: CaseImport
  /** TM-1 I4: under the unknown columns, the button that opens their mapping. */
  mapping?: ReactNode
  onCancel: () => void
  onOpenCase: (caseId: string) => void
  onError: (message: string) => void
}

/** The rows of a finished check or import, one page at a time. */
function JobRows({ job, mapping, onOpenCase, onError }: Omit<BackgroundImportProps, 'onCancel'>) {
  const applied = job.kind === 'import'
  const [rows, setRows] = useState<ImportRowResult[]>([])
  const [next, setNext] = useState<number | null>(null)
  // The page that is asked for; two chips pressed one after the other: only the latest answer counts.
  const [asked, setAsked] = useState<{ outcome: ImportOutcomeFilter; after: number }>({ outcome: 'all', after: 0 })
  const [loading, setLoading] = useState(true)
  const ask = (outcome: ImportOutcomeFilter, after: number) => {
    setLoading(true)
    setAsked({ outcome, after })
  }
  useEffect(() => {
    let left = false
    const { outcome, after } = asked
    caseImportService.rows(job.id, IMPORT_ROWS_PAGE, after, outcome === 'all' ? undefined : outcome).then((page) => {
      if (left) return
      setRows((was) => (after ? [...was, ...page.rows] : page.rows))
      setNext(page.next_after)
      setLoading(false)
    }, (error) => {
      if (left) return
      onError(serverSentence(error, ROWS_FAILED))
      setLoading(false)
    })
    return () => { left = true }
  }, [job.id, asked, onError])

  return (
    <ImportRows
      format={job.format}
      archive={isArchive(job.file_name)}
      tool={job.mapping_report?.tool}
      headers={job.headers}
      mapped={readAsLines(job, applied)}
      mapping={mapping}
      newFolders={newFoldersLine(job.new_folders, applied, job.new_folders_count)}
      chips={summaryChips(job, applied)}
      filter={asked.outcome}
      onFilter={(chosen) => ask(chosen, 0)}
      rows={rows}
      onOpenCase={onOpenCase}
      after={next !== null && (
        <button type="button" className="btn-ghost btn-sm" disabled={loading} onClick={() => ask(asked.outcome, next)}>{MORE_ROWS_LABEL}</button>
      )}
    />
  )
}

export default function BackgroundImport({ job, mapping, onCancel, onOpenCase, onError }: BackgroundImportProps) {
  const check = job.kind === 'check'
  if (isLiveStatus(job.status)) {
    return (
      <div className="space-y-2" data-import-job={job.status}>
        <p className="m-0 text-sm font-medium text-[var(--color-text)] [overflow-wrap:anywhere]">{job.file_name}</p>
        <ImportProgress
          text={progressText(job)}
          percent={check ? null : percentDone(job)}
          cancelLabel={check ? CANCEL_CHECK_LABEL : CANCEL_IMPORT_LABEL}
          onCancel={onCancel}
          cancelling={job.cancelling}
        />
        <p className="m-0 text-xs text-[var(--color-text-muted)]">{check ? LEAVE_CHECK_TEXT : LEAVE_IMPORT_TEXT}</p>
      </div>
    )
  }
  const stopped = stoppedLine(job)
  // A check that stopped has no rows worth showing, only the reason.
  const failedCheck = check && job.status !== 'checked'
  return (
    <div className="space-y-2" data-import-job={job.status} data-import-preview={check ? 'dry-run' : 'applied'}>
      <p className="m-0 text-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{job.file_name}</p>
      {stopped && (
        <p
          role="alert" data-import-error=""
          className={`m-0 text-sm ${job.status === 'failed' ? 'text-[var(--ui-danger-ink)]' : 'text-[var(--color-text)]'}`}
        >
          {stopped}
        </p>
      )}
      {!failedCheck && (
        <>
          <p data-import-summary="" className="m-0 text-sm font-medium text-[var(--color-text)]">
            {check
              ? summaryLine(job.summary, modeOf(job), countedAs(job.format, job.file_name))
              : resultLine(job.summary, modeOf(job), job.apply_status, countedAs(job.format, job.file_name))}
          </p>
          <JobRows key={`${job.kind}-${job.status}`} job={job} mapping={mapping} onOpenCase={onOpenCase} onError={onError} />
          <button
            type="button" data-import-report="" className="btn-ghost btn-sm inline-flex items-center gap-1.5"
            onClick={() => {
              caseImportService.report(job.id).then(
                (file) => downloadBlob(file, reportFileName(job)),
                (error) => onError(serverSentence(error, ROWS_FAILED)),
              )
            }}
          >
            <Download aria-hidden="true" className="h-3.5 w-3.5" />
            {REPORT_LABEL}
          </button>
        </>
      )}
    </div>
  )
}
