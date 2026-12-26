/**
 * TM-3 V3 "baselines" hermetic answers: the world `tests/ci-e2e/test-baselines.spec.ts` and
 * `prod-baselines.visual.spec.ts` open. It COMPOSES `strategyHistoryWorld()` (never edits it) and lists its own
 * handlers FIRST (first match wins).
 *
 * Two baselines of one project: "Release 2.4" (five test cases, in use) replaced "Release 2.3" (four). Since 2.4 was
 * frozen one case changed, one was deprecated and one left the project. A create checks the name and answers with the
 * new baseline; a delete takes the row away. Every write is recorded (`writes`).
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID, USER } from './fixtures'
import { recordIn, tmCaseId } from './fixtures-in-page-b'
import { OTHER_EDITOR } from './fixtures-test-case-editing'
import { strategyHistoryWorld, type StrategyHistoryOptions } from './fixtures-strategy-history'

type Row = Record<string, unknown>

export const BASELINES_API = '/api/v1/test-management/baselines'
export const BASELINE_24 = '9f000000-0000-4000-8000-000000000024'
export const BASELINE_23 = '9f000000-0000-4000-8000-000000000023'
export const BASELINE_NEW = '9f000000-0000-4000-8000-000000000025'
export const NAME_TAKEN = 'This project already has a baseline named "Release 2.4".'

export interface BaselinesOptions extends StrategyHistoryOptions {
  /** The project has none yet. */
  none?: boolean
  /** The rows of "Release 2.4" were edited in the database. */
  tampered?: boolean
}

const digest = (seed: string): string => seed.repeat(16).slice(0, 64)
const item = (n: number, title: string, suite: string, over: Row = {}): Row => ({
  test_case_id: tmCaseId(n), case_version: 1, case_title: title, case_status: 'approved', suite_name: suite,
  current_version: 1, current_status: 'approved', state: 'unchanged', recorded: true, ...over,
})

export const ITEMS: Row[] = [
  item(1, 'Pay with a saved card', 'Checkout', { case_version: 2, current_version: 4, state: 'changed' }),
  item(2, 'Refund an order in two parts', 'Checkout', { case_version: 3, current_version: 3 }),
  item(3, 'Sign in with a one-time code', 'Accounts', { case_status: 'active', current_version: 2, current_status: 'deprecated', state: 'retired' }),
  item(4, 'Export the monthly statement', 'Accounts'),
  item(5, 'Pay by bank transfer', 'Checkout', { current_version: null, current_status: null, state: 'missing' }),
]
const COMPARED: Row[] = [
  { test_case_id: tmCaseId(5), case_title: 'Pay by bank transfer', suite_name: 'Checkout', from_version: null, to_version: 1, change: 'added' },
  { test_case_id: tmCaseId(4), case_title: 'Export the monthly statement', suite_name: 'Accounts', from_version: null, to_version: 1, change: 'added' },
  { test_case_id: tmCaseId(6), case_title: 'Pay by cheque', suite_name: 'Checkout', from_version: 2, to_version: null, change: 'removed' },
  { test_case_id: tmCaseId(1), case_title: 'Pay with a saved card', suite_name: 'Checkout', from_version: 1, to_version: 2, change: 'changed' },
  { test_case_id: tmCaseId(2), case_title: 'Refund an order in two parts', suite_name: 'Checkout', from_version: 3, to_version: 3, change: 'unchanged' },
  { test_case_id: tmCaseId(3), case_title: 'Sign in with a one-time code', suite_name: 'Accounts', from_version: 1, to_version: 1, change: 'unchanged' },
]
const DIFF: Row[] = [
  { field: 'priority', label: 'Priority', before: 'medium', after: 'high' },
  { field: 'objective', label: 'Objective', before: 'A returning customer can pay.', after: 'A returning customer can pay with a card saved on an earlier order, without typing it again.' },
  { field: 'steps', label: 'Steps', steps: [
    { position: 2, kind: 'changed', part: 'expected_result', before: 'The order is confirmed', after: 'The order is confirmed and charged once' },
    { position: 3, kind: 'added', before: null, after: 'Open the receipt' },
  ] },
  { field: 'requirement_links', label: 'Requirements', requirement_links: [{ requirement_key: 'SHOP-41', kind: 'added', before: null, after: 'verifies' }] },
]
const page = (items: Row[]): Row => ({ items, total: items.length, page: 1, size: 50, pages: 1 })

