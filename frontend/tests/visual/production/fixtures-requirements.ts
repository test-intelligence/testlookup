/**
 * TM-7 "requirements" hermetic answers: the world `tests/ci-e2e/test-requirements.spec.ts` and
 * `prod-requirements.visual.spec.ts` open. It COMPOSES `baselinesWorld()` (never edits it) and lists its own handlers
 * FIRST (first match wins).
 *
 * Eight requirements of one project: one verified, one partly, one failed, one blocked, one not run, one that is only
 * related to a test case, one with none, and REQ-PAY-09, which an AI generation names and nobody added. The matrix is
 * computed from their links, as the server does it: a filter, a page, one key, the totals of all. Release 2.4 counts
 * its own runs only; the baseline "Release 2.3" has two test cases whose requirements were not kept.
 *
 * Titles come from Jira while the look-up is on; a look-up that is asked for has its answer at the second read. What a
 * role may do comes from `GET /me/permissions`, as the server answers it. Every write is recorded (`writes`).
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID, USER } from './fixtures'
import { baselinesWorld, BASELINE_23, BASELINE_24, type BaselinesOptions } from './fixtures-baselines'
import { recordIn, tmCaseId } from './fixtures-in-page-b'
import { RUN_1, RUN_2 } from './fixtures-plan-runs'
import { OTHER_EDITOR } from './fixtures-test-case-editing'

type Row = Record<string, unknown>
type Result = 'passed' | 'failed' | 'blocked' | null

export const REQUIREMENTS_API = '/api/v1/test-management/requirements'
export const MATRIX_API = '/api/v1/test-management/traceability/matrix'
export const LOOKUP_API = '/api/v1/test-management/traceability/look-up'
export const RELEASE_24 = '9f710000-0000-4000-8000-000000000024'
export const RUNS_ARE_OFF = 'Test plan runs are off for this project, so only the links are counted.'
export const keyTaken = (key: string) => `${key} is already a requirement of this project.`

export interface RequirementsOptions extends BaselinesOptions {
  /** The project has no requirement. */
  empty?: boolean
  /** Test plan runs are off, so only the links are counted. */
  linksOnly?: boolean
  /** Keys are looked up in Jira. */
  jira?: boolean
}

interface Link { case: number; title: string; type: string; status: string; version: number; result: Result; release: boolean; run: string | null; days: number; environments?: number }
interface Requirement { id: string | null; key: string; title: string | null; description: string | null; source: string | null; sources: string[]; url: string | null; jira: [string, string] | null; retired?: boolean; links: Link[] }

const CASES: Record<number, string> = {
  1: 'Pay with a saved card', 2: 'Refund an order in two parts', 3: 'Sign in with a one-time code', 4: 'Export the monthly statement',
  5: 'Pay by bank transfer', 6: 'Pay in another currency', 7: 'See the receipt after a payment', 8: 'Lock the account after five wrong codes',
}
const link = (n: number, result: Result, over: Partial<Link> = {}): Link => ({
  case: n, title: CASES[n], type: 'verifies', status: 'active', version: 2, result, release: true, run: result ? 'Sprint 42 regression 2' : null, days: 2, ...over,
})
const requirement = (n: number, key: string, title: string | null, links: Link[], over: Partial<Requirement> = {}): Requirement => ({
  id: `9f700000-0000-4000-8000-0000000000${String(n).padStart(2, '0')}`, key, title, description: null, source: 'manual', sources: links.length ? ['record', 'link'] : ['record'],
  url: null, jira: null, links, ...over,
})

export const seeded = (): Requirement[] => [
  requirement(1, 'SHOP-41', 'A returning customer pays with a saved card', [link(1, 'passed'), link(7, 'passed', { run: 'Sprint 41 regression 1', release: false, days: 16 })], {
    description: 'A customer who paid before picks the saved card and pays without typing it again.\nThe card is shown by its last four digits only.',
    url: 'https://wiki.example.com/requirements/shop-41', jira: ['Pay with a saved card', 'Done'],
  }),
  requirement(2, 'SHOP-42', 'An order can be refunded in parts', [
    link(2, 'failed', { environments: 2 }), link(1, 'passed'), link(4, null, { type: 'related' }),
  ], { jira: ['Refund an order in parts', 'In progress'] }),
  requirement(3, 'SHOP-43', 'Payment in the currency of the customer', [link(6, 'blocked')], { jira: ['Payment currencies', 'In review'] }),
  requirement(4, 'SHOP-44', 'Payment by bank transfer', [link(5, 'passed', { type: 'partially_verifies' })]),
  requirement(5, 'SHOP-50', 'An account is locked after five wrong codes', [link(8, null, { status: 'approved', version: 1 }), link(3, null, { version: 1 })]),
  requirement(6, 'SHOP-51', 'Statements are kept for seven years', [link(4, 'passed', { type: 'related' })]),
  requirement(7, 'SHOP-60', 'Gift cards', []),
  requirement(8, 'REQ-PAY-09', null, [], { id: null, source: null, sources: ['generation_batch'] }),
  requirement(9, 'SHOP-12', 'Receipts are sent by fax', [], { retired: true }),
  requirement(10, 'SHOP-13', 'Pay by cheque', [link(5, null, { type: 'related' })], { retired: true }),
]

