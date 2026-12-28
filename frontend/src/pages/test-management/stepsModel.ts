/**
 * The steps of a test case or a template while they are edited, and the shared
 * steps among them (TM-6 L2). Pure: no React, no request.
 *
 * A step that comes from shared steps keeps their id and version and their
 * text. Those of one use stand together, so they are moved and removed as one,
 * and cannot be typed over: they are changed on the Shared steps tab, or made
 * the test case's own first.
 */
import type { SharedStepUse } from '@/types/test-library'
import type { TestStep } from '@/types/test-management'

/** The use of shared steps that a step belongs to. */
export interface SharedInForm {
  /** The same for every step of one use; the same shared steps can be used twice. */
  use: number
  id: string
  name: string
  version: number
  current_version: number
  removed: boolean
}

export interface StepForm {
  /** React key only; never sent. */
  key: number
  action: string
  expected_result: string
  shared?: SharedInForm
}

type StepText = { action?: string | null; expected_result?: string | null }
type StepLink = Pick<TestStep, 'shared_block_id' | 'shared_block_version'>

/** A use whose name the answer does not give. */
export const UNNAMED = 'Shared steps'

let nextKey = 1
/** The next React key of a form's rows. */
export function rowKey(): number {
  nextKey += 1
  return nextKey
}

const text = (value: string | null | undefined): string => (typeof value === 'string' ? value : '')

/** Steps as they stand, cut into its own steps one by one and uses of shared steps whole. */
export interface StepBlock<T> {
  /** Where its first step stands, from 0. */
  start: number
  steps: T[]
  shared: SharedStepUse | null
}

/** Saved steps, for reading: consecutive own steps are one block. */
export function blocksOf<T extends { shared_block_id?: string | null; shared_block_version?: number | null }>(
  steps: readonly T[] | null | undefined, uses: readonly SharedStepUse[] | null | undefined,
): Array<StepBlock<T>> {
  const blocks: Array<StepBlock<T>> = []
  for (const [index, step] of (steps ?? []).entries()) {
    const id = step.shared_block_id
    const version = step.shared_block_version
    const last = blocks[blocks.length - 1]
    if (!id || !version) {
      if (last && !last.shared) last.steps.push(step)
      else blocks.push({ start: index, steps: [step], shared: null })
      continue
    }
    const same = last?.shared?.id === id && last.shared.version === version
    // The same shared steps twice in a row are two uses.
    if (same && last.steps.length < (last.shared?.step_count ?? 0)) last.steps.push(step)
    else {
      const use = uses?.find((one) => one.id === id && one.version === version)
      blocks.push({
        start: index, steps: [step],
        shared: use ?? { id, name: UNNAMED, version, step_count: Number.MAX_SAFE_INTEGER, current_version: version, removed: false },
      })
    }
  }
  return blocks
}

/** The form's rows for saved steps. */
export function stepForms(steps: readonly TestStep[] | null | undefined, uses?: readonly SharedStepUse[] | null): StepForm[] {
  return blocksOf(steps, uses).flatMap(({ steps: own, shared }) => {
    const use = shared ? rowKey() : 0
    return own.map((step) => ({
      key: rowKey(), action: text(step.action), expected_result: text(step.expected_result),
      ...(shared ? {
        shared: { use, id: shared.id, name: shared.name, version: shared.version, current_version: shared.current_version, removed: shared.removed },
      } : {}),
    }))
  })
}

function linkOf(step: StepLink & { shared?: SharedInForm }): StepLink {
  const id = step.shared?.id ?? step.shared_block_id
  const version = step.shared?.version ?? step.shared_block_version
  return id && version ? { shared_block_id: id, shared_block_version: version } : {}
}

/** The steps as they are sent: those that have an action, numbered from 1. */
export function stepsBody(steps: ReadonlyArray<StepText & StepLink & { shared?: SharedInForm }>): TestStep[] {
  return steps
    .filter((step) => text(step.action).trim())
    .map((step, index) => ({
      step_number: index + 1, action: text(step.action).trim(), expected_result: text(step.expected_result).trim(), ...linkOf(step),
    }))
}