export function baselinesWorld(options: BaselinesOptions = {}) {
  const base = strategyHistoryWorld(options)
  const row = (over: Row): Row => ({
    project_id: PROJECT_ID, description: null, release_id: null, release_name: null, source_kind: 'filter',
    source_label: 'Status: approved or active', source_plan_id: null, source_plan_version: null, supersedes_id: null, supersedes_name: null,
    superseded_by_id: null, superseded_by_name: null, created_by_name: OTHER_EDITOR.name, ...over,
  })
  const baselines: Row[] = options.none ? [] : [
    row({
      id: BASELINE_24, name: 'Release 2.4', description: 'The test cases the 2.4 sign-off was given on.', release_name: 'Release 2.4',
      item_count: 5, content_digest: digest('4f1c'), supersedes_id: BASELINE_23, supersedes_name: 'Release 2.3', created_at: isoAgo(2),
    }),
    row({
      id: BASELINE_23, name: 'Release 2.3', source_kind: 'plan', source_label: 'Release 2.3 regression', source_plan_version: 3,
      item_count: 4, content_digest: digest('a07e'), superseded_by_id: BASELINE_24, superseded_by_name: 'Release 2.4', created_at: isoAgo(30),
    }),
  ]
  const detail = (found: Row): Row => ({
    ...found,
    states: found.id === BASELINE_24 ? { unchanged: 2, changed: 1, retired: 1, missing: 1 } : { unchanged: found.item_count, changed: 0, retired: 0, missing: 0 },
    digest_matches: !(options.tampered && found.id === BASELINE_24),
  })
  const byId = (path: string) => baselines.find((b) => b.id === path.split('/')[5]) as Row

  const handlers: ApiHandlers = [
    [`${BASELINES_API}/preview`, () => ({ count: 5, by_status: { approved: 4, active: 1 }, source_label: 'Status: approved or active' }), 'POST'],
    [`${BASELINES_API}/compare`, (request) => {
      const change = request.url.searchParams.get('change')
      const rows = COMPARED.filter((r) => (change ? r.change === change : r.change !== 'unchanged'))
      return {
        ...page(rows), from_id: request.url.searchParams.get('from'), from_name: 'Release 2.3', to_id: request.url.searchParams.get('to'), to_name: 'Release 2.4',
        counts: { added: 2, removed: 1, changed: 1, unchanged: 2 },
      }
    }],
    [new RegExp(`^${BASELINES_API}/[0-9a-f-]+/items$`), (request) => {
      const state = request.url.searchParams.get('state')
      const search = (request.url.searchParams.get('search') ?? '').toLowerCase()
      return page(ITEMS.filter((i) => (!state || i.state === state) && String(i.case_title).toLowerCase().includes(search)))
    }],
    [new RegExp(`^${BASELINES_API}/[0-9a-f-]+$`), (request) => {
      recordIn(base.writes, request)
      baselines.splice(baselines.indexOf(byId(request.path)), 1)
      return respond(204)
    }, 'DELETE'],
    [new RegExp(`^${BASELINES_API}/[0-9a-f-]+$`), (request) => detail(byId(request.path))],
    [BASELINES_API, (request) => {
      const body = recordIn(base.writes, request)
      if (baselines.some((b) => b.name === body.name)) return respond(409, { detail: NAME_TAKEN })
      const old = baselines.find((b) => b.id === body.supersedes_id)
      const made = row({
        id: BASELINE_NEW, name: body.name, description: body.description ?? null, item_count: 5, content_digest: digest('c3d2'),
        supersedes_id: old?.id ?? null, supersedes_name: old?.name ?? null, created_by_name: USER.full_name, created_at: isoAgo(0),
      })
      if (old) Object.assign(old, { superseded_by_id: BASELINE_NEW, superseded_by_name: body.name })
      baselines.unshift(made)
      return respond(201, detail(made))
    }, 'POST'],
    [BASELINES_API, () => page(baselines)],
    [new RegExp('^/api/v1/test-management/cases/[0-9a-f-]+/diff$'), (request) => ({
      test_case_id: request.path.split('/')[5], from_version: Number(request.url.searchParams.get('from')),
      to_version: Number(request.url.searchParams.get('to')), changes: DIFF,
    })],
    ...base.handlers,
  ]
  return { ...base, handlers, baselines }
}
