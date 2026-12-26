/**
 * TM-3 V1 / V4 "plan history and version pinning" hermetic answers: the world
 * `tests/ci-e2e/test-plan-history.spec.ts` opens. It COMPOSES
 * `testCaseEditingWorld({ planItems: true })` (never edits it) and lists its own handlers FIRST (first match wins,
 * `production-pages.ts`).
 *
 * The plan is a small server. It holds three items (pinned and behind, pinned and current, from before pinning) and
 * four versions; `POST …/items/pin-latest` moves the named items to their case's version and writes a `repinned`
 * version; `POST …/restore` checks `expected_version` (409 with the server's detail when stale), puts the old
 * version's items back and writes a `restored` version. Every write is recorded (`writes`: `METHOD path` and the
 * parsed JSON body), so the spec pins the whole body with `toEqual`.
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { isoAgo } from './fixtures'
import { recordIn, TM_PLAN_ID, tmCaseId, tmCaseTitle } from './fixtures-in-page-b'
import {
  ACTIVE_CASE,
  OTHER_EDITOR,
  PLAN_ITEM_IDS,
  testCaseEditingWorld,
  type TestCaseEditingOptions,
} from './fixtures-test-case-editing'

type Row = Record<string, unknown>

export const PLAN_HISTORY_API = `/api/v1/test-management/plans/${TM_PLAN_ID}/history`
export const PLAN_PIN_API = `/api/v1/test-management/plans/${TM_PLAN_ID}/items/pin-latest`
export const PLAN_RESTORE_API = `/api/v1/test-management/plans/${TM_PLAN_ID}/restore`
export const PLAN_ITEMS_API = `/api/v1/test-management/plans/${TM_PLAN_ID}/items`

/** The plan's name before v3 renamed it. */
export const PLAN_NAME_V1 = 'Release 2.4 smoke'
/** The case v2 held and v4 removed: a restore of v2 brings it back. */
export const REMOVED_CASE = 3
export const STALE_PLAN_DETAIL = { current_version: 6, expected_version: 4, message: 'Test plan changed; refresh before saving edits' }

export interface TestPlanHistoryOptions extends TestCaseEditingOptions {
  /** `POST …/restore` answers 409: another person changed the plan first. */
  staleRestore?: boolean
  /** `POST …/restore` answers 403 with this sentence. */
  restoreRefused?: string
}

