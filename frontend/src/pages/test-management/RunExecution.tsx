/**
 * One test case of a run, in the pane beside the run's list (TM-5): what to
 * do, step by step, at the version the run was started with, and the form that
 * records a result. The result follows from the steps until the tester chooses
 * one; a failed step with another result needs a note. Files chosen, dropped
 * or pasted in the form are attached once the result is saved. Saving never
 * replaces an earlier result: those stay listed under the form (`RunResults`).
 *
 * Typed input asks before the pane moves to another test case or closes
 * (`slot`).
 */
import { useCallback, useEffect, useId, useState, type ClipboardEvent } from 'react'
import { clsx } from 'clsx'
import { ArrowRight, Check, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { DetailPane } from '@/components/ui/inPage/DetailPane'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { refreshPlanRunHeader, refreshPlanRuns, usePlanRunItem } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlanRunItemDetail } from '@/types/test-management'
import CaseFiles from './CaseFiles'
import { SharedStepsLabel } from './CaseSteps'
import RunResults from './RunResults'
import { AttachButton, useFileDrop } from './StoredFiles'
import { attachFiles } from './fileActions'
import { DROP_TEXT, PASTE_TEXT, chooseFiles, resultLimits, sizeText } from './fileModel'
import {
  ALL_RECORDED,
  EMPTY_DRAFT,
  ITEM_STATUS_LABELS,
  NO_STEPS,
  STEPS_NOT_SAVED,
  draftProblem,
  effectiveStatus,
  hasInput,
  passRemaining,
  resultBody,
  statusFromSteps,
  stepOutcomes,
  versionText,
  type ResultDraft,
  type StepDraft,
} from './planRunsModel'
import { ResultButtons, RunStatusChip } from './runUi'
import { blocksOf } from './stepsModel'

const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'
const NO_STEP: StepDraft = { status: null, note: '' }

function Field({ label, text }: { label: string; text?: string | null }) {
  if (!text?.trim()) return null
  return (
    <div>
      <p className={`m-0 ${LABEL}`}>{label}</p>
      <p className="m-0 whitespace-pre-line text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">{text}</p>
    </div>
  )
}

interface ResultFormProps {
  item: TestPlanRunItemDetail
  /** False: the run is closed, the person may not record results, or the test case is assigned to someone else. */
  canRecord: boolean
  slot: InlineSlot
  onDirty: (dirty: boolean) => void
  /** After a save: the next test case without a result (`Save and next`), or none; and the files that were not attached. */
  onSaved: (nextId: string | null, notAttached: { resultId: string; problems: string[] } | null) => void
}

