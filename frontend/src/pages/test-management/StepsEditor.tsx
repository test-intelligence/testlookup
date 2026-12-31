/**
 * The steps of a test case or of a template: written, moved, removed and
 * added, one block each, and shared steps (TM-6 L2) put in from a list. Shared
 * steps read as they are; they move and go as one.
 */
import { useId, useState, type ComponentProps } from 'react'
import { ArrowDown, ArrowUp, Plus, Trash2, Unlink } from 'lucide-react'
import { useSharedStepsList } from '@/hooks/useSharedSteps'
import { sharedStepsService } from '@/services/sharedStepsService'
import { errorSentence } from '@/services/testCaseEditingService'
import { useCaseContent } from './caseContent'
import {
  addShared, addStep, moveStep, removeStep, rowBlocks, unlinkShared, updateShared, updateStep, type SharedStepsText, type StepForm,
} from './stepsModel'
import { NOT_READ, REMOVED_TEXT, optionText, versionText } from './sharedStepsModel'

type Change = (steps: StepForm[]) => StepForm[]

const ICON_BUTTON =
  'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--color-border)] ' +
  'text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] ' +
  'disabled:opacity-40 disabled:pointer-events-none'
const TEXT_BUTTON = 'inline-flex items-center gap-1 text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] disabled:opacity-50'
const ICON = 'h-3.5 w-3.5'

/** One line to type in. Text that came with several, as an imported step with a table does, keeps them. */
function StepLine({ onChange, ...box }: Pick<ComponentProps<'input'>, 'aria-label' | 'placeholder'> & {
  value: string
  onChange: (event: { target: { value: string } }) => void
}) {
  const [several] = useState(() => box.value.includes('\n'))
  return several
    ? <textarea {...box} onChange={onChange} className="input h-14 min-w-0 flex-1 resize-y text-xs" />
    : <input {...box} onChange={onChange} className="input min-w-0 flex-1 text-xs" />
}

/** Up, down and remove, for a step or for shared steps. */
function BlockButtons({ what, first, last, onMove, onRemove }: {
  what: string
  first: boolean
  last: boolean
  onMove: (direction: -1 | 1) => void
  onRemove: () => void
}) {
  return (
    <>
      <button type="button" aria-label={`Move ${what} up`} title="Move up" className={ICON_BUTTON} disabled={first} onClick={() => onMove(-1)}>
        <ArrowUp aria-hidden="true" className={ICON} />
      </button>
      <button type="button" aria-label={`Move ${what} down`} title="Move down" className={ICON_BUTTON} disabled={last} onClick={() => onMove(1)}>
        <ArrowDown aria-hidden="true" className={ICON} />
      </button>
      <button type="button" aria-label={`Remove ${what}`} title="Remove" className={ICON_BUTTON} onClick={onRemove}>
        <Trash2 aria-hidden="true" className={ICON} />
      </button>
    </>
  )
}

