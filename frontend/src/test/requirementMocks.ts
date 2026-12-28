/** TM-7: requirements with their test cases, for the tests of the Requirements screens. */
import type { Requirement, RequirementCell, RequirementLookup, RequirementMatrix, RequirementMatrixItem } from '@/types/requirements'

export const REQUIREMENT_ID = '9f700000-0000-4000-8000-000000000001'
export const RUN_ID = '9f500000-0000-4000-8000-000000000001'

export const cell = (n: number, title: string, over: Partial<RequirementCell> = {}): RequirementCell => ({
  test_case_id: `6f000000-0000-4000-8000-00000000000${n}`, title, status: 'active', version: 2, link_type: 'verifies', result: null, run: null, ...over,
})

export const run = (over: Partial<NonNullable<RequirementCell['run']>> = {}): NonNullable<RequirementCell['run']> => ({
  id: RUN_ID, plan_id: 'pl-1', name: 'Release regression 2', number: 2, environment: 'Staging', release_name: 'Release 2.4',
  executed_at: '2026-12-20T10:00:00Z', environments: 1, ...over,
})

export const item = (key: string, over: Partial<RequirementMatrixItem> = {}): RequirementMatrixItem => ({
  requirement_id: REQUIREMENT_ID, key, normalized_key: key.toUpperCase(), title: `Title of ${key}`, source: 'manual', sources: ['record', 'link'],
  external_url: null, tracker: null, coverage: 'verified', linked_cases: 1, covering_cases: 1, result: 'verified',
  result_counts: { passed: 1, failed: 0, blocked: 0, not_run: 0 },
  cases: [cell(1, 'Pay with a saved card', { result: 'passed', run: run() })], ...over,
})

export const matrix = (items: RequirementMatrixItem[], over: Partial<RequirementMatrix> = {}): RequirementMatrix => {
  const tally = <K extends string>(states: readonly K[], of: (one: RequirementMatrixItem) => string | null | undefined) =>
    Object.fromEntries(states.map((state) => [state, items.filter((one) => of(one) === state).length])) as Record<K, number>
  return {
    project_id: 'pr-1', release: null, baseline: null, results: { measured: true, reason: null, closed_runs: 3 }, cases_without_recorded_links: 0,
    summary: {
      requirements: items.length,
      coverage: tally(['no_link', 'related_only', 'partly_verified', 'verified'] as const, (one) => one.coverage),
      result: tally(['failed', 'blocked', 'not_covered', 'not_run', 'partly_verified', 'verified'] as const, (one) => one.result),
    },
    truncated: false, reason: null, items, total: items.length, page: 1, size: 25, pages: 1, ...over,
  }
}

export const record = (over: Partial<Requirement> = {}): Requirement => ({
  id: REQUIREMENT_ID, project_id: 'pr-1', key: 'SHOP-41', normalized_key: 'SHOP-41', title: 'Title of SHOP-41', description: 'A returning customer can pay.',
  status: 'active', source: 'manual', external_url: null, tracker: null, created_by_name: 'Tess Tester',
  created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-01T10:00:00Z', ...over,
})

export const lookup = (over: Partial<RequirementLookup> = {}): RequirementLookup => ({
  project_id: 'pr-1', tracker: null, checked_at: null, error: null, looked_up: 0, not_found: 0,
  trackers: [
    { tracker: 'jira', name: 'Jira', available: true, reason: null },
    { tracker: 'github', name: 'GitHub', available: false, reason: 'This project has no GitHub connection that is switched on.' },
    { tracker: 'gitlab', name: 'GitLab', available: false, reason: 'This project has no GitLab connection that is switched on.' },
  ], ...over,
})
