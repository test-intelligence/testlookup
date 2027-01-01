import { describe, expect, it } from 'vitest'

import { LIBRARY_HEALTH_FIXTURE } from '@/test/testLibraryMocks'
import type { LibraryHealth } from '@/types/test-library'
import {
  automatedPctText,
  bannerFor,
  componentLine,
  GETTING_STARTED_TAG,
  healthComponent,
  HEALTH_LOAD_ERROR_TEXT,
  HEALTH_NEEDS_PROJECT_TEXT,
  LIBRARY_EMPTY_TITLE,
  libraryBand,
} from './libraryHealthModel'
import { HEALTH_BAND_NAMES, HEALTH_SCORE_BANDS, healthBand, scoreBandName } from '@/components/charts/scoreScale'
import { readSourceFile } from '@/test/readSourceFile'

const health = (overrides: Partial<LibraryHealth> = {}): LibraryHealth => ({ ...LIBRARY_HEALTH_FIXTURE, ...overrides })

describe('libraryHealthModel: the banner (W13 TCL-03)', () => {
  it('reads the score, the tag and the facts source from the server answer', () => {
    expect(bannerFor({ projectId: 'project-1', health: health() })).toEqual({
      // Issue 992: 70 is in the good band of every health score (it was "Needs attention" under 85 / 70).
      state: 'ok',
      pillLabel: 'HEALTHY',
      title: 'Library health 70/100',
      factsFrom: LIBRARY_HEALTH_FIXTURE,
    })
    expect(bannerFor({ projectId: 'p', health: health({ score: 91, tag: 'Healthy' }) }).state).toBe('ok')
    expect(bannerFor({ projectId: 'p', health: health({ score: 41, tag: 'At risk' }) })).toMatchObject({ state: 'warn', pillLabel: 'AT RISK' })
    expect(bannerFor({ projectId: 'p', health: health({ score: 12, tag: 'Blocked' }) })).toMatchObject({ state: 'fail', pillLabel: 'BLOCKED' })
  })

  // Issue 992: the band is the shared scale's, for every score; the words are the scale's own names.
  it('bands every score like the shared health scale: 33 and 66, Blocked / At risk / Healthy', () => {
    for (let score = 0; score <= 100; score++) {
      const band = libraryBand(health({ score, tag: scoreBandName(score, 'health') }))
      expect(band, String(score)).toEqual({
        band: healthBand(score),
        name: scoreBandName(score, 'health'),
        state: ({ good: 'ok', warn: 'warn', bad: 'fail' } as const)[healthBand(score)],
      })
    }
    expect([32, 33, 65, 66].map((score) => libraryBand(health({ score, tag: 'x' }))?.name)).toEqual(['Blocked', 'At risk', 'At risk', 'Healthy'])
    expect(HEALTH_SCORE_BANDS).toEqual({ direction: 'higher-is-better', thresholds: [33, 66] })
    // Not a band: a library too small to rate, and one that is not measured.
    expect(libraryBand(health({ score: 65, tag: GETTING_STARTED_TAG }))).toBeNull()
    expect(libraryBand(health({ measured: false, score: null, tag: null }))).toBeNull()
  })

  it("the server's copy of the scale is this one (core/score_scale.py and the tags mirrored from it)", async () => {
    const scale = await readSourceFile('../backend/app/core/score_scale.py')
    const edges = /HEALTH_SCORE_BAND_EDGES[^=]*=\s*\(([^)]*)\)/.exec(scale)
    const names = /HEALTH_SCORE_BAND_NAMES[^=]*=\s*\(([^)]*)\)/.exec(scale)
    expect(edges?.[1].split(',').map((n) => Number(n.trim()))).toEqual([...HEALTH_SCORE_BANDS.thresholds])
    expect(names?.[1].match(/"([^"]*)"/g)?.map((n) => n.slice(1, -1))).toEqual([...HEALTH_BAND_NAMES])
    const vocab = await readSourceFile('../backend/app/core/test_library_vocab.py')
    const tags = /^HEALTH_TAGS[^=]*=\s*\(([^)]*)\)/m.exec(vocab)
    const thresholds = /^HEALTH_TAG_THRESHOLDS[^=]*=\s*\(([^)]*)\)/m.exec(vocab)
    // The server lists the best band first.
    expect(tags?.[1].match(/"([^"]*)"/g)?.map((n) => n.slice(1, -1))).toEqual([...HEALTH_BAND_NAMES].reverse())
    expect(thresholds?.[1].split(',').map((n) => Number(n.trim()))).toEqual([...HEALTH_SCORE_BANDS.thresholds].reverse())
  })

  it('D-65: "Getting started" is a fourth state: pending, its own pill, the facts kept; the three words unchanged', () => {
    expect(bannerFor({ projectId: 'p', health: health({ score: 65, tag: GETTING_STARTED_TAG }) })).toEqual({
      state: 'pending',
      pillLabel: 'GETTING STARTED',
      title: 'Library health: not enough cases to rate yet',
      factsFrom: { ...LIBRARY_HEALTH_FIXTURE, score: 65, tag: GETTING_STARTED_TAG },
    })
    expect(bannerFor({ projectId: 'p', health: health({ score: 50, tag: 'At risk' }) }).pillLabel).toBe('AT RISK')
    expect(bannerFor({ projectId: 'p', health: health({ score: 20, tag: 'Blocked' }) }).pillLabel).toBe('BLOCKED')
  })

  it('All Projects asks nothing and says why: pending, no facts', () => {
    expect(bannerFor({ projectId: null, health: undefined })).toEqual({
      state: 'pending', title: HEALTH_NEEDS_PROJECT_TEXT, factsFrom: null,
    })
    expect(HEALTH_NEEDS_PROJECT_TEXT).toBe('Choose a project: library health is per project.')
  })

  it('loading and failed reads are pending with no facts, never zeros', () => {
    expect(bannerFor({ projectId: 'p', health: undefined })).toMatchObject({ state: 'pending', factsFrom: null })
    expect(bannerFor({ projectId: 'p', health: undefined, error: new Error('x') })).toEqual({
      state: 'pending', title: HEALTH_LOAD_ERROR_TEXT, factsFrom: null,
    })
    expect(HEALTH_LOAD_ERROR_TEXT).toBe('Could not load library health.')
  })

  it('an unmeasured library (no authored case) is pending: "No authored test cases yet"', () => {
    const empty = health({ measured: false, score: null, tag: null, total_cases: 0 })
    expect(bannerFor({ projectId: 'p', health: empty })).toEqual({ state: 'pending', title: LIBRARY_EMPTY_TITLE, factsFrom: null })
    expect(LIBRARY_EMPTY_TITLE).toBe('No authored test cases yet')
  })
})

describe('libraryHealthModel: the component lines', () => {
  it('prints the label, the rounded value and the server sentence with both numbers', () => {
    const automation = healthComponent(health(), 'automation')
    expect(automation && componentLine(automation)).toBe('Automated 33 · 1 of 3 cases automated (target 60 %)')
    const review = healthComponent(health(), 'review_freshness')
    expect(review && componentLine(review)).toBe('Review freshness 64 · the oldest of 1 review has waited 5 days (target under 14)')
  })

  it('an unmeasured component says "not measured", never 0', () => {
    expect(componentLine({ key: 'stale_drafts', label: 'Stale drafts', weight: 0.2, measured: false, value: null, detail: '' }))
      .toBe('Stale drafts · not measured')
  })

  it('the Automated percentage is the rounded component value, or not measured', () => {
    expect(automatedPctText(health())).toBe('33%')
    expect(automatedPctText(undefined)).toBe('not measured')
    expect(automatedPctText(health({ components: [] }))).toBe('not measured')
  })
})
