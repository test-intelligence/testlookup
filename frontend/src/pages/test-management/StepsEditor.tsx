/** The steps of a test case or of a template, one block each: written, moved, removed and added. */
import { useId } from 'react'
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { addStep, moveStep, removeStep, updateStep, type StepForm } from './caseEditModel'

const ICON_BUTTON =
  'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--color-border)] ' +
  'text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] ' +
  'disabled:opacity-40 disabled:pointer-events-none'

export default function StepsEditor({ steps, onChange, onButton }: {
  steps: StepForm[]
  onChange: (change: (steps: StepForm[]) => StepForm[]) => void
  /** Adding, moving or removing a step types nothing: the form reports it as an edit itself. */
  onButton: () => void
}) {
  const id = useId()
  const press = (change: (steps: StepForm[]) => StepForm[]) => () => { onChange(change); onButton() }
  return (
    <fieldset className="m-0 min-w-0 border-0 p-0">
      <legend className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]">Steps</legend>
      <div className="space-y-2">
        {steps.length === 0 && <p className="m-0 text-xs text-[var(--color-text-muted)]">No steps yet.</p>}
        {steps.map((step, index) => {
          const n = index + 1
          return (
            <div key={step.key} data-edit-step={n} className="rounded-lg bg-[var(--color-bg-secondary)] p-2">
              <div className="flex items-center gap-1.5">
                <span className="mr-auto text-xs font-medium text-[var(--color-text-muted)]">#{n}</span>
                <button
                  type="button" aria-label={`Move step ${n} up`} title="Move up" className={ICON_BUTTON}
                  disabled={index === 0} onClick={press((all) => moveStep(all, index, -1))}
                >
                  <ArrowUp aria-hidden="true" className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button" aria-label={`Move step ${n} down`} title="Move down" className={ICON_BUTTON}
                  disabled={index === steps.length - 1} onClick={press((all) => moveStep(all, index, 1))}
                >
                  <ArrowDown aria-hidden="true" className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button" aria-label={`Remove step ${n}`} title="Remove" className={ICON_BUTTON}
                  onClick={press((all) => removeStep(all, index))}
                >
                  <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
                </button>
              </div>
              <label htmlFor={`${id}-${step.key}-action`} className="mt-1.5 block text-2xs text-[var(--color-text-muted)]">Action</label>
              <textarea
                id={`${id}-${step.key}-action`} aria-label={`Step ${n} action`} className="input mt-0.5 w-full h-14 resize-y text-sm"
                value={step.action} onChange={(e) => onChange((all) => updateStep(all, index, 'action', e.target.value))}
              />
              <label htmlFor={`${id}-${step.key}-expected`} className="mt-1.5 block text-2xs text-[var(--color-text-muted)]">Expected result</label>
              <textarea
                id={`${id}-${step.key}-expected`} aria-label={`Step ${n} expected result`} className="input mt-0.5 w-full h-14 resize-y text-sm"
                value={step.expected_result} onChange={(e) => onChange((all) => updateStep(all, index, 'expected_result', e.target.value))}
              />
            </div>
          )
        })}
      </div>
      <button
        type="button"
        className="mt-2 inline-flex items-center gap-1 text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)]"
        onClick={press(addStep)}
      >
        <Plus aria-hidden="true" className="h-3 w-3" /> Add step
      </button>
      <p className="m-0 mt-1 text-2xs text-[var(--color-text-muted)]">A step without an action is left out when you save.</p>
    </fieldset>
  )
}
