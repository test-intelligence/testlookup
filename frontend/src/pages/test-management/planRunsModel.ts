/**
 * TM-5 — what the test plan run screens say and send (no React, no request):
 * the words of a run and its counts, the result that follows from the steps,
 * and the body a recorded result posts.
 */
import { RESULT_STATUS_TOKEN, type StatusToken } from '@/components/ui/statusVocabulary'
import { errorSentence } from '@/services/testCaseEditingService'
import type {
  PlanRunItemStatus,
  PlanRunResultStatus,
  TestEnvironmentType,
  TestPlanRun,
  TestPlanRunAssigned,
  TestPlanRunCounts,
  TestPlanRunItem,
  TestPlanRunResultInput,
  TestPlanRunStepOutcome,
} from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'

export const RUNS_INTRO =
  'A run holds every test case of the plan at its pinned version, and keeps every result recorded for it.'
export const RUNS_EMPTY_TITLE = 'No runs yet'
export const RUNS_EMPTY_TEXT = 'Start a run to execute the plan. Each run keeps its own results, so the plan can be run again.'
export const RUNS_OLDER_RESULTS =
  'Some results of this plan were recorded before test plan runs were turned on. They are added to a run when a run is started or a result is recorded.'
export const RUNS_OFF_TITLE = 'Test plan runs are off for this project'
export const RUNS_OFF_TEXT = 'An admin can turn them on in Admin → System → Feature flags.'
/** The server's answer for a run of a project that has them off. */
export const saysRunsAreOff = (error: unknown): boolean => errorSentence(error, '') === `${RUNS_OFF_TITLE}.`
export const NEW_RUN_TEXT =
  'The run gets every test case of the plan at its pinned version. The plan then shows this run, so its counts start again. Earlier runs keep their results.'
export const FAILED_STEP_NEEDS_NOTE = 'A step failed. Record the result as failed, or say in the notes why it is not.'
export const STEPS_NOT_SAVED = 'The steps of this version were not saved. Record a result for the test case as a whole.'
export const NO_STEPS = 'This test case has no steps. Record a result for it as a whole.'
export const ALL_RECORDED = 'Every test case in this run has a result.'
export const REASON_MIN = 3
/** The most environments one start takes: one run is started for each. */
export const ENVIRONMENTS_PER_START = 10
export const NO_SUITE = 'No suite'
export const ENVIRONMENTS_TEXT =
  'Where test plans are run: a test server, a browser, a device. A run is started on one environment, or on several at once.'
export const NO_ENVIRONMENTS = 'No environments yet.'
export const ENVIRONMENTS_READ_ONLY = 'A QA lead, or a release, project or product manager, adds and edits environments.'
/** The most test cases one assignment takes by hand. */
export const ASSIGN_MAX = 1000
export const TICK_TEXT =
  'Tick test cases in the list to assign only those. The person gets a notification. Testers cannot record results on a test case assigned to someone else.'

export const RESULT_STATUSES: readonly PlanRunResultStatus[] = ['passed', 'failed', 'blocked', 'skipped']
export const ITEM_STATUSES: readonly PlanRunItemStatus[] = ['not_run', ...RESULT_STATUSES]
export const ITEM_STATUS_LABELS: Record<PlanRunItemStatus, string> = {
  not_run: 'Not run', passed: 'Passed', failed: 'Failed', blocked: 'Blocked', skipped: 'Skipped',
}

const TOKENS: Record<PlanRunItemStatus, StatusToken> = {
  not_run: RESULT_STATUS_TOKEN.unknown,
  passed: RESULT_STATUS_TOKEN.passed,
  failed: RESULT_STATUS_TOKEN.failed,
  // A blocked test case reads as the plan's own list has it: the warning hue.
  blocked: RESULT_STATUS_TOKEN.broken,
  skipped: RESULT_STATUS_TOKEN.skipped,
}
/** The colours of a result; a status this page does not know reads as not run. */
export const statusToken = (status: string): StatusToken => TOKENS[status as PlanRunItemStatus] ?? TOKENS.not_run

export const count = (n: number, one: string, many = `${one}s`): string => `${formatNumber(n)} ${n === 1 ? one : many}`

// ── environments ────────────────────────────────────────────────────────────

