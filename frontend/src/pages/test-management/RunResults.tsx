/**
 * TM-5 — every result recorded for a test case of a run, newest first, with
 * its files and defects. Files go on while the run is open: chosen, or dropped
 * on the result. A failed result offers a defect, also after the run is
 * closed. One defect form is open at a time.
 */
import { useState } from 'react'
import { clsx } from 'clsx'
import { Bug, Link2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { refreshPlanRuns } from '@/hooks/useTestManagement'
import type { TestPlanRunItemDetail, TestPlanRunResult } from '@/types/test-management'
import { CreateDefect, LinkDefect, RunDefectList } from './RunDefects'
import { RunFileList } from './RunFiles'
import { AttachButton, useFileDrop } from './StoredFiles'
import { attachFiles } from './fileActions'
import { DROP_TEXT, attachedText, chooseFiles, resultLimits } from './fileModel'
import { fmtDateTime } from './format'
import { ITEM_STATUS_LABELS } from './planRunsModel'
import { RunStatusChip } from './runUi'

type DefectPanel = 'create' | 'link'

interface ResultCardProps {
  item: TestPlanRunItemDetail
  result: TestPlanRunResult
  canExecute: boolean
  /** The run is open and the test case is not somebody else's. */
  canRecord: boolean
  /** Why files that came with the result were not attached. */
  problems: string[]
  panel: DefectPanel | null
  /** A defect form is open on another result. */
  held: boolean
  onPanel: (panel: DefectPanel | null) => void
  onDefectDirty: (dirty: boolean) => void
}

function ResultCard({ item, result, canExecute, canRecord, problems, panel, held, onPanel, onDefectDirty }: ResultCardProps) {
  const [sending, setSending] = useState<string | null>(null)
  const [refused, setRefused] = useState<string[] | null>(null)
  const told = result.steps.filter((step) => step.status !== 'passed' || step.note)
  const limits = resultLimits(item.file_rules)
  const full = result.files.length >= limits.most
  const canAttach = canRecord && !full && sending === null
  const sentences = refused ?? problems

  async function attach(files: File[]) {
    if (files.length === 0) return
    const { accepted, problems: notSent } = chooseFiles(files, result.files.length, limits)
    setRefused(notSent)
    if (accepted.length === 0) return
    const answer = await attachFiles(item.run_id, result.id, accepted, (n) => setSending(accepted.length === 1 ? 'Attaching…' : `Attaching ${n} of ${accepted.length}…`))
    if (answer.added.length) toast.success(attachedText(answer.added.map((one) => one.file_name)))
    setRefused([...notSent, ...answer.problems])
    setSending(null)
    void refreshPlanRuns()
  }
  const { over, handlers } = useFileDrop(canAttach, (files) => void attach(files))
  const offersDefect = canExecute && result.status === 'failed'

  return (
    <li
      className={clsx('flex flex-col gap-2 rounded-md border px-3 py-2 text-sm', over ? 'border-dashed border-[var(--color-accent)] bg-[var(--color-accent-bg-soft)]' : 'border-[var(--color-border)]')}
      data-run-result={result.number} data-drop-over={over ? '' : undefined} {...handlers}
    >
      <div className="flex flex-wrap items-center gap-2">
        <RunStatusChip status={result.status} />
        <span className="text-xs text-[var(--color-text-secondary)]">
          {fmtDateTime(result.recorded_at)}{result.recorded_by_name ? ` by ${result.recorded_by_name}` : ''}
          {result.case_version ? `, v${result.case_version}` : ''}
          {typeof result.duration_minutes === 'number' ? `, ${result.duration_minutes} min` : ''}
        </span>
      </div>
      {result.notes && <p className="m-0 whitespace-pre-line text-[var(--color-text)] [overflow-wrap:anywhere]">{result.notes}</p>}
      {told.length > 0 && (
        <div>
          {told.map((step) => (
            <p key={step.step_number} className="m-0 text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
              Step {step.step_number}: {ITEM_STATUS_LABELS[step.status].toLowerCase()}{step.note ? `. ${step.note}` : ''}
            </p>
          ))}
        </div>
      )}
      <RunFileList runId={item.run_id} files={result.files} editable={canRecord} />
      <RunDefectList runId={item.run_id} resultId={result.id} defects={result.defects} editable={canExecute} />
      {sentences.length > 0 && (
        <div role="alert" className="space-y-1 text-xs text-[var(--ui-danger-ink)]" data-run-file-problems="">
          {sentences.map((sentence) => <p key={sentence} className="m-0 [overflow-wrap:anywhere]">{sentence}</p>)}
        </div>
      )}
      {over ? (
        <p className="m-0 text-xs text-[var(--color-accent-ink)]">{DROP_TEXT}</p>
      ) : (((canRecord && !full) || offersDefect) && panel === null) && (
        <div className="-ml-2 flex flex-wrap items-center gap-1">
          {canRecord && !full && <AttachButton limits={limits} disabled={sending !== null} busyText={sending} onFiles={(files) => void attach(files)} />}
          {offersDefect && !held && (
            <>
              <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1" onClick={() => onPanel('create')}>
                <Bug aria-hidden="true" className="h-3.5 w-3.5" /> Create defect
              </button>
              <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1" onClick={() => onPanel('link')}>
                <Link2 aria-hidden="true" className="h-3.5 w-3.5" /> Link a defect
              </button>
            </>
          )}
        </div>
      )}
      {panel === 'create' && <CreateDefect runId={item.run_id} resultId={result.id} onClose={() => onPanel(null)} onDirty={onDefectDirty} />}
      {panel === 'link' && <LinkDefect runId={item.run_id} resultId={result.id} onClose={() => onPanel(null)} />}
    </li>
  )
}

interface RunResultsProps {
  item: TestPlanRunItemDetail
  canExecute: boolean
  canRecord: boolean
  /** The files that came with the result just recorded and were not attached. */
  notAttached: { resultId: string; problems: string[] } | null
  onDefectDirty: (dirty: boolean) => void
}

export default function RunResults({ item, canExecute, canRecord, notAttached, onDefectDirty }: RunResultsProps) {
  const [open, setOpen] = useState<{ resultId: string; panel: DefectPanel } | null>(null)
  if (item.results.length === 0) return null
  return (
    <section aria-label="Results" className="flex flex-col gap-2">
      <h3 className="m-0 text-sm font-semibold text-[var(--color-text)]">Results</h3>
      <ol className="m-0 list-none space-y-2 pl-0">
        {item.results.map((result) => (
          <ResultCard
            key={result.id} item={item} result={result} canExecute={canExecute} canRecord={canRecord}
            problems={notAttached?.resultId === result.id ? notAttached.problems : []}
            panel={open?.resultId === result.id ? open.panel : null} held={open !== null && open.resultId !== result.id}
            onPanel={(panel) => setOpen(panel ? { resultId: result.id, panel } : null)} onDefectDirty={onDefectDirty}
          />
        ))}
      </ol>
    </section>
  )
}
