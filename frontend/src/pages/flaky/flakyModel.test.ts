import { describe, expect, it } from 'vitest'

import {
  CONSISTENT_FAILURE_MARK,
  activeNowText,
  flakySubtitle,
  intermittentFirst,
  isIntermittent,
  overCapText,
  percentToRate,
  policyDefaultsText,
  rateToPercent,
  slaDueText,
} from './flakyModel'

describe('flakySubtitle', () => {
  it('says nothing about the count before there is one (E2E 2026-10-10)', () => {
    // The Flaky tests header read "0 flaky tests · 0 quarantine candidates"
    // while the request was still running -- 30 s on the reference K3s install -- and the
    // list then showed two flaky tests.
    expect(flakySubtitle(undefined)).toBe('Counting flaky tests · last 30 days')
    expect(flakySubtitle(undefined)).not.toMatch(/\b0 flaky/)
  })

  it('states a measured zero as zero, and agrees in number', () => {
    expect(flakySubtitle({ total_flaky: 0, quarantine_candidates: 0 })).toBe(
      '0 flaky tests · 0 quarantine candidates · last 30 days',
    )
    expect(flakySubtitle({ total_flaky: 1, quarantine_candidates: 1 })).toBe(
      '1 flaky test · 1 quarantine candidate · last 30 days',
    )
  })
})

describe('the header and the Detected tab agree (D-49)', () => {
  const entries = Array.from({ length: 28 }, () => ({}))

  it('names every flagged row and the flaky ones among them', () => {
    const line = flakySubtitle({ total_flaky: 4, quarantine_candidates: 0, entries })
    expect(line).toBe('28 tests flagged · 4 flaky (pass and fail alternately) · 0 quarantine candidates · last 30 days')
  })

  it('agrees in number for one row', () => {
    expect(flakySubtitle({ total_flaky: 1, quarantine_candidates: 1, entries: [{}] })).toBe(
      '1 test flagged · 1 flaky (pass and fail alternately) · 1 quarantine candidate · last 30 days',
    )
  })
})

describe('isIntermittent mirrors the backend rule behind total_flaky (D-51)', () => {
  it.each([
    [['PASSED', 'FAILED', 'PASSED', 'FAILED'], true],
    [['PASSED', 'FAILED', 'PASSED'], true],
    [['PASSED', 'BROKEN', 'PASSED'], true],
    [['PASSED', 'TestStatus.FAILED', 'PASSED'], true],
    [['FLAKY (manual triage)'], true],
    [['PASSED', 'FAILED', 'FAILED', 'FAILED'], false], // one change: a regression
    [['FAILED', 'FAILED'], false],
    [[], false],
  ])('%j -> %s', (history, expected) => {
    expect(isIntermittent(history)).toBe(expected)
  })

  it('puts the intermittent rows first, each group in its incoming order', () => {
    const flaky = ['PASSED', 'FAILED', 'PASSED']
    const steady = ['PASSED', 'FAILED', 'FAILED']
    const rows = [
      { id: 'r1', status_history: steady },
      { id: 'f1', status_history: flaky },
      { id: 'r2', status_history: steady },
      { id: 'f2', status_history: flaky },
    ]
    expect(intermittentFirst(rows).map((r) => r.id)).toEqual(['f1', 'f2', 'r1', 'r2'])
  })

  it('names the mark in plain words', () => {
    expect(CONSISTENT_FAILURE_MARK).toBe('consistent failure: look for a regression')
  })
})

describe('the quarantine policy rules (W09 FLK-02)', () => {
  it.each([
    [12, 8, "12 tests are quarantined; this project's policy warns past 8."],
    [2, 1, "2 tests are quarantined; this project's policy warns past 1."],
    [8, 8, null], // at the cap is not past it
    [3, 8, null],
    [12, 0, null], // 0 = no limit
    [undefined, 8, null], // no count yet
    [12, undefined, null], // no policy (a failed or malformed read)
    [Number.NaN, 8, null],
  ])('overCapText(%s, %s)', (active, cap, expected) => {
    expect(overCapText(active, cap)).toBe(expected)
  })

  it.each([
    [3, 8, '3 of 8 active now.'],
    [0, 8, '0 of 8 active now.'],
    [3, 0, '3 active now; no limit.'],
    [3, null, '3 active now.'],
    [undefined, 8, null],
  ])('activeNowText(%s, %s)', (active, cap, expected) => {
    expect(activeNowText(active, cap)).toBe(expected)
  })

  const NOW = new Date('2026-10-16T12:00:00Z')
  it.each([
    ['2026-10-23T09:00:00Z', 'SLA due 23 Oct'],
    ['2026-10-16T12:00:01Z', 'SLA due 16 Oct'],
    ['2027-01-02T00:00:00Z', 'SLA due 2 Jan 2027'],
    ['2026-10-16T11:59:59Z', null], // already past: the row says "stale" instead
    [null, null],
    [undefined, null],
    ['', null],
    ['not a date', null],
  ])('slaDueText(%s)', (staleAt, expected) => {
    expect(slaDueText(staleAt, NOW)).toBe(expected)
  })

  it('round-trips the failure rate through the card percent', () => {
    expect(rateToPercent(0.2)).toBe(20)
    expect(rateToPercent(0.125)).toBe(12.5)
    expect(percentToRate(20)).toBe(0.2)
    expect(percentToRate(35)).toBe(0.35)
    expect(percentToRate(12.5)).toBe(0.125)
  })

  it('builds the defaults sentence from the answer, never from literals', () => {
    expect(policyDefaultsText({ sla_days: 14, promote_after_passes: 20, detection_flip_rate_threshold: 0.2, detection_min_runs: 10 }))
      .toBe('Using defaults: SLA 14 days, end quarantine after 20 passes, detection 20 % over 10 runs.')
    expect(policyDefaultsText({ sla_days: 30, promote_after_passes: 5, detection_flip_rate_threshold: 0.35, detection_min_runs: 4 }))
      .toBe('Using defaults: SLA 30 days, end quarantine after 5 passes, detection 35 % over 4 runs.')
  })
})
