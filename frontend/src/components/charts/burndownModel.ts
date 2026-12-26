/**
 * The pure model behind the Burndown chart of a test plan run (TM-5 X8): how
 * many test cases had no result yet, over time.
 *
 * The points come from the server, an hour or a whole number of days apart,
 * with the run's start before them and its end (or now) after them, so their
 * distance is not always the same: the axis is time, not a list of labels.
 * Times read in the viewer's zone, as everywhere on the run's page.
 */
import type { SeriesChart } from '@/lib/viz/contracts'
import { formatCompactDateTime } from '@/utils/formatters'
import { zeroBasedScale, type NiceScale } from './niceScale'

export const BURNDOWN_LABEL = 'Test cases left'
/** At most this many labels on the time axis. */
export const MAX_TIME_TICKS = 6

export interface BurndownPoint {
  /** ISO time. */
  at: string
  remaining: number
}

export interface BurndownRow {
  at: string
  /** `at` in milliseconds: the axis. */
  time: number
  remaining: number
}

export interface BurndownModel {
  rows: BurndownRow[]
  /** From the first point to the last, in milliseconds. */
  span: number
  /** The axis of the test cases left: from 0, in even steps. */
  scale: NiceScale
  /** The times that carry a label, each label once. */
  ticks: number[]
}

const HOUR_MS = 3_600_000
const DAY_MS = 86_400_000

const DAY = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' })

const isShort = (span: number): boolean => span <= 2 * DAY_MS

/** A time on the axis: with the hour while the run is at most two days long, else the day. */
export function burndownTick(time: number, span: number): string {
  return isShort(span) ? formatCompactDateTime(new Date(time).toISOString()) : DAY.format(new Date(time))
}

/** The labelled times: the start, then every so many whole hours or days, evenly. Each label is there once. */
function ticksOf(start: number, span: number): number[] {
  const unit = isShort(span) ? HOUR_MS : DAY_MS
  const step = unit * Math.max(1, Math.ceil(Math.floor(span / unit) / (MAX_TIME_TICKS - 1)))
  const seen = new Set<string>()
  const ticks: number[] = []
  for (let time = start; time <= start + span; time += step) {
    const label = burndownTick(time, span)
    // The day the clocks go back is 25 hours long: its label could come twice.
    if (!seen.has(label)) ticks.push(time)
    seen.add(label)
  }
  return ticks
}

export function buildBurndownModel(points: readonly BurndownPoint[]): BurndownModel {
  const rows = points
    .map(({ at, remaining }) => ({ at, time: Date.parse(at), remaining }))
    .filter((row) => Number.isFinite(row.time))
  const span = rows.length ? rows[rows.length - 1].time - rows[0].time : 0
  return {
    rows, span,
    scale: zeroBasedScale(rows.reduce((most, row) => Math.max(most, row.remaining), 0), { integer: true }),
    ticks: rows.length ? ticksOf(rows[0].time, span) : [],
  }
}

/** The model as a C3 series, for the frame's summary, table view and CSV. */
export function burndownToChartSeries(model: BurndownModel): SeriesChart {
  return {
    kind: 'series',
    dimensions: ['time'],
    x_type: 'time',
    x_labels: Object.fromEntries(model.rows.map((row) => [row.at, formatCompactDateTime(row.at)])),
    series: [{
      key: 'remaining',
      label: BURNDOWN_LABEL,
      points: model.rows.map((row) => ({ x: row.at, y: row.remaining, n: row.remaining })),
    }],
  }
}