/** Two lists of rows that hold the same, blank rows and spaces included. */
export function sameSteps(a: readonly StepForm[], b: readonly StepForm[]): boolean {
  const plain = (steps: readonly StepForm[]) => JSON.stringify(steps.map((step) => [step.action, step.expected_result, linkOf(step)]))
  return plain(a) === plain(b)
}

// ── what the editor's buttons do ────────────────────────────────────────────

/** The rows, a use of shared steps in one piece and every own step by itself. */
export function rowBlocks(steps: readonly StepForm[]): Array<{ start: number; steps: StepForm[] }> {
  const blocks: Array<{ start: number; steps: StepForm[] }> = []
  for (const [index, step] of steps.entries()) {
    const last = blocks[blocks.length - 1]
    if (step.shared && last?.steps[0].shared?.use === step.shared.use) last.steps.push(step)
    else blocks.push({ start: index, steps: [step] })
  }
  return blocks
}

const holding = (blocks: ReturnType<typeof rowBlocks>, index: number): number =>
  blocks.findIndex((block) => index >= block.start && index < block.start + block.steps.length)

export function addStep(steps: StepForm[]): StepForm[] {
  return [...steps, { key: rowKey(), action: '', expected_result: '' }]
}

/** Of shared steps, the whole use goes. */
export function removeStep(steps: StepForm[], index: number): StepForm[] {
  const blocks = rowBlocks(steps)
  const at = holding(blocks, index)
  return blocks.filter((_, i) => i !== at).flatMap((block) => block.steps)
}

/** Past the step, or the shared steps, next to it; shared steps move whole. */
export function moveStep(steps: StepForm[], index: number, direction: -1 | 1): StepForm[] {
  const blocks = rowBlocks(steps)
  const at = holding(blocks, index)
  const target = at + direction
  if (at < 0 || target < 0 || target >= blocks.length) return steps
  const [moved] = blocks.splice(at, 1)
  blocks.splice(target, 0, moved)
  return blocks.flatMap((block) => block.steps)
}

export function updateStep(steps: StepForm[], index: number, field: 'action' | 'expected_result', value: string): StepForm[] {
  return steps.map((step, i) => (i === index ? { ...step, [field]: value } : step))
}

/** What the server answers for one set of shared steps, as far as a form needs it. */
export interface SharedStepsText {
  id: string
  name: string
  version: number
  steps: readonly TestStep[]
}

function rowsOf(shared: SharedStepsText): StepForm[] {
  const use = rowKey()
  return shared.steps.map((step) => ({
    key: rowKey(), action: text(step.action), expected_result: text(step.expected_result),
    shared: { use, id: shared.id, name: shared.name, version: shared.version, current_version: shared.version, removed: false },
  }))
}

/** At the end. Empty steps there, such as the one a new form starts with, make room. */
export function addShared(steps: StepForm[], shared: SharedStepsText): StepForm[] {
  const kept = [...steps]
  const isEmpty = (step: StepForm | undefined) => step !== undefined && !step.shared && !step.action.trim() && !step.expected_result.trim()
  while (isEmpty(kept[kept.length - 1])) kept.pop()
  return [...kept, ...rowsOf(shared)]
}

/** The use takes the version the server has now. */
export function updateShared(steps: StepForm[], use: number, shared: SharedStepsText): StepForm[] {
  return rowBlocks(steps).flatMap((block) => (block.steps[0].shared?.use === use ? rowsOf(shared) : block.steps))
}

/** The same text, as the test case's own steps. */
export function unlinkShared(steps: StepForm[], use: number): StepForm[] {
  return steps.map((step) => {
    if (step.shared?.use !== use) return step
    const { shared: _shared, ...own } = step
    return own
  })
}