function ResultForm({ item, canRecord, slot, onDirty, onSaved }: ResultFormProps) {
  const id = useId()
  const [draft, setDraft] = useState<ResultDraft>(EMPTY_DRAFT)
  const [files, setFiles] = useState<File[]>([])
  const [fileProblems, setFileProblems] = useState<string[]>([])
  const [sending, setSending] = useState<string | null>(null)
  const [saving, setSaving] = useState<'next' | 'stay' | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const steps = stepOutcomes(draft)
  const status = effectiveStatus(draft)
  const problem = draftProblem(draft)
  const numbers = item.steps.map((step) => step.step_number)

  const dirty = hasInput(draft) || files.length > 0
  useEffect(() => { onDirty(dirty) }, [dirty, onDirty])

  const change = (next: ResultDraft) => {
    setDraft(next)
    setRefusal(null)
  }
  const changeStep = (number: number, patch: Partial<StepDraft>) => change({
    ...draft, steps: { ...draft.steps, [number]: { ...(draft.steps[number] ?? NO_STEP), ...patch } },
  })

  const limits = resultLimits(item.file_rules)
  const addFiles = (more: File[]) => {
    if (more.length === 0) return
    const { accepted, problems } = chooseFiles(more, files.length, limits)
    setFiles([...files, ...accepted])
    setFileProblems(problems)
  }
  const { over, handlers } = useFileDrop(canRecord && saving === null, addFiles)
  const paste = (event: ClipboardEvent) => {
    const { files: pasted, types } = event.clipboardData
    // Text copied from a document brings a picture of itself along: the text is what was meant.
    if (pasted.length === 0 || saving !== null || types.includes('text/plain')) return
    event.preventDefault()
    addFiles(Array.from(pasted, (file, at) => (
      // A screenshot has no name of its own; every one is called "image.png".
      file.name === 'image.png' ? new File([file], `screenshot-${files.length + at + 1}.png`, { type: file.type }) : file
    )))
  }

  async function save(then: 'next' | 'stay') {
    const body = resultBody(draft)
    if (!body || saving) return
    setSaving(then)
    setRefusal(null)
    try {
      const saved = await testManagementService.recordPlanRunResult(item.run_id, item.id, body)
      toast.success(`Recorded as ${ITEM_STATUS_LABELS[saved.status].toLowerCase()}`)
      const recorded = saved.results[0]
      const { problems } = files.length
        ? await attachFiles(item.run_id, recorded.id, files, (n) => setSending(`Attaching file ${n} of ${files.length}…`))
        : { problems: [] }
      if (then === 'next' && !saved.next_not_run_id) toast(ALL_RECORDED)
      slot.close()
      setDraft(EMPTY_DRAFT)
      setFiles([])
      setFileProblems([])
      setSending(null)
      setSaving(null)
      void refreshPlanRuns()
      // A file that was not attached is said beside its result, so the pane stays there.
      onSaved(then === 'next' && !problems.length ? saved.next_not_run_id ?? null : null, problems.length ? { resultId: recorded.id, problems } : null)
    } catch (error) {
      setRefusal(errorSentence(error, 'The result could not be recorded. Try again.'))
      void refreshPlanRunHeader(item.run_id)
      setSaving(null)
    }
  }

  return (
    <div className="space-y-4">
      <section aria-label="Steps" className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="m-0 text-sm font-semibold text-[var(--color-text)]">Steps</h3>
          {canRecord && numbers.length > 1 && steps.length < numbers.length && (
            <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1" disabled={saving !== null} onClick={() => change(passRemaining(draft, numbers))}>
              <Check aria-hidden="true" className="h-3.5 w-3.5" /> {steps.length ? 'Pass the other steps' : 'Pass all steps'}
            </button>
          )}
        </div>
        {item.steps.length === 0 ? (
          <p className="m-0 text-sm text-[var(--color-text-muted)]">{item.recorded ? NO_STEPS : STEPS_NOT_SAVED}</p>
        ) : (
          <ol className="m-0 list-none space-y-2 pl-0">
            {blocksOf(item.steps, item.shared_steps).flatMap((block) => block.steps.map((step, at) => {
              const mine = draft.steps[step.step_number] ?? NO_STEP
              return (
                <li key={step.step_number} className="rounded-md border border-[var(--color-border)] px-3 py-2" data-run-step={step.step_number}>
                  {block.shared && at === 0 && <div className="mb-1"><SharedStepsLabel use={block.shared} /></div>}
                  <p className="m-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">
                    <span className="mr-1 font-medium text-[var(--color-text-muted)]">{step.step_number}.</span>
                    <span className="whitespace-pre-wrap">{step.action}</span>
                  </p>
                  {step.expected_result && (
                    <p className="m-0 mt-0.5 whitespace-pre-line text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">Expected: {step.expected_result}</p>
                  )}
                  {canRecord && (
                    <div className="mt-2 space-y-2">
                      <ResultButtons
                        label={`Step ${step.step_number}`} value={mine.status} disabled={saving !== null}
                        onChange={(next) => changeStep(step.step_number, { status: next })}
                      />
                      {mine.status && (
                        <input
                          className="input w-full" aria-label={`Note for step ${step.step_number}`} placeholder="Note (optional)" maxLength={5000}
                          value={mine.note} disabled={saving !== null} onChange={(e) => changeStep(step.step_number, { note: e.target.value })}
                        />
                      )}
                    </div>
                  )}
                </li>
              )
            }))}
          </ol>
        )}
      </section>
      <Field label="Expected result" text={item.expected_result} />
      <CaseFiles files={item.files} labelClassName={`m-0 ${LABEL}`} />
      {canRecord && (
        <section
          aria-label="Record a result" data-run-result-form="" onPaste={paste} {...handlers}
          className={clsx('flex flex-col gap-3 rounded-md border bg-[var(--color-bg-secondary)] p-3', over ? 'border-dashed border-[var(--color-accent)]' : 'border-[var(--color-border)]')}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-[var(--color-text)]">Result</span>
            <ResultButtons
              label="Result" value={draft.status} implied={statusFromSteps(steps)} disabled={saving !== null}
              onChange={(next) => change({ ...draft, status: next })}
            />
            {!draft.status && status && <span className="text-xs text-[var(--color-text-muted)]" data-run-implied="">from the steps</span>}
          </div>
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <label htmlFor={`${id}-notes`} className={LABEL}>Notes</label>
              <textarea
                id={`${id}-notes`} className="input h-16 w-full resize-y" maxLength={20000} value={draft.notes} disabled={saving !== null}
                onChange={(e) => change({ ...draft, notes: e.target.value })}
              />
            </div>
            <div className="w-24">
              <label htmlFor={`${id}-minutes`} className={LABEL}>Minutes</label>
              <input
                id={`${id}-minutes`} className="input w-full" inputMode="numeric" maxLength={6} value={draft.minutes} disabled={saving !== null}
                onChange={(e) => change({ ...draft, minutes: e.target.value })}
              />
            </div>
          </div>
          <div className="space-y-1.5">
            {files.length > 0 && (
              <ul aria-label="Files to attach" className="m-0 flex list-none flex-wrap gap-1.5 pl-0">
                {files.map((file, at) => (
                  <li key={`${at}-${file.name}`} className="inline-flex max-w-full items-center gap-1 rounded border border-[var(--color-border)] py-0.5 pl-2 pr-1 text-xs text-[var(--color-text)]">
                    <span className="truncate" title={file.name}>{file.name}</span>
                    <span className="shrink-0 text-[var(--color-text-muted)]">{sizeText(file.size)}</span>
                    <button
                      type="button" aria-label={`Leave out ${file.name}`} title="Leave out" disabled={saving !== null} onClick={() => setFiles(files.filter((_one, index) => index !== at))}
                      className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-[var(--color-text-muted)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)]"
                    >
                      <X aria-hidden="true" className="h-3 w-3" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <div className="-ml-2 flex flex-wrap items-center gap-1">
              <AttachButton limits={limits} disabled={saving !== null || files.length >= limits.most} busyText={sending} onFiles={addFiles} />
              <span className="ml-2 text-xs text-[var(--color-text-muted)]">{over ? DROP_TEXT : PASTE_TEXT}</span>
            </div>
            {fileProblems.map((sentence) => <p key={sentence} role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{sentence}</p>)}
          </div>
          {(refusal ?? problem) && (
            <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]" data-run-refusal="">{refusal ?? problem}</p>
          )}
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-secondary flex items-center gap-2" disabled={!status || problem !== null || saving !== null} onClick={() => void save('stay')}>
              {saving === 'stay' && <LoadingSpinner size="sm" />} Save
            </button>
            <button type="button" className="btn-primary flex items-center gap-2" disabled={!status || problem !== null || saving !== null} onClick={() => void save('next')}>
              {saving === 'next' ? <LoadingSpinner size="sm" /> : <ArrowRight aria-hidden="true" className="h-4 w-4" />} Save and next
            </button>
          </div>
        </section>
      )}
    </div>
  )
}

interface RunExecutionProps {
  runId: string
  itemId: string
  /** The person may record results (`testplan.execute`); whether the run is open is the item's own answer. */
  canExecute: boolean
  slot: InlineSlot
  title: string
  onClose: () => void
  onNext: (nextId: string) => void
  position?: { index: number; total: number }
  onStepBack?: () => void
  onStepForward?: () => void
  expanded: boolean
  onToggleExpand: () => void
}

export default function RunExecution({
  runId, itemId, canExecute, slot, title, onClose, onNext, position, onStepBack, onStepForward, expanded, onToggleExpand,
}: RunExecutionProps) {
  const { data: item, error, mutate } = usePlanRunItem(runId, itemId)
  const canRecord = canExecute && item?.run_state === 'open' && !item.record_refusal
  const [resultDirty, setResultDirty] = useState(false)
  const [defectDirty, setDefectDirty] = useState(false)
  const [notAttached, setNotAttached] = useState<{ resultId: string; problems: string[] } | null>(null)
  const saved = useCallback((nextId: string | null, problems: typeof notAttached) => {
    setNotAttached(problems)
    if (nextId) onNext(nextId)
  }, [onNext])

  // The pane asks before it goes away with something typed. What goes away with it asks for nothing any more.
  const { setDirty } = slot
  useEffect(() => { setDirty(resultDirty || defectDirty) }, [resultDirty, defectDirty, setDirty])
  useEffect(() => () => setDirty(false), [setDirty])

  // A file dropped beside its target would open in place of the page, and what was typed would be gone.
  useEffect(() => {
    const keep = (event: DragEvent) => { if (event.dataTransfer?.types.includes('Files')) event.preventDefault() }
    window.addEventListener('dragover', keep)
    window.addEventListener('drop', keep)
    return () => {
      window.removeEventListener('dragover', keep)
      window.removeEventListener('drop', keep)
    }
  }, [])

  return (
    <DetailPane
      title={item?.case_title ?? title} slot={slot} onClose={onClose} closeLabel="Close test case" closeTitle="Close (Esc)"
      expanded={expanded} onToggleExpand={onToggleExpand} position={position} onPrev={onStepBack} onNext={onStepForward}
      prevLabel="Previous test case" nextLabel="Next test case" bodyClassName="space-y-4 px-5 py-4" dataAttributes={{ 'data-run-execution': itemId }}
      subtitle={item && (
        <>
          <RunStatusChip status={item.status} />
          <span className="text-xs text-[var(--color-text-muted)]">{versionText(item)}</span>
          {item.suite_name && <span className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">{item.suite_name}</span>}
          {item.assigned_to_name && <span className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">Assigned to {item.assigned_to_name}</span>}
          {item.current_version && (
            <Link className="text-xs text-[var(--color-accent-ink)] hover:underline" to={`/test-management?tab=cases&case=${item.test_case_id}`}>Open the test case</Link>
          )}
        </>
      )}
    >
      {slot.asking && (
        <InlineConfirm
          message={resultDirty || !defectDirty ? 'Discard the result you have not saved?' : 'Discard the defect you have not created?'}
          confirmLabel="Discard" cancelLabel="Keep editing"
          onConfirm={() => slot.answer(true)} onCancel={() => slot.answer(false)} testId="run-result-discard"
        />
      )}
      {error && !item ? (
        <DataUnavailable error={error} onRetry={() => void mutate()} />
      ) : !item ? (
        <div className="flex justify-center py-8"><LoadingSpinner /></div>
      ) : (
        <>
          {canExecute && item.run_state === 'open' && item.record_refusal && (
            <p className="m-0 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]" data-run-held="">
              {item.record_refusal}
            </p>
          )}
          <Field label="Objective" text={item.objective} />
          <Field label="Preconditions" text={item.preconditions} />
          <Field label="Test data" text={item.test_data} />
          <ResultForm key={item.id} item={item} canRecord={canRecord} slot={slot} onDirty={setResultDirty} onSaved={saved} />
          <RunResults item={item} canExecute={canExecute} canRecord={canRecord} notAttached={notAttached} onDefectDirty={setDefectDirty} />
        </>
      )}
    </DetailPane>
  )
}
