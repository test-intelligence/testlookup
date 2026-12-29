/**
 * TM-9: the words and the lines of the "Data from earlier versions" card on /settings/storage. Pure: no React, no
 * I/O. The counts and the reports are the server's (`services/data_upgrade_service.py`).
 */
import type { DataBackfill, DataUpgrade, DataUpgradeName } from '@/types/dataUpgrade'
import { serverReason } from '@/services/apiErrors'
import { formatDateTime, formatNumber } from '@/utils/formatters'

export const UPGRADE_TEXT = {
  heading: 'Data from earlier versions',
  explainer:
    'Plan runs, change histories and requirement records are newer than version 0.1.1. Bring in what you recorded before the upgrade. Your existing records do not change.',
  compareNow: 'Compare now',
  comparing: 'Comparing…',
  bringIn: 'Bring in',
  working: 'Working…',
  loadError: 'Could not load what is left to bring in.',
  queued: 'Started.',
  compareQueued: 'Comparison started.',
  couldNotQueue: 'Could not start it.',
  notStarted: 'It was queued two minutes ago and has not started. Check that the worker is running.',
  showDifferences: 'Show differences',
  hideDifferences: 'Hide differences',
} as const

interface KindWords {
  title: string
  about: string
  /** What is counted: one, many. */
  unit: readonly [string, string]
  /** What a backfill writes: one, many. */
  writes: readonly [string, string]
}

export const KIND_WORDS: Record<DataUpgradeName, KindWords> = {
  test_plan_runs: {
    title: 'Test plan results',
    about: 'The results recorded on a plan go into a run of that plan.',
    unit: ['plan', 'plans'],
    writes: ['result', 'results'],
  },
  test_plan_history: {
    title: 'Test plan history',
    about: 'Each plan gets its first version.',
    unit: ['plan', 'plans'],
    writes: ['version', 'versions'],
  },
  test_strategy_history: {
    title: 'Test strategy history',
    about: 'Each strategy gets its first version.',
    unit: ['strategy', 'strategies'],
    writes: ['version', 'versions'],
  },
  requirements: {
    title: 'Requirements',
    about: 'Each requirement key that test cases link gets a record.',
    unit: ['link', 'links'],
    writes: ['link', 'links'],
  },
}

const counted = (count: number, [one, many]: readonly [string, string]) =>
  `${formatNumber(count)} ${count === 1 ? one : many}`

const numberIn = (run: DataBackfill, key: string): number => {
  const value = run.report[key]
  return typeof value === 'number' ? value : 0
}

// ── What a row says ──────────────────────────────────────────────────────────

export type Tone = 'plain' | 'muted' | 'good' | 'warning' | 'bad'
export interface Line {
  text: string
  tone: Tone
}

/** What is left, or what is going on. */
export function statusLine(kind: DataUpgrade): Line {
  const words = KIND_WORDS[kind.name]
  if (kind.running) return { text: 'Working now.', tone: 'plain' }
  if (kind.waiting === 0) return { text: 'Nothing left to bring in.', tone: 'good' }
  if (kind.stopped) return { text: 'Stopped before it was done. Bring in again to go on where it stopped.', tone: 'warning' }
  if (kind.last_copy?.state === 'failed') {
    return { text: kind.last_copy.error ?? 'The last run did not finish. Bring in again to go on.', tone: 'bad' }
  }
  return { text: `${formatNumber(kind.waiting)} of ${counted(kind.total, words.unit)} to bring in.`, tone: 'plain' }
}

/** What the newest backfill wrote; nothing before the first one ended. */
export function copyLine(kind: DataUpgrade): string | null {
  const run = kind.last_copy
  if (!run?.finished_at) return null
  const written = numberIn(run, kind.name === 'test_plan_runs' ? 'results' : 'written')
  const latestOnly = numberIn(run, 'latest_only')
  return [
    `Brought in ${formatDateTime(run.finished_at)}: ${counted(written, KIND_WORDS[kind.name].writes)}`,
    ...(latestOnly > 0 ? [`for ${formatNumber(latestOnly)} only the latest result is known`] : []),
  ].join(', ') + '.'
}

export const driftOf = (kind: DataUpgrade): number => (kind.last_check ? numberIn(kind.last_check, 'drift') : 0)

/** The newest comparison. */
export function checkLine(kind: DataUpgrade): Line {
  const check = kind.last_check
  if (!check) return { text: 'Not compared yet. The comparison runs every night.', tone: 'muted' }
  const when = `Compared ${formatDateTime(check.started_at)}`
  const drift = driftOf(kind)
  if (drift > 0) return { text: `${when}: ${counted(drift, ['difference', 'differences'])}.`, tone: 'bad' }
  return { text: `${when}: no differences in ${counted(numberIn(check, 'checked'), KIND_WORDS[kind.name].unit)}.`, tone: 'muted' }
}

/** The differences a comparison names (at most 50), one line each. */
export function differenceLines(kind: DataUpgrade): string[] {
  const sample = kind.last_check?.report.sample
  if (!Array.isArray(sample)) return []
  return sample.map((entry) => {
    const row = (entry ?? {}) as Record<string, unknown>
    const text = (key: string) => (typeof row[key] === 'string' && row[key] ? String(row[key]).replace(/_/g, ' ') : null)
    const named = (key: string) => (typeof row[key] === 'string' && row[key] ? String(row[key]) : 'Without a name')
    if (kind.name === 'test_plan_runs') {
      return `${named('test_case')}: the plan shows ${text('plan_shows') ?? 'nothing'}, its run holds ${text('run_holds') ?? 'nothing'}`
    }
    if (kind.name === 'requirements') return `${named('name')}: linked to ${named('key')}, recorded as ${named('record_key')}`
    return `${named('name')}: its newest version is not what it says now`
  })
}

/** What the comparison found beyond the lines it names. */
export function unlistedLine(kind: DataUpgrade): string | null {
  const more = driftOf(kind) - differenceLines(kind).length
  return more > 0 ? `… and ${counted(more, ['more difference', 'more differences'])}.` : null
}

// ── Waiting for something the card queued ────────────────────────────────────

export type Queued = DataUpgradeName | 'compare'

/** Per kind, what the list said when it was queued. */
export type Marks = Partial<Record<DataUpgradeName, string>>

const stamp = (run: DataBackfill | null) => (run ? `${run.id} ${run.state} ${run.updated_at}` : '')

/** What the list says now about what is queued. */
export function marksOf(list: DataUpgrade[] | undefined, queued: Queued): Marks {
  return Object.fromEntries(
    (list ?? [])
      .filter((kind) => queued === 'compare' || kind.name === queued)
      .map((kind) => [kind.name, stamp(queued === 'compare' ? kind.last_check : kind.last_copy)]),
  )
}

/** True until the list shows it: a backfill that began, or a comparison that ended for every kind. */
export function stillWaiting(list: DataUpgrade[] | undefined, queued: Queued, from: Marks): boolean {
  const now = marksOf(list, queued)
  return (Object.keys(from) as DataUpgradeName[]).some((name) => now[name] === from[name])
}

/** The server's sentence for a refused start, never "Request failed with status code 503". */
export function refusalSentence(error: unknown): string {
  return serverReason(error) || UPGRADE_TEXT.couldNotQueue
}
