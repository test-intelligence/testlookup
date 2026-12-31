/**
 * TM-7 — what the Requirements section says (no React, no request): the words
 * and colours of the two measures, where a key is known from, and the grid's
 * columns.
 *
 * Two measures, and both keep their own words. COVERED is what the links say:
 * a test case that is not deprecated or archived verifies the requirement.
 * VERIFIED is what closed test plan runs say: such a test case passed, and
 * none failed or is blocked.
 */
import { RESULT_STATUS_TOKEN, type StatusToken } from '@/components/ui/statusVocabulary'
import type {
  RequirementCell,
  RequirementCellRun,
  RequirementCoverage,
  RequirementLookup,
  RequirementMatrix,
  RequirementMatrixItem,
  RequirementResult,
  RequirementTrackerAnswer,
  RequirementTrackerName,
} from '@/types/requirements'
import { formatNumber } from '@/utils/formatters'
import { fmtDateTime } from './format'

export const REQUIREMENTS_INTRO =
  'What each requirement is tested by, and the last result of those test cases in closed test plan runs. Results of automated runs are not counted.'
export const REQUIREMENTS_NEED_PROJECT = 'Requirements belong to one project. Choose it in the top bar.'
export const REQUIREMENTS_OFF_TITLE = 'Requirements are off for this project'
export const REQUIREMENTS_OFF_TEXT = 'An admin can turn on test case requirement traceability in Admin → System → Feature flags.'
export const REQUIREMENTS_NONE_TITLE = 'No requirements yet'
export const REQUIREMENTS_NONE_TEXT = 'Add a requirement here, or add its key to a test case. Then see which test cases cover it and what their last results were.'
export const NOTHING_MATCHES = 'No requirement matches.'
export const RETIRED_TEXT = 'A retired requirement keeps its links to test cases and is not counted. Restore it to use it again.'
export const RETIRED_NONE = 'No requirement is retired.'
export const NO_RECORD_TEXT = 'Nobody has added this requirement yet, so it has no title, description or link.'
export const NO_CASES_TEXT = 'No test case is linked. Open a test case and add this key under Requirements.'
export const TRUNCATED_TEXT = 'This project has more requirements than are read at once, so the counts are lower bounds.'
export const GRID_COLUMNS = 40
export const PAGE = 25

export const count = (n: number, one: string, many = `${one}s`): string => `${formatNumber(n)} ${n === 1 ? one : many}`

// ── the two measures ────────────────────────────────────────────────────────

/** The one that needs attention first. */
export const RESULTS: readonly RequirementResult[] = ['failed', 'blocked', 'not_covered', 'not_run', 'partly_verified', 'verified']
export const COVERAGES: readonly RequirementCoverage[] = ['no_link', 'related_only', 'partly_verified', 'verified']

export const RESULT_LABELS: Record<RequirementResult, string> = {
  failed: 'Failed', blocked: 'Blocked', not_covered: 'Not covered', not_run: 'Not run', partly_verified: 'Partly verified', verified: 'Verified',
}
export const RESULT_TEXT: Record<RequirementResult, string> = {
  failed: 'The last result of at least one of its test cases is failed.',
  blocked: 'The last result of at least one of its test cases is blocked.',
  not_covered: 'No test case covers it.',
  not_run: 'None of its test cases has a result in a closed run.',
  partly_verified: 'A test case that partly verifies it passed. None that verifies it has.',
  verified: 'A test case that verifies it passed, and none failed or is blocked.',
}
export const COVERAGE_LABELS: Record<RequirementCoverage, string> = {
  no_link: 'No test case', related_only: 'Related only', partly_verified: 'Partly covered', verified: 'Covered',
}
export const COVERAGE_TEXT: Record<RequirementCoverage, string> = {
  no_link: 'No test case links it.',
  related_only: 'Its test cases are only related to it: none verifies it.',
  partly_verified: 'Its test cases only partly verify it.',
  verified: 'At least one test case verifies it.',
}

