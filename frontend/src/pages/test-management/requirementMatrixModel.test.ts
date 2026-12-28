/** TM-7: the words of the Requirements section, what a grid square stands for, and which addresses it links to. */
import { describe, expect, it } from 'vitest'
import { cell, item, lookup, matrix, run } from '@/test/requirementMocks'
import { fmtDateTime } from './format'
import {
  casesLine, countsLine, gridColumns, gridMark, knownFrom, lookupLine, resultsLine, runFacts, runLine, trackerLine, unrecordedLine, webAddress,
} from './requirementMatrixModel'

describe('requirementMatrixModel', () => {
  it('says whose results are counted, and what to do while there are none', () => {
    expect(resultsLine(matrix([]))).toBe('From 3 closed test plan runs.')
    expect(resultsLine(matrix([], { release: { id: 'r', name: 'Release 2.4' }, results: { measured: true, closed_runs: 1 } }))).toBe('From 1 closed test plan run of Release 2.4.')
    expect(resultsLine(matrix([], { baseline: { id: 'b', name: 'Sign-off' } }))).toBe('From 3 closed test plan runs, on the versions frozen in Sign-off.')
    expect(resultsLine(matrix([], { results: { measured: true, closed_runs: 0 } }))).toMatch(/^No test plan run is closed yet, so no requirement is verified/)
    expect(resultsLine(matrix([], { results: { measured: false, reason: 'Test plan runs are off for this project.' } }))).toBe('Test plan runs are off for this project.')
  })

  it('counts test cases and results, one and many', () => {
    expect(casesLine({ linked_cases: 0, covering_cases: 0 })).toBe('0')
    expect(casesLine({ linked_cases: 3, covering_cases: 3 })).toBe('3')
    expect(casesLine({ linked_cases: 3, covering_cases: 1 })).toBe('3 (2 related)')
    expect(countsLine({ passed: 2, failed: 1, blocked: 0, not_run: 1 })).toBe('1 failed, 2 passed, 1 not run')
    expect(countsLine(null)).toBe('')
    expect(unrecordedLine(0)).toBeNull()
    expect(unrecordedLine(1)).toBe('1 test case of this baseline was saved before versions kept their requirements, so its links are not known.')
    expect(unrecordedLine(12)).toMatch(/^12 test cases of this baseline were saved .* so their links are not known\.$/)
    expect(runLine(cell(1, 'A', { run: run() }))).toBe('Release regression 2, Staging')
    expect(runLine(cell(1, 'A', { run: run({ environment: null }) }))).toBe('Release regression 2')
    // Two releases often have a run of the same name, so the release stands under it.
    expect(runFacts(run())).toBe(`Release 2.4 · ${fmtDateTime(run().executed_at as string)}`)
    expect(runFacts(run({ release_name: null, executed_at: null }))).toBe('Date not recorded')
    expect(knownFrom(['generation_batch', 'knowledge_source'])).toBe('an AI generation and a knowledge source')
  })

  it('links only to web addresses', () => {
    expect(webAddress('https://tracker.example/browse/SHOP-41')).toBe('https://tracker.example/browse/SHOP-41')
    // eslint-disable-next-line no-script-url
    for (const bad of [null, '', 'javascript:alert(1)', 'data:text/html,x', '/relative', 'SHOP-41']) expect(webAddress(bad)).toBeNull()
  })

  it('says what the tracker answered and how the last look-up went', () => {
    const answer = { tracker: 'jira' as const, status: 'In progress', checked_at: '2026-12-20T10:00:00Z' }
    expect(trackerLine(answer)).toBe('Jira: In progress')
    expect(trackerLine({ ...answer, error: 'Jira has no issue SHOP-41.' })).toBeNull()
    expect(trackerLine(null)).toBeNull()
    expect(lookupLine(lookup())).toBe('Titles and status are not looked up in an issue tracker.')
    expect(lookupLine(lookup({ tracker: 'jira' }))).toMatch(/The first look-up has not finished yet\.$/)
    expect(lookupLine(lookup({ tracker: 'jira', error: 'Jira refused the sign-in.' }))).toBe('Titles and status are looked up in Jira. Jira refused the sign-in.')
    expect(lookupLine(lookup({ tracker: 'github', checked_at: '2026-12-20T10:00:00Z', looked_up: 12, not_found: 2 }))).toMatch(/^Titles and status come from GitHub: 10 found, 2 not found, last checked .+\.$/)
  })

  it('draws each shared test case as one column, at most as many as asked for', () => {
    const items = [
      item('A-1', { cases: [cell(1, 'One'), cell(2, 'Two')] }), item('A-2', { cases: [cell(2, 'Two'), cell(3, 'Three')] }), item('A-3', { cases: [] }),
    ]
    expect(gridColumns(items).columns.map((column) => column.title)).toEqual(['One', 'Two', 'Three'])
    expect(gridColumns(items, 2)).toEqual({ columns: [expect.objectContaining({ title: 'One' }), expect.objectContaining({ title: 'Two' })], total: 3 })
  })

  it('marks a square by the result, and a related link never as a result', () => {
    expect(gridMark(cell(1, 'A', { result: 'failed' }), true)).toBe('failed')
    expect(gridMark(cell(1, 'A'), true)).toBe('not_run')
    expect(gridMark(cell(1, 'A', { link_type: 'related', result: 'passed' }), true)).toBe('related')
    expect(gridMark(cell(1, 'A'), false)).toBe('linked')
  })
})