export const ENVIRONMENT_TYPES: ReadonlyArray<{ id: TestEnvironmentType; label: string }> = [
  { id: 'test', label: 'Test' },
  { id: 'development', label: 'Development' },
  { id: 'staging', label: 'Staging' },
  { id: 'production', label: 'Production' },
  { id: 'browser', label: 'Browser' },
  { id: 'device', label: 'Device' },
  { id: 'other', label: 'Other' },
]
/** Under the choice: what a start does with it. */
export function environmentsChosenText(chosen: number): string {
  if (chosen === 0) return 'Choose several to start one run for each.'
  if (chosen === 1) return 'One run is started, on this environment.'
  const text = `${chosen} runs are started, one for each environment. The plan shows the last one.`
  return chosen >= ENVIRONMENTS_PER_START ? `${text} At most ${ENVIRONMENTS_PER_START} can be started at a time.` : text
}

/** After a start: the run's name, or how many there are. */
export const startedText = (run: { name: string; started: string[] }): string =>
  run.started.length > 1 ? `${formatNumber(run.started.length)} runs started` : `${run.name} started`

export const environmentType = (type: string): string => ENVIRONMENT_TYPES.find((one) => one.id === type)?.label ?? type

// ── a run ───────────────────────────────────────────────────────────────────

export const executed = (counts: TestPlanRunCounts): number => counts.total - counts.not_run

/** "7 passed, 2 failed, 1 blocked": only what there is; "No results yet" when nothing ran. */
export function resultsText(counts: TestPlanRunCounts): string {
  const parts = RESULT_STATUSES.filter((status) => counts[status] > 0)
    .map((status) => `${formatNumber(counts[status])} ${ITEM_STATUS_LABELS[status].toLowerCase()}`)
  return parts.length ? parts.join(', ') : 'No results yet'
}

/** "10 of 20 run: 7 passed, 2 failed, 1 blocked"; "0 of 20 run" when nothing ran. */
export function progressText(counts: TestPlanRunCounts): string {
  const ran = `${formatNumber(executed(counts))} of ${formatNumber(counts.total)} run`
  return executed(counts) > 0 ? `${ran}: ${resultsText(counts)}` : ran
}

/** Where a run came from, when no person started it. */
export function originText(run: Pick<TestPlanRun, 'source'>): string | null {
  if (run.source === 'import') return 'Results from before test plan runs'
  if (run.source === 'result') return 'Started by its first result'
  return null
}

/** What closing the run now would leave without a result. */
export const leftText = (counts: TestPlanRunCounts): string | null =>
  counts.not_run > 0 ? `${count(counts.not_run, 'test case has', 'test cases have')} no result.` : null

// ── a result ────────────────────────────────────────────────────────────────

/** One step as the form holds it: no status while nothing was chosen. */
export interface StepDraft {
  status: PlanRunResultStatus | null
  note: string
}

export interface ResultDraft {
  /** What the tester chose; null: the result follows from the steps. */
  status: PlanRunResultStatus | null
  notes: string
  minutes: string
  /** By step number. */
  steps: Record<number, StepDraft>
}

export const EMPTY_DRAFT: ResultDraft = { status: null, notes: '', minutes: '', steps: {} }

/** Whether the form holds something that would be lost. */
export const hasInput = (draft: ResultDraft): boolean =>
  draft.status !== null || draft.notes.trim() !== '' || draft.minutes.trim() !== ''
  || Object.values(draft.steps).some((step) => step.status !== null)

/** The steps with a result, in order; an empty note is left out. */
export function stepOutcomes(draft: ResultDraft): TestPlanRunStepOutcome[] {
  return Object.entries(draft.steps)
    .flatMap(([number, step]) => (step.status ? [{ step_number: Number(number), status: step.status, ...(step.note.trim() ? { note: step.note.trim() } : {}) }] : []))
    .sort((a, b) => a.step_number - b.step_number)
}

/** The server's rule: failed, then blocked, then passed, then skipped; null without a step. */
export function statusFromSteps(steps: ReadonlyArray<{ status: PlanRunResultStatus }>): PlanRunResultStatus | null {
  const found = new Set(steps.map((step) => step.status))
  return (['failed', 'blocked', 'passed', 'skipped'] as const).find((status) => found.has(status)) ?? null
}