const RESULT_TOKENS: Record<RequirementResult, StatusToken> = {
  failed: RESULT_STATUS_TOKEN.failed,
  blocked: RESULT_STATUS_TOKEN.broken,
  not_covered: RESULT_STATUS_TOKEN.unknown,
  not_run: RESULT_STATUS_TOKEN.unknown,
  partly_verified: RESULT_STATUS_TOKEN.skipped,
  verified: RESULT_STATUS_TOKEN.passed,
}
const COVERAGE_TOKENS: Record<RequirementCoverage, StatusToken> = {
  no_link: RESULT_STATUS_TOKEN.unknown,
  related_only: RESULT_STATUS_TOKEN.unknown,
  partly_verified: RESULT_STATUS_TOKEN.skipped,
  verified: RESULT_STATUS_TOKEN.passed,
}
export const resultToken = (state: RequirementResult): StatusToken => RESULT_TOKENS[state] ?? RESULT_STATUS_TOKEN.unknown
export const coverageToken = (state: RequirementCoverage): StatusToken => COVERAGE_TOKENS[state] ?? RESULT_STATUS_TOKEN.unknown

/** Whose results these are: "From 3 closed runs of Release 2.4." */
export function resultsLine(matrix: Pick<RequirementMatrix, 'results' | 'release' | 'baseline'>): string {
  if (!matrix.results.measured) return matrix.results.reason ?? ''
  const closed = matrix.results.closed_runs ?? 0
  const of = matrix.release ? ` of ${matrix.release.name}` : ''
  if (closed === 0) return `No test plan run${of} is closed yet, so no requirement is verified. Close a run to count its results.`
  const frozen = matrix.baseline ? `, on the versions frozen in ${matrix.baseline.name}` : ''
  return `From ${count(closed, 'closed test plan run')}${of}${frozen}.`
}

/** Said with a baseline whose older test cases did not keep their requirements. */
export function unrecordedLine(cases: number): string | null {
  if (cases === 0) return null
  return `${count(cases, 'test case')} of this baseline ${cases === 1 ? 'was' : 'were'} saved before versions kept their requirements, so ${cases === 1 ? 'its' : 'their'} links are not known.`
}

/** "3 test cases", and how many of them only relate to it. */
export function casesLine(item: Pick<RequirementMatrixItem, 'linked_cases' | 'covering_cases'>): string {
  const related = item.linked_cases - item.covering_cases
  if (item.linked_cases === 0) return '0'
  return related > 0 ? `${formatNumber(item.linked_cases)} (${formatNumber(related)} related)` : formatNumber(item.linked_cases)
}

const COUNT_ORDER: readonly { key: string; label: string }[] = [
  { key: 'failed', label: 'failed' }, { key: 'blocked', label: 'blocked' }, { key: 'passed', label: 'passed' }, { key: 'not_run', label: 'not run' },
]
/** "1 failed, 2 passed" of the test cases that cover it; empty when none does. */
export function countsLine(counts: Record<string, number> | null | undefined): string {
  if (!counts) return ''
  return COUNT_ORDER.filter(({ key }) => (counts[key] ?? 0) > 0).map(({ key, label }) => `${formatNumber(counts[key] ?? 0)} ${label}`).join(', ')
}

/** Where a result was recorded: "Release 2.4 regression #3, Staging". */
export function runLine(cell: Pick<RequirementCell, 'run'>): string {
  if (!cell.run) return ''
  const { run } = cell
  return `${run.name}${run.environment ? `, ${run.environment}` : ''}`
}

/** Under the run's name: its release, since two releases often have a run of the same name, and when the result was recorded. */
export function runFacts(run: RequirementCellRun): string {
  return [run.release_name, run.executed_at ? fmtDateTime(run.executed_at) : 'Date not recorded'].filter(Boolean).join(' · ')
}

// ── a record ────────────────────────────────────────────────────────────────

const SOURCE_TEXT: Record<string, string> = {
  manual: 'Added by hand',
  test_case: 'A test case links it',
  generation_batch: 'An AI generation',
  knowledge_source: 'A knowledge source',
}
export const sourceText = (source: string): string => SOURCE_TEXT[source] ?? source.replace(/_/g, ' ')

const KNOWN_FROM: Record<string, string> = {
  record: 'its record', link: 'a test case', generation_batch: 'an AI generation', knowledge_source: 'a knowledge source',
}
/** Where a key nobody added is known from: "an AI generation and a knowledge source". */
export function knownFrom(sources: readonly string[]): string {
  return sources.map((source) => KNOWN_FROM[source] ?? source.replace(/_/g, ' ')).join(' and ')
}

