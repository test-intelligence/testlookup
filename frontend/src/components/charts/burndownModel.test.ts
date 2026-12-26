import { describe, expect, it } from 'vitest'
import { MAX_TIME_TICKS, buildBurndownModel, burndownTick, burndownToChartSeries } from './burndownModel'

const hourly = (hours: number) => Array.from({ length: hours + 1 }, (_, n) => ({
  at: new Date(Date.UTC(2026, 11, 20, 9 + n)).toISOString(), remaining: hours - n,
}))
const daily = (days: number) => Array.from({ length: days + 1 }, (_, n) => ({
  at: new Date(Date.UTC(2026, 11, 1 + n, 12)).toISOString(), remaining: days - n,
}))

describe('the burndown', () => {
  it('keeps every point at its own time, on an axis from 0 in even steps', () => {
    const model = buildBurndownModel([
      { at: '2026-12-20T09:07:00Z', remaining: 4 }, { at: '2026-12-20T10:00:00Z', remaining: 5 }, { at: '2026-12-20T11:42:00Z', remaining: 1 },
    ])
    expect(model.rows.map((row) => row.remaining)).toEqual([4, 5, 1])
    expect(model.rows[1].time - model.rows[0].time).toBe(53 * 60_000)
    expect(model.span).toBe(155 * 60_000)
    expect(model.scale).toMatchObject({ domain: [0, 5], ticks: [0, 1, 2, 3, 4, 5] })
  })

  it('labels hours in a short run and days in a long one, each label once and at most six', () => {
    const short = buildBurndownModel(hourly(30))
    const long = buildBurndownModel(daily(45))
    for (const model of [short, long]) {
      const labels = model.ticks.map((time) => burndownTick(time, model.span))
      expect(labels.length).toBeLessThanOrEqual(MAX_TIME_TICKS)
      expect(new Set(labels).size).toBe(labels.length)
    }
    expect(burndownTick(short.ticks[0], short.span)).toMatch(/^Dec 20, \d\d:00$/)
    expect(burndownTick(long.ticks[0], long.span)).toBe('Dec 1')
  })

  it('labels are evenly apart, also where no point falls: a day without results is not skipped', () => {
    const at = (day: number) => `2026-12-${day}T12:00:00Z`
    const { ticks, span } = buildBurndownModel([{ at: at(14), remaining: 4 }, { at: at(15), remaining: 3 }, { at: at(18), remaining: 1 }])
    expect(ticks.map((time) => burndownTick(time, span))).toEqual(['Dec 14', 'Dec 15', 'Dec 16', 'Dec 17', 'Dec 18'])
    for (const model of [buildBurndownModel(hourly(30)), buildBurndownModel(daily(45))]) {
      const gaps = model.ticks.slice(1).map((time, n) => time - model.ticks[n])
      expect(new Set(gaps).size).toBe(1)
    }
  })

  it('two points on one day carry that day once', () => {
    const model = buildBurndownModel([...daily(3), { at: '2026-12-04T18:00:00Z', remaining: 0 }])
    const labels = model.ticks.map((time) => burndownTick(time, model.span))
    expect(new Set(labels).size).toBe(labels.length)
  })

  it('has nothing to draw without points, and leaves out a time it cannot read', () => {
    expect(buildBurndownModel([])).toMatchObject({ rows: [], span: 0, ticks: [], scale: { domain: [0, 1] } })
    expect(buildBurndownModel([{ at: 'soon', remaining: 3 }, { at: '2026-12-20T09:00:00Z', remaining: 2 }]).rows).toHaveLength(1)
  })

  it('is one series with its times spelled out, for the table and the CSV', () => {
    const series = burndownToChartSeries(buildBurndownModel(hourly(2)))
    expect(series.series).toHaveLength(1)
    expect(series.series[0].label).toBe('Test cases left')
    expect(series.series[0].points.map((point) => point.y)).toEqual([2, 1, 0])
    expect(Object.keys(series.x_labels ?? {})).toEqual(hourly(2).map((point) => point.at))
  })
})