export function testPlanHistoryWorld(options: TestPlanHistoryOptions = {}) {
  const base = testCaseEditingWorld({ lifecycleV2: true, ...options, planItems: true })
  const plan = base.plans[0] as Row
  const itemsNow = () => (base.items[TM_PLAN_ID] ?? []) as Row[]

  const fields = (over: Row = {}): Row => ({
    plan_id: TM_PLAN_ID, name: String(plan.name), description: plan.description ?? null, objective: null,
    status: 'active', planned_start_date: null, planned_end_date: null, actual_start_date: null, actual_end_date: null,
    assigned_to_id: null, assigned_to_name: null, tags: [], change_summary: null, changed_fields: [], item_changes: null,
    changed_by_id: OTHER_EDITOR.id, changed_by_name: OTHER_EDITOR.name, source: 'person', ...over,
  })
  const named = (caseIndex: number, over: Row = {}): Row => ({
    test_case_id: tmCaseId(caseIndex), test_case_title: tmCaseTitle(caseIndex), ...over,
  })
  const versions: Row[] = [
    fields({
      id: '9c000000-0000-4000-8000-000000000004', version: 4, item_count: 3, change_type: 'items_removed', created_at: isoAgo(1),
      item_changes: { removed: { count: 1, items: [named(REMOVED_CASE, { pinned_case_version: 1 })] } },
    }),
    fields({
      id: '9c000000-0000-4000-8000-000000000003', version: 3, item_count: 4, change_type: 'updated', created_at: isoAgo(2),
      changed_fields: ['name', 'status'], change_summary: 'Scope widened after the audit',
    }),
    fields({
      id: '9c000000-0000-4000-8000-000000000002', version: 2, item_count: 4, change_type: 'items_added', created_at: isoAgo(4),
      name: PLAN_NAME_V1, status: 'draft', source: 'ai', changed_by_id: null, changed_by_name: null,
      item_changes: { added: { count: 4, items: [
        named(ACTIVE_CASE, { pinned_case_version: 1 }), named(2, { pinned_case_version: 1 }),
        named(6, { pinned_case_version: null }), named(REMOVED_CASE, { pinned_case_version: 1 }),
      ] } },
    }),
    fields({
      id: '9c000000-0000-4000-8000-000000000001', version: 1, item_count: 0, change_type: 'created', created_at: isoAgo(5),
      name: PLAN_NAME_V1, status: 'draft',
    }),
  ]
  /** The items v2 held (what a restore of v2 puts back). */
  const V2_ITEMS: Row[] = [
    named(ACTIVE_CASE, { pinned_case_version: 1, case_version: 2, order_index: 0, priority_override: null }),
    named(2, { pinned_case_version: 1, case_version: 1, order_index: 1, priority_override: null }),
    named(6, { pinned_case_version: null, case_version: 1, order_index: 2, priority_override: null }),
    named(REMOVED_CASE, { pinned_case_version: 1, case_version: 1, order_index: 3, priority_override: null }),
  ]
  const pushVersion = (over: Row): number => {
    const next = Number(plan.version ?? 1) + 1
    plan.version = next
    versions.unshift(fields({
      id: `9c000000-0000-4000-8000-0000000000${String(next).padStart(2, '0')}`, version: next, item_count: itemsNow().length,
      created_at: isoAgo(0), ...over,
    }))
    return next
  }

  const handlers: ApiHandlers = [
    [PLAN_PIN_API, (request) => {
      const body = recordIn(base.writes, request) as { item_ids?: string[] }
      const wanted = new Set(body.item_ids ?? itemsNow().map((item) => String(item.id)))
      const moved: Row[] = []
      let current = 0
      for (const item of itemsNow()) {
        if (!wanted.has(String(item.id))) continue
        if (item.pinned_case_version === item.case_version) {
          current += 1
          continue
        }
        moved.push({
          test_case_id: item.test_case_id, test_case_title: item.test_case_title,
          from_version: item.pinned_case_version ?? null, to_version: item.case_version,
        })
        item.pinned_case_version = item.case_version
      }
      const version = moved.length > 0
        ? pushVersion({ change_type: 'repinned', item_changes: { repinned: { count: moved.length, items: moved } } })
        : Number(plan.version)
      return { updated: moved.length, already_current: current, plan_version: version }
    }, 'POST'],
    [PLAN_RESTORE_API, (request) => {
      const body = recordIn(base.writes, request) as { version: number; expected_version: number }
      if (options.restoreRefused) return respond(403, { detail: options.restoreRefused })
      if (options.staleRestore || body.expected_version !== Number(plan.version)) {
        return respond(409, { detail: { ...STALE_PLAN_DETAIL, expected_version: body.expected_version } })
      }
      const before = itemsNow()
      const kept = new Map(before.map((item) => [String(item.test_case_id), item]))
      base.items[TM_PLAN_ID] = V2_ITEMS.map((entry, index) => ({
        ...(kept.get(String(entry.test_case_id)) ?? {
          id: `9b000000-0000-4000-8000-0000000000b${index}`, plan_id: TM_PLAN_ID, execution_status: 'not_run',
          executed_by_id: null, executed_at: null, execution_notes: null, actual_duration_minutes: null,
          executed_case_version: null, created_at: isoAgo(0),
        }),
        ...entry,
      }))
      const added = V2_ITEMS.filter((entry) => !kept.has(String(entry.test_case_id))).length
      plan.name = PLAN_NAME_V1
      plan.total_cases = V2_ITEMS.length
      pushVersion({
        change_type: 'restored', change_summary: `Restored from v${body.version}`, changed_fields: ['name'], name: PLAN_NAME_V1,
        item_changes: { added: { count: added, items: [named(REMOVED_CASE, { pinned_case_version: 1 })] } },
      })
      return { plan, from_version: body.version, restored: true, items_added: added, items_removed: 0, items_skipped: 0 }
    }, 'POST'],
    [PLAN_HISTORY_API, () => versions],
    [/^\/api\/v1\/test-management\/plans\/[^/]+\/history\/\d+$/, (request) => {
      const number = Number(request.path.split('/').pop())
      const found = versions.find((v) => v.version === number)
      if (!found) return respond(404, { detail: 'Version not found' })
      return { ...found, items: number === 2 ? V2_ITEMS : [] }
    }],
    ...base.handlers,
  ]
  return { ...base, handlers, versions, pinnedItemId: PLAN_ITEM_IDS.ran, unpinnedItemId: PLAN_ITEM_IDS.unrecorded }
}