/** An address the page may link to: the server checks it too, and this keeps a `javascript:` one out of an `href`. */
export function webAddress(raw: string | null | undefined): string | null {
  if (!raw) return null
  try {
    const { protocol } = new URL(raw)
    return protocol === 'http:' || protocol === 'https:' ? raw : null
  } catch {
    return null
  }
}

// ── the look-up ─────────────────────────────────────────────────────────────

export const LOOKUP_INTRO =
  'TestLookup can read the title and status of a requirement from an issue tracker, when its key is an issue key such as SHOP-41 or #41. Nothing is written there. Keys are looked up every hour, each one at most once a day.'
export const LOOKUP_NOWHERE = 'Nowhere'
/** How long the page waits for an answer it asked for, and how often it looks. */
export const LOOKUP_WAIT_MS = 120_000
export const LOOKUP_EVERY_SECONDS = 4

export const TRACKER_NAMES: Record<RequirementTrackerName, string> = { jira: 'Jira', github: 'GitHub', gitlab: 'GitLab' }

/** "Jira: In progress" under a requirement; null when it was not looked up or not found. */
export function trackerLine(answer: RequirementTrackerAnswer | null | undefined): string | null {
  if (!answer || answer.error || !answer.status) return null
  return `${TRACKER_NAMES[answer.tracker] ?? answer.tracker}: ${answer.status}`
}

/** One line for every member: what is looked up, and when it last was. */
export function lookupLine(lookup: RequirementLookup): string {
  if (!lookup.tracker) return 'Titles and status are not looked up in an issue tracker.'
  const name = TRACKER_NAMES[lookup.tracker] ?? lookup.tracker
  if (lookup.error && !lookup.checked_at) return `Titles and status are looked up in ${name}. ${lookup.error}`
  if (!lookup.checked_at) return `Titles and status are looked up in ${name}. The first look-up has not finished yet.`
  const found = lookup.looked_up - lookup.not_found
  const missing = lookup.not_found > 0 ? `, ${formatNumber(lookup.not_found)} not found` : ''
  return `Titles and status come from ${name}: ${formatNumber(found)} found${missing}, last checked ${fmtDateTime(lookup.checked_at)}.${lookup.error ? ` ${lookup.error}` : ''}`
}

// ── the grid ────────────────────────────────────────────────────────────────

export interface GridColumn { id: string; title: string }

/** The test cases of the shown requirements, in the order they appear; how many there are in all. */
export function gridColumns(items: readonly RequirementMatrixItem[], max = GRID_COLUMNS): { columns: GridColumn[]; total: number } {
  const seen = new Map<string, GridColumn>()
  items.forEach((item) => item.cases.forEach((cell) => {
    if (!seen.has(cell.test_case_id)) seen.set(cell.test_case_id, { id: cell.test_case_id, title: cell.title })
  }))
  const all = [...seen.values()]
  return { columns: all.slice(0, max), total: all.length }
}

export type GridMark = 'passed' | 'failed' | 'blocked' | 'not_run' | 'related' | 'linked'

/** What a square of the grid stands for. Without results a covering link is only a link. */
export function gridMark(cell: RequirementCell, measured: boolean): GridMark {
  if (cell.link_type === 'related') return 'related'
  if (!measured) return 'linked'
  return cell.result ?? 'not_run'
}

export const GRID_MARKS: Record<GridMark, { sign: string; label: string; token: StatusToken }> = {
  passed: { sign: '✓', label: 'Passed', token: RESULT_STATUS_TOKEN.passed },
  failed: { sign: '✕', label: 'Failed', token: RESULT_STATUS_TOKEN.failed },
  blocked: { sign: '!', label: 'Blocked', token: RESULT_STATUS_TOKEN.broken },
  not_run: { sign: '–', label: 'Not run', token: RESULT_STATUS_TOKEN.unknown },
  related: { sign: '·', label: 'Related', token: RESULT_STATUS_TOKEN.unknown },
  linked: { sign: '✓', label: 'Linked', token: RESULT_STATUS_TOKEN.passed },
}
