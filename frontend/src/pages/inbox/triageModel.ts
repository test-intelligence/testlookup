/**
 * Inbox triage (issue 994): the words for each triage status, the choices the
 * status form and the bulk bar offer, the bounded runner a bulk change sends
 * its rows through, what one change remembers so it can be undone, and the
 * defect the "Defect created" choice starts from.
 *
 * No React and no network here: the page (`MyFailuresPage`) owns both.
 */
import type { MyFailureItem, TriageStatus } from '@/types/myFailures'

/**
 * What each stored status is called on screen. `REVIEWED_APPROVED` reads
 * "No action needed" (it was "Reviewed & approved", which sounded like an
 * approval of the failure); the stored value is unchanged.
 */
export const TRIAGE_LABEL: Record<TriageStatus, string> = {
  PENDING_REVIEW: 'Pending review',
  REVIEWED_APPROVED: 'No action needed',
  DEFECT_CREATED: 'Defect created',
  AUTOMATION_SCRIPT_ISSUE: 'Automation script issue',
  FLAKY_TEST: 'Flaky test',
  WONT_FIX: "Won't fix",
}

/** The label of a status, or the server's own word for one this build does not know. */
export function triageLabel(status: string | null | undefined): string {
  if (!status) return TRIAGE_LABEL.PENDING_REVIEW
  return (TRIAGE_LABEL as Record<string, string>)[status] ?? status.replace(/_/g, ' ').toLowerCase()
}

export interface TriageChoice {
  value: TriageStatus
  label: string
  description: string
}

/** The statuses that resolve a failure, in the order the form lists them. */
export const TRIAGE_CHOICES: readonly TriageChoice[] = [
  {
    value: 'REVIEWED_APPROVED',
    label: TRIAGE_LABEL.REVIEWED_APPROVED,
    description: 'I looked at it: the failure is understood or expected.',
  },
  {
    value: 'DEFECT_CREATED',
    label: TRIAGE_LABEL.DEFECT_CREATED,
    description: 'A product bug. Opens the defect form with this failure filled in.',
  },
  {
    value: 'AUTOMATION_SCRIPT_ISSUE',
    label: TRIAGE_LABEL.AUTOMATION_SCRIPT_ISSUE,
    description: 'Test code bug, not a product defect. Fix the test, not the product.',
  },
  {
    value: 'FLAKY_TEST',
    label: TRIAGE_LABEL.FLAKY_TEST,
    description: 'Nondeterministic: a candidate for the quarantine workflow.',
  },
  {
    value: 'WONT_FIX',
    label: TRIAGE_LABEL.WONT_FIX,
    description: 'Deprecated test or accepted failure. Note why.',
  },
]

/** Offered only for a failure that is already triaged: it goes back to the list of failures to triage. */
export const REOPEN_CHOICE: TriageChoice = {
  value: 'PENDING_REVIEW',
  label: TRIAGE_LABEL.PENDING_REVIEW,
  description: 'Put it back in the list of failures waiting for triage. Its notes are cleared.',
}

/**
 * What the bulk bar can set on many failures at once. "Defect created" is not
 * one of them: it opens the defect form, one failure at a time. `triaged`
 * (the Triaged list) adds the way back.
 */
export function bulkChoices(triaged: boolean): TriageChoice[] {
  const resolving = TRIAGE_CHOICES.filter((choice) => choice.value !== 'DEFECT_CREATED')
  return triaged ? [REOPEN_CHOICE, ...resolving] : resolving
}

/** How many triage requests a bulk change keeps in flight at once. */
export const BULK_CONCURRENCY = 4

export type Settled<T, R> =
  | { item: T; ok: true; value: R }
  | { item: T; ok: false; error: unknown }

/**
 * Run `task` for every item, at most `limit` at a time, and say how each one
 * ended, in the items' order. A task that throws does not stop the others.
 */
export async function runLimited<T, R>(
  items: readonly T[],
  limit: number,
  task: (item: T) => Promise<R>,
): Promise<Settled<T, R>[]> {
  const results = new Array<Settled<T, R>>(items.length)
  let next = 0
  const worker = async () => {
    while (next < items.length) {
      const index = next
      next += 1
      const item = items[index]
      try {
        results[index] = { item, ok: true, value: await task(item) }
      } catch (error) {
        results[index] = { item, ok: false, error }
      }
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, items.length)) }, worker))
  return results
}

/** One failure's status as it was before a change: what Undo sends back. */
export interface TriageBefore {
  id: string
  testName: string
  status: TriageStatus
  notes: string | null
}

export function triageBefore(item: MyFailureItem): TriageBefore {
  return {
    id: item.id,
    testName: item.test_name,
    status: item.triage_status ?? 'PENDING_REVIEW',
    notes: item.triage_notes ?? null,
  }
}

