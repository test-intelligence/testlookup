/**
 * One test case of a run, in the pane beside the run's list (TM-5): what to
 * do, step by step, at the version the run was started with, and the form that
 * records a result. The result follows from the steps until the tester chooses
 * one; a failed step with another result needs a note. Saving never replaces
 * an earlier result: those stay listed under the form.
 *
 * Typed input asks before the pane moves to another test case or closes
 * (`slot`).
 */
import { useEffect, useId, useState } from 'react'
import { ArrowRight, Check } from 'lucide-react'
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
import type { TestPlanRunItemDetail, TestPlanRunResult } from '@/types/test-management'
import { fmtDateTime } from './format'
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

function EarlierResults({ results }: { results: TestPlanRunResult[] }) {
  if (results.length === 0) return null
  return (
    <section aria-label="Results" className="flex flex-col gap-2">
      <h3 className="m-0 text-sm font-semibold text-[var(--color-text)]">Results</h3>
      <ol className="m-0 list-none space-y-2 pl-0">
        {results.map((result) => {
          const told = result.steps.filter((step) => step.status !== 'passed' || step.note)
          return (
            <li key={result.id} className="rounded-md border border-[var(--color-border)] px-3 py-2 text-sm" data-run-result={result.number}>
              <div className="flex flex-wrap items-center gap-2">
                <RunStatusChip status={result.status} />
                <span className="text-xs text-[var(--color-text-secondary)]">
                  {fmtDateTime(result.recorded_at)}{result.recorded_by_name ? ` by ${result.recorded_by_name}` : ''}
                  {result.case_version ? `, v${result.case_version}` : ''}
                  {typeof result.duration_minutes === 'number' ? `, ${result.duration_minutes} min` : ''}
                </span>
              </div>
              {result.notes && <p className="m-0 mt-1 whitespace-pre-line text-[var(--color-text)] [overflow-wrap:anywhere]">{result.notes}</p>}
              {told.map((step) => (
                <p key={step.step_number} className="m-0 mt-1 text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
                  Step {step.step_number}: {ITEM_STATUS_LABELS[step.status].toLowerCase()}{step.note ? `. ${step.note}` : ''}
                </p>
              ))}
            </li>
          )
        })}
      </ol>
    </section>
  )
}

interface ResultFormProps {
  item: TestPlanRunItemDetail
  /** False: the run is closed, the person may not record results, or the test case is assigned to someone else. */
  canRecord: boolean
  slot: InlineSlot
  /** After a save: the next test case without a result (`Save and next`), or none. */
  onSaved: (nextId: string | null) => void
}

function ResultForm({ item, canRecord, slot, onSaved }: ResultFormProps) {
  const id = useId()
  const [draft, setDraft] = useState<ResultDraft>(EMPTY_DRAFT)
  const [saving, setSaving] = useState<'next' | 'stay' | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const steps = stepOutcomes(draft)
  const status = effectiveStatus(draft)
  const problem = draftProblem(draft)
  const numbers = item.steps.map((step) => step.step_number)

  // A form that goes away takes its typed input with it: nothing left to ask about.
  const { setDirty } = slot
  useEffect(() => () => setDirty(false), [setDirty])

  const change = (next: ResultDraft) => {
    setDraft(next)
    setRefusal(null)
    setDirty(hasInput(next))
  }
  const changeStep = (number: number, patch: Partial<StepDraft>) => change({
    ...draft, steps: { ...draft.steps, [number]: { ...(draft.steps[number] ?? NO_STEP), ...patch } },
  })

  async function save(then: 'next' | 'stay') {
    const body = resultBody(draft)
    if (!body || saving) return
    setSaving(then)
    setRefusal(null)
    try {
      const saved = await testManagementService.recordPlanRunResult(item.run_id, item.id, body)
      toast.success(`Recorded as ${ITEM_STATUS_LABELS[saved.status].toLowerCase()}`)
      if (then === 'next' && !saved.next_not_run_id) toast(ALL_RECORDED)
      slot.close()
      setDraft(EMPTY_DRAFT)
      setSaving(null)
      void refreshPlanRuns()
      onSaved(then === 'next' ? saved.next_not_run_id ?? null : null)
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
            {item.steps.map((step) => {
              const mine = draft.steps[step.step_number] ?? NO_STEP
              return (
                <li key={step.step_number} className="rounded-md border border-[var(--color-border)] px-3 py-2" data-run-step={step.step_number}>
                  <p className="m-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">
                    <span className="mr-1 font-medium text-[var(--color-text-muted)]">{step.step_number}.</span>
                    <span className="whitespace-pre-line">{step.action}</span>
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
            })}
          </ol>
        )}
      </section>
      <Field label="Expected result" text={item.expected_result} />
      {canRecord && (
        <section aria-label="Record a result" className="flex flex-col gap-3 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3" data-run-result-form="">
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
          message="Discard the result you have not saved?" confirmLabel="Discard" cancelLabel="Keep editing"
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
          <ResultForm key={item.id} item={item} canRecord={canRecord} slot={slot} onSaved={(nextId) => { if (nextId) onNext(nextId) }} />
          <EarlierResults results={item.results} />
        </>
      )}
    </DetailPane>
  )
}
