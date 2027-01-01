/**
 * W13 TCL-04 — Import test cases from a CSV, an Excel workbook or a Gherkin feature file, IN THE PAGE
 * (the Cases tab's top slot, `'import'`: one form at a time with New test case
 * and AI Generate; never a dialog).
 *
 * Choosing a file runs the DRY RUN at once (nothing is written): the summary,
 * the header report, outcome chips over a dense preview. **Import N cases**
 * sends the SAME file again with `dry_run=false` (the server re-validates it)
 * and the table then shows what was created, each created row opening its
 * case. A 400 / 413 / 422 renders the server's sentence here (the service
 * passes `suppressToast`).
 *
 * TM-1 I1: **Update existing cases** sends the file in `upsert` mode. A row
 * with an ID is checked against that case's version; the preview then names
 * the fields each row changes and opens to the old and the new value of each,
 * a case that changed after the export is a Conflict (never overwritten), and
 * the button says how many cases it updates and adds. An administrator can also
 * have the file's Status applied. Changing either checks the chosen file again.
 *
 * TM-1 I3: a file above 5 MB, or one the server answers `import_too_large`
 * for, goes through the same two steps in the background (`BackgroundImport`,
 * `useCaseImports`). A check left behind on an earlier visit comes back.
 *
 * TM-1 I4: a file with its own column names or words has them mapped in the
 * page (`ImportMappingStep`), from scratch or from a mapping the project saved,
 * and is checked again with that mapping. The import uses the mapping the shown
 * check was made with, so a mapping changed since then has to be checked first.
 *
 * TM-1 I6: a feature file has no columns to map; its rows are scenarios, numbered by their lines.
 * Several feature files, or a folder of them, are packed into one `.zip` here
 * (`featureArchive`) and go the same way; their rows say which file and line they are from.
 *
 * TM-1 I5: the `.xml` export of TestRail, Zephyr Scale or Xray is read by the server as a sheet whose rows are the
 * export's cases, and so is a qTest workbook. The preview says whose export it is, what the tool's columns were
 * read as and which were not imported; those can be mapped like any column. An update finds a case by its ID in
 * that tool, so the ID and Version help is not shown for it: for an `.xml` file from the start, for a workbook once
 * its check has said that it is qTest's.
 *
 * TM-1 I7: under the form, the project's earlier imports with their report and
 * **Undo** (`EarlierImports`).
 *
 * Every cell is React TEXT (`ImportRows`).
 */
import { useId, useRef, useState, type ChangeEvent } from 'react'
import { Download } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { usePermissions } from '@/hooks/usePermissions'
import { testLibraryService } from '@/services/testLibraryService'
import type { ImportMapping, ImportMappingReport, ImportMode, TestCaseImportResponse } from '@/types/test-library'
import { downloadBlob } from '@/utils/download'
import {
  IMPORT_ACCEPT,
  IMPORT_APPLY_FAILED,
  IMPORT_APPLYING_TEXT,
  IMPORT_CHECK_FAILED,
  IMPORT_CHECKING_TEXT,
  IMPORT_LIMITS_TEXT,
  IMPORT_LIMITS_TEXT_STATUS,
  IMPORT_LIMITS_TEXT_UPSERT,
  IMPORT_MODE_LEGEND,
  IMPORT_MODE_OPTIONS,
  IMPORT_STATUS_HINT,
  IMPORT_STATUS_LABEL,
  IMPORT_TITLE,
  IMPORT_TITLE_ID,
  IMPORT_UPSERT_TEXT,
  TEMPLATE_FILE_NAME,
  TEMPLATE_LINK_TEXT,
  applyLabel,
  filterRows,
  countedAs,
  importToast,
  isArchive,
  isFeatureFile,
  isToolExport,
  outcomeChips,
  resultLine,
  serverSentence,
  summaryLine,
  templateCsv,
  type ImportOutcomeFilter,
} from './importCasesModel'
import BackgroundImport from './BackgroundImport'
import { FILES_NOT_READ_TEXT, FOLDER_LABEL, fileToCheck, type FileToCheck } from './featureArchive'
import EarlierImports from './EarlierImports'
import ImportMappingStep from './ImportMappingStep'
import ImportRows from './ImportRows'
import { DIRECT_MAX_BYTES, DISCARD_LABEL, UPLOADING_TEXT, isLiveStatus, modeOf, refusalCode } from './caseImportModel'
import { newFoldersLine } from './folderModel'
import {
  FILE_AGAIN_TEXT,
  MAP_TITLE,
  NO_TITLE_CODE,
  SAVED_LABEL,
  SAVED_NONE,
  mappingArgument,
  needsMapping,
  readAsLines,
  refusedReport,
} from './importMappingModel'
import { useCaseImports } from './useCaseImports'
import { useImportMappings } from './useImportMappings'

