/** TM-6 L2 — the Shared steps tab's words, what its form sends, and which test cases an update takes (no React, no request). */
import type { SharedSteps, SharedStepsDetail, SharedStepsTestCase, SharedStepsWrite } from '@/types/test-library'
import type { TestCaseBulkResponse } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import { stepsBody, type StepForm } from './stepsModel'

export const SHARED_INTRO = 'Steps that many test cases have in common, such as logging in. Change them here, then choose which test cases take the new version.'
export const SHARED_NEED_PROJECT = 'Shared steps are kept per project. Choose one in the top bar.'
export const SHARED_OFF_TITLE = 'Shared steps are off'
export const SHARED_OFF_TEXT = 'An administrator can turn them on for this project in Admin → System → Feature flags: test_case_shared_steps.'
export const SHARED_EMPTY_TITLE = 'No shared steps yet'
export const SHARED_EMPTY_TEXT = 'Write steps once, such as logging in, and add them to any test case.'
export const NOT_READ = 'The shared steps could not be read. Try again.'
export const NOT_SAVED = 'The shared steps could not be saved. Try again.'
export const NOT_DELETED = 'The shared steps could not be deleted. Try again.'
export const NOT_UPDATED = 'The test cases could not be updated. Try again.'
export const REMOVED_TEXT = 'These shared steps were deleted. The test case keeps the steps.'
export const NAME_MISSING = 'Give the shared steps a name.'
export const STEP_MISSING = 'Add at least one step.'
export const NOTHING_CHANGED = 'No changes to save'

/** The most test cases one request updates. */
export const UPDATE_AT_ONCE = 200
export const NAME_MAX = 100
export const DESCRIPTION_MAX = 500
export const SUMMARY_MAX = 500

export const count = (n: number, one: string, many = `${one}s`): string => `${formatNumber(n)} ${n === 1 ? one : many}`

export const versionText = (version: number): string => `shared steps, version ${version}`

/** In the list of a form. */
export const optionText = (shared: Pick<SharedSteps, 'name' | 'step_count'>): string => `${shared.name} (${count(shared.step_count, 'step')})`

/** In the tab's table: "12 (3 to update)". */
export const usedByText = (shared: Pick<SharedSteps, 'used_by' | 'outdated'>): string =>
  shared.outdated > 0 ? `${formatNumber(shared.used_by)} (${formatNumber(shared.outdated)} to update)` : formatNumber(shared.used_by)

/** "version 1", "versions 1 and 2": what a test case has. */
export function hasText(versions: readonly number[]): string {
  if (versions.length <= 1) return `Version ${versions[0] ?? '—'}`
  return `Versions ${versions.slice(0, -1).join(', ')} and ${versions[versions.length - 1]}`
}

// ── the form ────────────────────────────────────────────────────────────────

export interface SharedStepsForm {
  name: string
  description: string
  steps: StepForm[]
  /** What changed, kept with the new version. */
  summary: string
}

/** Why the form cannot be saved; null: it can. */
export function formProblem(form: SharedStepsForm): string | null {
  if (!form.name.trim()) return NAME_MISSING
  return stepsBody(form.steps).length === 0 ? STEP_MISSING : null
}

const textOf = (steps: Parameters<typeof stepsBody>[0]) => stepsBody(steps).map(({ action, expected_result }) => ({
  action, expected_result: expected_result || null,
}))

export const createBody = (form: SharedStepsForm): SharedStepsWrite => ({
  name: form.name.trim(), description: form.description.trim() || null, steps: textOf(form.steps),
})

/** Whether saving makes a new version: only other steps do. */
export const isNewVersion = (saved: Pick<SharedStepsDetail, 'steps'>, form: Pick<SharedStepsForm, 'steps'>): boolean =>
  JSON.stringify(textOf(saved.steps)) !== JSON.stringify(textOf(form.steps))

/** Only what changed; null: nothing did. */
export function changeBody(saved: SharedStepsDetail, form: SharedStepsForm): Partial<SharedStepsWrite> | null {
  const now = createBody(form)
  const body: Partial<SharedStepsWrite> = {}
  if (now.name !== saved.name) body.name = now.name
  if (now.description !== (saved.description ?? null)) body.description = now.description
  if (isNewVersion(saved, form)) {
    body.steps = now.steps
    if (form.summary.trim()) body.change_summary = form.summary.trim()
  }
  return Object.keys(body).length > 0 ? body : null
}

// ── taking the new version to the test cases ────────────────────────────────

/** The requests an update takes: each test case with the version the reader saw. */
export function updateRequests(cases: readonly SharedStepsTestCase[]): Array<Record<string, number>> {
  const requests: Array<Record<string, number>> = []
  for (let start = 0; start < cases.length; start += UPDATE_AT_ONCE) {
    requests.push(Object.fromEntries(cases.slice(start, start + UPDATE_AT_ONCE).map((one) => [one.id, one.version])))
  }
  return requests
}

export interface NotUpdated {
  id: string
  title: string
  reason: string
}

/** The test cases that kept the old version, and why. */
export function notUpdated(cases: readonly SharedStepsTestCase[], answers: readonly TestCaseBulkResponse[]): NotUpdated[] {
  const titles = new Map(cases.map((one) => [one.id, one.title]))
  return answers.flatMap((answer) => answer.results)
    .filter((row) => row.outcome === 'skipped' || row.outcome === 'not_found')
    .map((row) => ({
      id: row.id, title: titles.get(row.id) ?? row.id.slice(0, 8),
      reason: row.outcome === 'not_found' ? 'No longer in this project' : row.reason?.trim() || 'It could not be changed',
    }))
}

export const deletedText = (name: string, cases: number): string =>
  cases > 0 ? `${name} deleted. ${count(cases, 'test case keeps', 'test cases keep')} the steps.` : `${name} deleted`