const coverage = (one: Requirement): string => {
  const types = one.links.map((l) => l.type)
  if (types.includes('verifies')) return 'verified'
  if (types.includes('partially_verifies')) return 'partly_verified'
  return types.length ? 'related_only' : 'no_link'
}
const COVERAGES = ['no_link', 'related_only', 'partly_verified', 'verified']
const RESULTS = ['failed', 'blocked', 'not_covered', 'not_run', 'partly_verified', 'verified']

export function requirementsWorld(options: RequirementsOptions = {}) {
  const base = baselinesWorld(options)
  const actor = options.user ?? USER
  const writer = ['QA_LEAD', 'ADMIN', 'PRODUCT_MANAGER'].includes(String(actor.role))
  let requirements: Requirement[] = options.empty ? [] : seeded()
  const lookup = { tracker: options.jira ? 'jira' : null as string | null, checkedAt: options.jira ? isoAgo(0) : null as string | null, waiting: 0 }

  const answer = (one: Requirement): Row | null => (lookup.tracker && lookup.checkedAt && one.id ? {
    tracker: 'jira', title: one.jira?.[0] ?? null, status: one.jira?.[1] ?? null, url: one.jira ? `https://jira.example.com/browse/${one.key}` : null,
    checked_at: lookup.checkedAt, error: one.jira ? null : `Jira has no issue ${one.key}, or the connection cannot read it.`,
  } : null)
  const matrixItem = (one: Requirement, release: boolean, fixed: boolean): Row => {
    const links = one.links.map((l) => ({ ...l, result: options.linksOnly || (release && !l.release) ? null : l.result }))
    const covering = links.filter((l) => l.type !== 'related')
    const tally = (result: Result) => covering.filter((l) => l.result === result).length
    const state = covering.length === 0 ? 'not_covered'
      : tally('failed') ? 'failed' : tally('blocked') ? 'blocked'
        : covering.some((l) => l.type === 'verifies' && l.result === 'passed') ? 'verified' : tally('passed') ? 'partly_verified' : 'not_run'
    return {
      requirement_id: one.id, key: one.key, normalized_key: one.key, title: one.title, source: one.source, sources: one.sources, external_url: one.url,
      tracker: answer(one), coverage: coverage(one), linked_cases: links.length, covering_cases: covering.length,
      result: options.linksOnly ? null : state,
      result_counts: options.linksOnly ? null : { passed: tally('passed'), failed: tally('failed'), blocked: tally('blocked'), not_run: tally(null) },
      cases: links.map((l) => ({
        test_case_id: tmCaseId(l.case), title: l.title, status: l.status, version: l.version, link_type: l.type, result: l.result,
        run: l.result ? {
          id: l.release ? RUN_2 : RUN_1, plan_id: '9f500000-0000-4000-8000-0000000000aa', name: l.run, number: 2, environment: l.release ? 'Staging' : null,
          release_name: l.release ? 'Release 2.4' : null, executed_at: isoAgo(l.days), environments: fixed ? l.environments ?? 1 : 1, // only a release or a baseline looks at each environment
        } : null,
      })),
    }
  }
  const record = (one: Requirement): Row => ({
    id: one.id, project_id: PROJECT_ID, key: one.key, normalized_key: one.key, title: one.title, description: one.description, status: one.retired ? 'retired' : 'active',
    source: one.source, external_url: one.url, tracker: answer(one), created_by_name: OTHER_EDITOR.name, created_at: isoAgo(40), updated_at: isoAgo(5),
  })
  const settings = (): Row => {
    const known = requirements.filter((one) => one.id && !one.retired)
    return {
      project_id: PROJECT_ID, tracker: lookup.tracker, checked_at: lookup.checkedAt, error: null,
      looked_up: lookup.checkedAt ? known.length : 0, not_found: lookup.checkedAt ? known.filter((one) => !one.jira).length : 0,
      trackers: [
        { tracker: 'jira', name: 'Jira', available: true, reason: null },
        { tracker: 'github', name: 'GitHub', available: false, reason: 'This project has no GitHub connection that is switched on.' },
        { tracker: 'gitlab', name: 'GitLab', available: false, reason: 'This project has no GitLab connection that is switched on.' },
      ],
    }
  }
  const byId = (path: string) => requirements.find((one) => one.id === path.split('/')[5]) as Requirement
  const one = new RegExp(`^${REQUIREMENTS_API}/[0-9a-f-]+$`)

  const handlers: ApiHandlers = [
    ['/api/v1/me/permissions', () => ({
      project_id: PROJECT_ID, user_id: String(actor.id), instance_role: actor.role, project_role: actor.role, additional_roles: [], project_additional_roles: [],
      read_permissions: ['project.read', 'requirement.read'], write_permissions: writer ? ['requirement.write'] : [], conditional: {},
    })],
    ['/api/v1/releases', () => ({ items: [{ id: RELEASE_24, name: 'Release 2.4', project_id: PROJECT_ID, status: 'in_progress', created_at: isoAgo(20) }], total: 1 })],
    [MATRIX_API, ({ url }) => {
      const asked = (name: string) => url.searchParams.get(name)
      const release = asked('release_id')
      const baseline = asked('baseline_id')
      const all = requirements.filter((each) => !each.retired).map((each) => matrixItem(each, Boolean(release), Boolean(release || baseline)))
      const tally = (states: string[], field: string) => Object.fromEntries(states.map((state) => [state, all.filter((each) => each[field] === state).length]))
      const needle = (asked('q') ?? '').toLowerCase()
      const shown = all.filter((each) => (!asked('key') || each.normalized_key === asked('key')) && (!asked('coverage') || each.coverage === asked('coverage'))
        && (!asked('result') || each.result === asked('result')) && (!needle || `${each.key} ${each.title ?? ''}`.toLowerCase().includes(needle)))
      return {
        project_id: PROJECT_ID, release: release ? { id: release, name: 'Release 2.4' } : null,
        baseline: baseline ? { id: baseline, name: baseline === BASELINE_24 ? 'Release 2.4' : 'Release 2.3' } : null,
        results: options.linksOnly ? { measured: false, reason: RUNS_ARE_OFF, closed_runs: null } : { measured: true, reason: null, closed_runs: release ? 1 : 3 },
        cases_without_recorded_links: baseline === BASELINE_23 ? 2 : 0,
        summary: { requirements: all.length, coverage: tally(COVERAGES, 'coverage'), result: options.linksOnly ? null : tally(RESULTS, 'result') },
        truncated: false, reason: all.length ? null : 'No requirement keys are known to this project yet: add one to a test case.',
        items: shown, total: shown.length, page: 1, size: Number(asked('size') ?? 25), pages: 1,
      }
    }],
    [LOOKUP_API, () => {
      if (lookup.waiting > 0 && --lookup.waiting === 0) lookup.checkedAt = isoAgo(0)
      return settings()
    }],
    [LOOKUP_API, (request) => {
      Object.assign(lookup, { tracker: recordIn(base.writes, request).tracker, checkedAt: null, waiting: 2 })
      return settings()
    }, 'PUT'],
    [LOOKUP_API, (request) => {
      recordIn(base.writes, request)
      return respond(202, { queued: true, task_id: 't-1' })
    }, 'POST'],
    [REQUIREMENTS_API, (request) => {
      const body = recordIn(base.writes, request)
      const key = String(body.key).toUpperCase()
      const found = requirements.find((each) => each.key === key)
      if (found?.id) return respond(409, { detail: keyTaken(found.key) })
      const made = requirement(20, key, (body.title as string) ?? null, [], { description: (body.description as string) ?? null, url: (body.external_url as string) ?? null })
      requirements = [...requirements.filter((each) => each !== found), made]
      return respond(201, record(made))
    }, 'POST'],
    [REQUIREMENTS_API, () => {
      const items = requirements.filter((each) => each.retired).map((each) => ({
        id: each.id, key: each.key, normalized_key: each.key, title: each.title, status: 'retired', external_url: each.url, linked_cases: each.links.length, updated_at: isoAgo(5),
      }))
      return { items, total: items.length, page: 1, size: 25, pages: 1 }
    }],
    [new RegExp('^/api/v1/test-management/cases/[0-9a-f-]+/requirements$'), () => ({ items: [], total: 0 })],
    [one, (request) => record(byId(request.path))],
    [one, (request) => {
      const body = recordIn(base.writes, request)
      const found = byId(request.path)
      if ('status' in body) found.retired = body.status === 'retired'
      if ('title' in body) Object.assign(found, { title: body.title, description: body.description, url: body.external_url })
      return record(found)
    }, 'PATCH'],
    [one, (request) => {
      recordIn(base.writes, request)
      requirements = requirements.filter((each) => each !== byId(request.path))
      return respond(204)
    }, 'DELETE'],
    ...base.handlers,
  ]
  return { ...base, handlers }
}