/** The outcome of one change (a row's, or a bulk one), shown in the bar above the table. */
export interface TriageReport {
  /** `set`: statuses were changed and can be undone. `undo`: they were put back. */
  kind: 'set' | 'undo'
  /** The status the rows were set to (`set` only). */
  to?: TriageStatus
  /** The rows that changed, each with what it was before. */
  done: TriageBefore[]
  /** The rows the server refused, with its reason. */
  failed: { id: string; testName: string; reason: string }[]
  /** A defect was created on the way: Undo puts the status back and leaves the defect. */
  defectCreated?: boolean
}

const failures = (n: number) => `${n} ${n === 1 ? 'failure' : 'failures'}`

/**
 * The bar's words: what changed (`done`), what the server refused (`failed`,
 * with how many of how many and its first reason) and, after a defect was
 * created, what Undo leaves alone (`note`). Each is '' when there is nothing to say.
 */
export function reportParts(report: TriageReport): { done: string; failed: string; note: string } {
  const { done, failed } = report
  const total = done.length + failed.length
  let changed = ''
  if (report.kind === 'undo') {
    if (done.length === 1) changed = `"${done[0].testName}" is back to "${triageLabel(done[0].status)}".`
    else if (done.length > 1) changed = `${done.length} of ${failures(total)} put back.`
  } else {
    const label = triageLabel(report.to)
    if (total === 1 && done.length === 1) changed = `"${done[0].testName}" set to "${label}".`
    else if (done.length > 0) changed = `${done.length} of ${failures(total)} set to "${label}".`
  }
  let refused = ''
  if (failed.length > 0) {
    const what = report.kind === 'undo' ? 'could not be put back' : 'could not be changed'
    refused =
      total === 1
        ? `"${failed[0].testName}" ${what}: ${failed[0].reason}`
        : `${failed.length} of ${total} ${what}: ${failed[0].reason}`
  }
  const note =
    report.kind === 'set' && report.defectCreated && done.length > 0
      ? 'Undo puts the status back; the defect stays on the Defects page.'
      : ''
  return { done: changed, failed: refused, note }
}

/** The question a bulk change asks before it sends anything. */
export function bulkQuestion(count: number, status: TriageStatus, triaged: boolean): string {
  const label = triageLabel(status)
  const after =
    status === 'PENDING_REVIEW'
      ? `${count === 1 ? 'It goes' : 'They go'} back to the failures waiting for triage.`
      : triaged
      ? ''
      : `${count === 1 ? 'It leaves' : 'They leave'} this list; you can undo it afterwards.`
  return `Set ${failures(count)} to "${label}"?${after ? ` ${after}` : ''}`
}

export interface DefectDraft {
  title: string
  description: string
}

/**
 * The defect a failure starts from: a title naming the test and what it said,
 * and a description with the error, the failing step, the suite and the run.
 * Bounded to the defect form's own limits (title 255).
 */
export function defectDraft(item: MyFailureItem, origin = ''): DefectDraft {
  const firstLine = (item.error_message ?? '').split('\n').map((line) => line.trim()).find(Boolean) ?? ''
  const name = item.test_name.trim()
  const title = (firstLine ? `${name}: ${firstLine}` : `${name} fails`).slice(0, 255)
  const lines = [
    `Test: ${item.test_name}`,
    item.suite_name ? `Suite: ${item.suite_name}` : null,
    item.build_number ? `Build: ${item.build_number}` : null,
    item.error_message?.trim() ? `Error: ${item.error_message.trim()}` : null,
    item.last_failure_step ? `Failed at: ${item.last_failure_step}` : null,
    item.navigation_url ? `Test result: ${origin}${item.navigation_url}` : null,
  ]
  return { title, description: lines.filter(Boolean).join('\n') }
}

/** The triage note left on a failure whose defect was created from the inbox. */
export function defectNote(defect: { id: string; title: string; jira_ticket_url?: string | null }, typed: string): string {
  const parts = [`Defect ${defect.id.slice(0, 8)}: ${defect.title}`, defect.jira_ticket_url ?? '', typed.trim()]
  return parts.filter(Boolean).join('\n').slice(0, 2000)
}

/** The Age and Test Suite headers' sort, as the list's `sort` value (undefined = the list's own order). */
export type InboxSortKey = 'age' | 'suite'
export function sortParam(key: InboxSortKey | null, dir: 'asc' | 'desc'): 'newest' | 'oldest' | 'suite_asc' | 'suite_desc' | undefined {
  if (key === 'suite') return dir === 'asc' ? 'suite_asc' : 'suite_desc'
  // Age ascending is the youngest failure first.
  if (key === 'age') return dir === 'asc' ? 'newest' : 'oldest'
  return undefined
}