export interface ImportCasesSectionProps {
  projectId: string
  slot: InlineSlot<'create' | 'ai' | 'import' | 'folders'>
  onClose: () => void
  /** After an apply that created or updated at least one case (the host refreshes the cases roll AND health); the argument is how many. */
  onImported: (changed: number) => void
  onOpenCase: (caseId: string) => void
}

/** What a check is made with; anything left out stays as it is in the form. */
interface CheckWith {
  mode?: ImportMode
  applyStatus?: boolean
  mapping?: ImportMapping
}

type Phase = 'idle' | 'checking' | 'uploading' | 'preview' | 'applying' | 'applied'

export default function ImportCasesSection({ projectId, slot, onClose, onImported, onOpenCase }: ImportCasesSectionProps) {
  const inputId = useId()
  const [file, setFile] = useState<File | null>(null)
  // "14 feature files from the folder checkout": what the file in hand was packed from, when it was.
  const [packed, setPacked] = useState<string | null>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const [phase, setPhase] = useState<Phase>('idle')
  const [result, setResult] = useState<TestCaseImportResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<ImportOutcomeFilter>('all')
  const [mode, setMode] = useState<ImportMode>('create')
  const { isAdmin } = usePermissions()
  const [applyStatus, setApplyStatus] = useState(false)
  const [stepping, setStepping] = useState(false)
  const mapping = useImportMappings(projectId)
  // What a direct check, or its refusal, said about the file's columns. It stays while the same file is checked again.
  const [report, setReport] = useState<ImportMappingReport | null>(null)
  // Whether the mapping step is open; null: by itself, for a file that needs it. A changed mapping keeps it open.
  const [mappingOpen, setMappingOpen] = useState<boolean | null>(null)
  // A second file chosen while the first is still being checked: only the latest answer counts.
  const ticket = useRef(0)
  const imports = useCaseImports(projectId, onImported)
  // The background job is what the section shows, unless a file is in hand for a direct import.
  const job = phase === 'idle' ? imports.current : null

  /** The large file's own way: store it and let a worker check it. */
  async function checkInBackground(next: File, as: ImportMode, withStatus: boolean, read: ImportMapping, mine: number) {
    setPhase('uploading')
    setReport(null)
    try {
      await imports.start(next, as, withStatus, ...mappingArgument(read))
      if (mine !== ticket.current) return
      // The server has the file: closing the form now loses nothing.
      slot.setDirty(false)
    } catch (err) {
      if (mine !== ticket.current) return
      setError(serverSentence(err, IMPORT_CHECK_FAILED))
    }
    setPhase('idle')
  }

  async function check(next: File, { mode: as = mode, applyStatus: withStatus = applyStatus, mapping: read = mapping.draft }: CheckWith = {}) {
    const mine = ++ticket.current
    mapping.markSent(read)
    setFile(next)
    setResult(null)
    setError(null)
    setFilter('all')
    imports.dismiss()
    if (next.size > DIRECT_MAX_BYTES) return checkInBackground(next, as, withStatus, read, mine)
    setPhase('checking')
    try {
      const answer = await testLibraryService.importCases(projectId, next, true, as, withStatus, ...mappingArgument(read))
      if (mine !== ticket.current) return
      setResult(answer)
      setReport(answer.mapping_report ?? null)
      setPhase('preview')
    } catch (err) {
      if (mine !== ticket.current) return
      if (refusalCode(err) === 'import_too_large') return checkInBackground(next, as, withStatus, read, mine)
      setReport((was) => refusedReport(err) ?? was)
      setError(serverSentence(err, IMPORT_CHECK_FAILED))
      setPhase('idle')
    }
  }

  async function apply() {
    if (!file || !result || phase !== 'preview') return
    const mine = ++ticket.current
    setError(null)
    setPhase('applying')
    try {
      const answer = await testLibraryService.importCases(projectId, file, false, mode, applyStatus, ...mappingArgument(mapping.sent))
      if (mine !== ticket.current) return
      setResult(answer)
      setFilter('all')
      setPhase('applied')
      // Nothing typed is left to lose: closing now must not ask.
      slot.setDirty(false)
      const created = answer.summary.created ?? 0
      const updated = answer.summary.updated ?? 0
      if (created + updated > 0) {
        toast.success(importToast(created, updated))
        onImported(created + updated)
        imports.reload()
      }
    } catch (err) {
      if (mine !== ticket.current) return
      setError(serverSentence(err, IMPORT_APPLY_FAILED))
      setPhase('preview')
    }
  }

  /** A step of the background job; the server's refusal is shown in the section. */
  async function step(action: () => Promise<void>) {
    setError(null)
    setStepping(true)
    try {
      await action()
    } catch (err) {
      setError(serverSentence(err, IMPORT_APPLY_FAILED))
    } finally {
      setStepping(false)
    }
  }

  /** The mode decides what every row means, so the chosen file is checked again under the new one. */
  function onModeChange(next: ImportMode) {
    if (next === mode) return
    setMode(next)
    if (file) void check(file, { mode: next })
  }

  function onStatusChange(next: boolean) {
    setApplyStatus(next)
    if (file) void check(file, { applyStatus: next })
  }

  function checkChosen(next: FileToCheck) {
    setPacked(next.packed)
    // Another file has its own columns: only a saved mapping is kept for it.
    setReport(null)
    setMappingOpen(null)
    void check(next.file, { mapping: mapping.choose(mapping.chosen) })
  }

  function notChecked(why: string) {
    setFile(null)
    setResult(null)
    setPhase('idle')
    setError(why)
  }

  function onFilesChosen(event: ChangeEvent<HTMLInputElement>, folder: boolean) {
    const files = Array.from(event.target.files ?? [])
    // The same folder can be chosen again: the browser reports no change for an input that still holds it.
    if (folder) event.target.value = ''
    if (!files.length) return
    if (!folder && files.length === 1) return checkChosen({ file: files[0], packed: null })
    // Several feature files, or a folder: they are packed into one file first.
    const mine = ++ticket.current
    setPacked(null)
    setError(null)
    fileToCheck(files, folder).then(
      (next) => {
        if (mine !== ticket.current) return
        if (typeof next === 'string') notChecked(next)
        else checkChosen(next)
      },
      () => { if (mine === ticket.current) notChecked(FILES_NOT_READ_TEXT) },
    )
  }

  function onSavedMappingChange(id: string) {
    const read = mapping.choose(mapping.saved.find((one) => one.id === id) ?? null)
    if (file) void check(file, { mapping: read })
  }

  const applied = phase === 'applied'
  const rows = result?.rows ?? []
  const createCount = result?.dry_run ? result.summary.create : 0
  const updateCount = result?.dry_run && mode === 'upsert' ? result.summary.update ?? 0 : 0
  const jobLive = isLiveStatus(job?.status)
  const busy = phase === 'checking' || phase === 'uploading' || phase === 'applying' || jobLive || stepping
  // A check found on return has no file here: it says what it was started with, and is not checked again.
  const adopted = job && !file ? job : null
  // Whose export a check took the chosen file for. A workbook is only known as a tool's once it was checked; the
  // report of that check stays while the same file is checked again under another mode.
  const checkedTool = (adopted ? adopted.mapping_report?.tool : report?.tool) ?? null
  const shownMode = adopted ? modeOf(adopted) : mode
  const shownStatus = adopted ? adopted.apply_status : applyStatus

  const jobReport = job && job.kind === 'check' && !jobLive ? job.mapping_report ?? null : null
  // Without the file in hand its mapping cannot be tried.
  const columns = file && !applied && phase !== 'applying' ? report ?? jobReport : null
  const showMapping = columns !== null && (mapping.unsent || (mappingOpen ?? needsMapping(columns)))
  const mapButton = columns && !showMapping && (
    <div className="pt-1.5">
      <button type="button" data-import-map-open="" className="btn-secondary btn-sm" disabled={busy} onClick={() => setMappingOpen(true)}>{MAP_TITLE}</button>
    </div>
  )

  const footer = job?.status === 'checked' ? (
    <>
      <button type="button" className="btn-secondary" disabled={stepping} onClick={imports.dismiss}>{DISCARD_LABEL}</button>
      <button
        type="button" data-import-apply="" className="btn-primary inline-flex items-center gap-2"
        disabled={stepping || mapping.unsent || job.summary.create + (job.summary.update ?? 0) === 0}
        onClick={() => void step(imports.apply)}
      >
        {stepping && <LoadingSpinner size="sm" />}
        {applyLabel(job.summary.create, job.summary.update ?? 0)}
      </button>
    </>
  ) : applied || job ? (
    <button type="button" className="btn-secondary" onClick={onClose}>{jobLive ? 'Close' : 'Done'}</button>
  ) : (
    <>
      <button type="button" className="btn-secondary" onClick={onClose} disabled={phase === 'applying'}>Cancel</button>
      {result && (
        <button
          type="button"
          data-import-apply=""
          className="btn-primary inline-flex items-center gap-2"
          disabled={phase !== 'preview' || mapping.unsent || createCount + updateCount === 0}
          onClick={() => void apply()}
        >
          {phase === 'applying' && <LoadingSpinner size="sm" />}
          {phase === 'applying' ? IMPORT_APPLYING_TEXT : applyLabel(createCount, updateCount)}
        </button>
      )}
    </>
  )

  return (
    <InlineFormSection
      title={IMPORT_TITLE}
      titleId={IMPORT_TITLE_ID}
      onClose={onClose}
      canClose={phase !== 'applying'}
      slot={slot}
      busy={busy}
      dataAttributes={{ 'data-tm-import': '' }}
      footer={footer}
    >
      <div className="space-y-3">
        {/* No `m-0` here or on the help line: it would cancel the wrapper's `space-y-3` gap below them. */}
        <fieldset className="mx-0 flex min-w-0 flex-col gap-1.5 border-0 p-0" data-import-mode={shownMode}>
          <legend className="mb-1.5 p-0 text-sm font-medium text-[var(--color-text)]">{IMPORT_MODE_LEGEND}</legend>
          {IMPORT_MODE_OPTIONS.map((option) => (
            <label key={option.id} className="flex items-start gap-2 text-sm text-[var(--color-text)]">
              <input
                type="radio"
                name={`${inputId}-mode`}
                value={option.id}
                checked={shownMode === option.id}
                disabled={busy || adopted !== null}
                onChange={() => onModeChange(option.id)}
                className="mt-0.5"
              />
              <span className="flex min-w-0 flex-col">
                <span>{option.label}</span>
                <span className="text-xs text-[var(--color-text-muted)]">{option.hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {shownMode === 'upsert' && !isFeatureFile(file?.name ?? adopted?.file_name) && !isToolExport(file?.name ?? adopted?.file_name, checkedTool) && (
          <p data-import-upsert-help="" className="mx-0 text-xs text-[var(--color-text-muted)]">{IMPORT_UPSERT_TEXT}</p>
        )}
        {isAdmin && (
          <label className="flex items-start gap-2 text-sm text-[var(--color-text)]" data-import-status-option="">
            <input
              type="checkbox" checked={shownStatus} disabled={busy || adopted !== null} className="mt-0.5"
              onChange={(event) => onStatusChange(event.target.checked)}
            />
            <span className="flex min-w-0 flex-col">
              <span>{IMPORT_STATUS_LABEL}</span>
              <span className="text-xs text-[var(--color-text-muted)]">{IMPORT_STATUS_HINT}</span>
            </span>
          </label>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <label htmlFor={inputId} className="text-sm font-medium text-[var(--color-text)]">File</label>
          <input
            id={inputId}
            type="file"
            accept={IMPORT_ACCEPT}
            multiple
            data-import-file=""
            onChange={(event) => onFilesChosen(event, false)}
            disabled={busy}
            className="min-w-0 text-sm text-[var(--color-text-secondary)]"
          />
          {/* A folder of feature files: every .feature file under it is imported. */}
          <input
            ref={folderInput} type="file" hidden data-import-folder-input="" disabled={busy}
            onChange={(event) => onFilesChosen(event, true)} {...{ webkitdirectory: '' }}
          />
          <button type="button" data-import-folder="" className="btn-secondary btn-sm" disabled={busy} onClick={() => folderInput.current?.click()}>
            {FOLDER_LABEL}
          </button>
          <button
            type="button"
            data-import-template=""
            className="btn-ghost btn-sm inline-flex items-center gap-1.5"
            onClick={() => downloadBlob(new Blob([templateCsv()], { type: 'text/csv;charset=utf-8' }), TEMPLATE_FILE_NAME)}
          >
            <Download aria-hidden="true" className="h-3.5 w-3.5" />
            {TEMPLATE_LINK_TEXT}
          </button>
        </div>
        {mapping.saved.length > 0 && !adopted && !isFeatureFile(file?.name) && (
          <div className="flex flex-wrap items-center gap-3">
            <label htmlFor={`${inputId}-mapping`} className="text-sm font-medium text-[var(--color-text)]">{SAVED_LABEL}</label>
            <select
              id={`${inputId}-mapping`} data-import-saved-mapping="" className="input !w-72 !py-1" disabled={busy}
              value={mapping.chosen?.id ?? ''} onChange={(event) => onSavedMappingChange(event.target.value)}
            >
              <option value="">{SAVED_NONE}</option>
              {mapping.saved.map((one) => <option key={one.id} value={one.id}>{one.name}</option>)}
            </select>
          </div>
        )}
        {packed && file && (
          <p data-import-packed="" className="text-sm text-[var(--color-text)]">{packed}</p>
        )}
        <p className="text-xs text-[var(--color-text-muted)]">
          {shownStatus ? IMPORT_LIMITS_TEXT_STATUS : shownMode === 'upsert' ? IMPORT_LIMITS_TEXT_UPSERT : IMPORT_LIMITS_TEXT}
        </p>
        {(phase === 'checking' || phase === 'uploading') && (
          <div role="status" className="flex items-center gap-2 text-sm text-[var(--color-text-muted)]">
            <LoadingSpinner size="sm" />
            {phase === 'uploading' ? UPLOADING_TEXT : IMPORT_CHECKING_TEXT}
          </div>
        )}
        {error && (
          <p role="alert" data-import-error="" className="m-0 text-sm text-[var(--ui-danger-ink)]">{error}</p>
        )}
        {adopted?.error_code === NO_TITLE_CODE && <p className="m-0 text-sm text-[var(--color-text)]">{FILE_AGAIN_TEXT}</p>}
        {columns && showMapping && (
          <ImportMappingStep
            projectId={projectId} report={columns} draft={mapping.draft} unsent={mapping.unsent} busy={busy}
            chosen={mapping.chosen} onCheck={() => { if (file) void check(file) }} onHide={() => setMappingOpen(false)}
            onChange={(next) => {
              // It stays open after the next check, where it can be saved.
              setMappingOpen(true)
              mapping.setDraft(next)
            }}
            onSaved={async (view) => {
              mapping.keep(view)
              await mapping.reload()
            }}
          />
        )}
        {result && (
          <div className="space-y-2" data-import-preview={applied ? 'applied' : 'dry-run'}>
            <p data-import-summary="" className="m-0 text-sm font-medium text-[var(--color-text)]">
              {applied
                ? resultLine(result.summary, mode, result.apply_status, countedAs(result.format, result.file_name))
                : summaryLine(result.summary, mode, countedAs(result.format, result.file_name))}
            </p>
            <ImportRows
              format={result.format}
              archive={isArchive(result.file_name)}
              tool={result.mapping_report?.tool}
              headers={result.headers}
              mapped={readAsLines(result, applied)}
              mapping={mapButton}
              newFolders={newFoldersLine(result.new_folders, applied)}
              chips={outcomeChips(rows, applied, mode)}
              filter={filter}
              onFilter={setFilter}
              rows={filterRows(rows, filter)}
              onOpenCase={onOpenCase}
            />
          </div>
        )}
        {job && (
          <BackgroundImport
            job={job} mapping={mapButton} onOpenCase={onOpenCase} onError={setError}
            onCancel={() => void step(() => imports.cancel(job.id))}
          />
        )}
        <EarlierImports
          items={jobLive ? imports.items.filter((one) => one.id !== job?.id) : imports.items}
          total={imports.total} onCancel={imports.cancel} onUndo={imports.undo} onMore={imports.more}
        />
      </div>
    </InlineFormSection>
  )
}