export default function StepsEditor({ projectId, steps, onChange, onButton, columns = 1, legend = 'Steps', addLabel = 'Add step', canShare = true }: {
  /** Whose shared steps can be added. */
  projectId: string | null
  steps: StepForm[]
  onChange: (change: Change) => void
  /** Adding, moving or removing a step types nothing: the form reports it as an edit itself. */
  onButton: () => void
  /** 2: action and expected result side by side, one line each. */
  columns?: 1 | 2
  legend?: string
  addLabel?: string
  /** False: the steps of shared steps themselves. */
  canShare?: boolean
}) {
  const id = useId()
  const { sharedSteps } = useCaseContent()
  const offered = sharedSteps && canShare
  const { data: shared } = useSharedStepsList(projectId, offered)
  const [reading, setReading] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const press = (change: Change) => () => { setProblem(null); onChange(change); onButton() }

  /** Shared steps are read when they are put in, so the form has the text of the version it names. */
  async function read(sharedId: string, change: (text: SharedStepsText) => Change) {
    setReading(sharedId)
    setProblem(null)
    try {
      const text = await sharedStepsService.get(sharedId)
      onChange(change(text))
      onButton()
    } catch (error) {
      setProblem(errorSentence(error, NOT_READ))
    }
    setReading(null)
  }

  const blocks = rowBlocks(steps)
  return (
    <fieldset className="min-w-0">
      <legend className="mb-1 block text-xs font-medium text-[var(--color-text-secondary)]">{legend}</legend>
      <div className="space-y-2">
        {steps.length === 0 && <p className="m-0 text-xs text-[var(--color-text-muted)]">No steps yet.</p>}
        {blocks.map((block, at) => {
          const first = at === 0
          const last = at === blocks.length - 1
          const index = block.start
          const n = index + 1
          const [step] = block.steps
          const move = (direction: -1 | 1) => press((all) => moveStep(all, index, direction))()
          const remove = press((all) => removeStep(all, index))
          if (step.shared) {
            const use = step.shared
            const what = `shared steps ${use.name}`
            const newest = use.current_version > use.version && !use.removed
            return (
              <div key={use.use} data-edit-shared={use.name} className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-2">
                <div className="flex items-center gap-1.5">
                  <span className="mr-auto min-w-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">
                    <span className="font-medium text-[var(--color-text)]">{use.name}</span> · <span className="whitespace-nowrap">{versionText(use.version)}</span>
                  </span>
                  <button
                    type="button" aria-label={`Unlink ${what}`} title="Unlink: the steps become this test case's own and can be changed here"
                    className={ICON_BUTTON} onClick={press((all) => unlinkShared(all, use.use))}
                  >
                    <Unlink aria-hidden="true" className={ICON} />
                  </button>
                  <BlockButtons what={what} first={first} last={last} onMove={move} onRemove={remove} />
                </div>
                {use.removed && <p className="m-0 mt-1 text-2xs text-[var(--color-text-muted)]">{REMOVED_TEXT}</p>}
                {newest && (
                  <button
                    type="button" className="btn-secondary btn-sm mt-1.5" disabled={reading !== null}
                    onClick={() => void read(use.id, (text) => (all) => updateShared(all, use.use, text))}
                  >
                    Update to version {use.current_version}
                  </button>
                )}
                <ol className="m-0 mt-1.5 list-none space-y-1 pl-0 text-xs">
                  {block.steps.map((one, offset) => (
                    <li key={one.key} className="flex gap-1 [overflow-wrap:anywhere]">
                      <span className="w-6 shrink-0 text-[var(--color-text-muted)]">#{n + offset}</span>
                      <span className="min-w-0 whitespace-pre-wrap text-[var(--color-text-secondary)]">
                        {one.action}
                        {one.expected_result && <span className="block text-[var(--color-text-muted)]">Expected: {one.expected_result}</span>}
                      </span>
                    </li>
                  ))}
                </ol>
              </div>
            )
          }
          const buttons = <BlockButtons what={`step ${n}`} first={first} last={last} onMove={move} onRemove={remove} />
          const type = (field: 'action' | 'expected_result') => (event: { target: { value: string } }) => (
            onChange((all) => updateStep(all, index, field, event.target.value))
          )
          if (columns === 2) {
            return (
              <div key={step.key} data-edit-step={n} className="flex items-center gap-1.5 rounded-lg bg-[var(--color-bg-secondary)] p-2">
                <span className="w-6 shrink-0 text-xs text-[var(--color-text-muted)]">#{n}</span>
                <StepLine aria-label={`Step ${n} action`} placeholder="Action" value={step.action} onChange={type('action')} />
                <StepLine
                  aria-label={`Step ${n} expected result`} placeholder="Expected result"
                  value={step.expected_result} onChange={type('expected_result')}
                />
                {buttons}
              </div>
            )
          }
          return (
            <div key={step.key} data-edit-step={n} className="rounded-lg bg-[var(--color-bg-secondary)] p-2">
              <div className="flex items-center gap-1.5">
                <span className="mr-auto text-xs font-medium text-[var(--color-text-muted)]">#{n}</span>
                {buttons}
              </div>
              <label htmlFor={`${id}-${step.key}-action`} className="mt-1.5 block text-2xs text-[var(--color-text-muted)]">Action</label>
              <textarea
                id={`${id}-${step.key}-action`} aria-label={`Step ${n} action`} className="input mt-0.5 w-full h-14 resize-y text-sm"
                value={step.action} onChange={type('action')}
              />
              <label htmlFor={`${id}-${step.key}-expected`} className="mt-1.5 block text-2xs text-[var(--color-text-muted)]">Expected result</label>
              <textarea
                id={`${id}-${step.key}-expected`} aria-label={`Step ${n} expected result`} className="input mt-0.5 w-full h-14 resize-y text-sm"
                value={step.expected_result} onChange={type('expected_result')}
              />
            </div>
          )
        })}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
        <button type="button" className={TEXT_BUTTON} onClick={press(addStep)}>
          <Plus aria-hidden="true" className="h-3 w-3" /> {addLabel}
        </button>
        {offered && shared && shared.items.length > 0 && (
          <select
            aria-label="Add shared steps" className="input w-auto max-w-full text-xs" value="" disabled={reading !== null}
            onChange={(event) => { if (event.target.value) void read(event.target.value, (text) => (all) => addShared(all, text)) }}
          >
            <option value="">{reading ? 'Adding…' : 'Add shared steps…'}</option>
            {shared.items.map((one) => <option key={one.id} value={one.id}>{optionText(one)}</option>)}
          </select>
        )}
      </div>
      {problem && <p role="alert" className="m-0 mt-1 text-xs text-[var(--ui-danger-ink)]">{problem}</p>}
      <p className="m-0 mt-1 text-2xs text-[var(--color-text-muted)]">A step without an action is left out when you save.</p>
    </fieldset>
  )
}