/** The result that will be saved: the tester's choice, else what the steps say. */
export const effectiveStatus = (draft: ResultDraft): PlanRunResultStatus | null => draft.status ?? statusFromSteps(stepOutcomes(draft))

/** Whole minutes, 0 to 100,000; null: left empty; undefined: not a number the server takes. */
export function minutesOf(text: string): number | null | undefined {
  const value = text.trim()
  if (!value) return null
  return /^\d{1,6}$/.test(value) && Number(value) <= 100_000 ? Number(value) : undefined
}

/** What is missing before the result can be saved; null: nothing. */
export function draftProblem(draft: ResultDraft): string | null {
  const status = effectiveStatus(draft)
  if (minutesOf(draft.minutes) === undefined) return 'Minutes is a whole number.'
  if (status && status !== 'failed' && stepOutcomes(draft).some((step) => step.status === 'failed') && !draft.notes.trim()) {
    return FAILED_STEP_NEEDS_NOTE
  }
  return null
}

/** The body to post; null while there is no result to record. */
export function resultBody(draft: ResultDraft): TestPlanRunResultInput | null {
  if (!effectiveStatus(draft) || draftProblem(draft)) return null
  const steps = stepOutcomes(draft)
  const minutes = minutesOf(draft.minutes)
  return {
    ...(draft.status ? { status: draft.status } : {}),
    ...(draft.notes.trim() ? { notes: draft.notes.trim() } : {}),
    ...(typeof minutes === 'number' ? { duration_minutes: minutes } : {}),
    ...(steps.length ? { steps } : {}),
  }
}

/** Every step without a result, passed. */
export function passRemaining(draft: ResultDraft, stepNumbers: readonly number[]): ResultDraft {
  const steps = { ...draft.steps }
  for (const number of stepNumbers) {
    if (!steps[number]?.status) steps[number] = { note: steps[number]?.note ?? '', status: 'passed' }
  }
  return { ...draft, steps }
}

// ── a test case of the run ──────────────────────────────────────────────────

/** "v3", "v3, case now v5", "v3, no longer in the project". */
export function versionText(item: Pick<TestPlanRunItem, 'case_version' | 'current_version'>): string {
  if (!item.current_version) return `v${item.case_version}, no longer in the project`
  return item.current_version === item.case_version ? `v${item.case_version}` : `v${item.case_version}, case now v${item.current_version}`
}

// ── assignment ──────────────────────────────────────────────────────────────

export const wholeRunText = (total: number): string =>
  total === 1 ? 'The one test case of the run' : `All ${count(total, 'test case')} of the run`

/** What an assignment did, for the toast. */
export function assignedText(answer: Pick<TestPlanRunAssigned, 'assigned' | 'assignee_name'>): string {
  const to = answer.assignee_name ?? 'nobody'
  return answer.assigned === 0 ? `Already assigned to ${to}` : `${count(answer.assigned, 'test case')} assigned to ${to}`
}

// ── the report ──────────────────────────────────────────────────────────────

export const BURNDOWN_TITLE = 'Burndown'
export const NO_PROBLEMS = 'No test case failed or is blocked.'

/** What the burndown shows, in one line: where it stands, not a promise. */
export function burndownText(run: Pick<TestPlanRun, 'counts' | 'state'>): string {
  const { not_run: left, total } = run.counts
  if (left === 0) return `Every one of ${count(total, 'test case')} has a result.`
  return `${formatNumber(left)} of ${count(total, 'test case')} ${left === 1 ? 'has' : 'have'} no result${run.state === 'closed' ? '' : ' yet'}.`
}

/** How many a list shows when it does not show all; null when it does. */
export const shownOf = (shown: number, total: number, one: string): string | null =>
  total > shown ? `The first ${formatNumber(shown)} of ${count(total, one)}. Export the run for all of them.` : null

export const personName = (person: { name?: string | null }): string => person.name ?? 'Deleted account'

export const unassignedText = (cases: number): string | null =>
  cases === 0 ? null : `${count(cases, 'test case')} without a result ${cases === 1 ? 'is' : 'are'} assigned to nobody.`
