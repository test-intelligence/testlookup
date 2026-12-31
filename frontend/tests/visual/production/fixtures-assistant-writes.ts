/**
 * TM-8 hermetic answers: deleting a test plan, and the page where a person approves what an assistant proposes. The
 * world `tests/ci-e2e/test-plan-delete.spec.ts`, `tests/ci-e2e/mcp-write-approval.spec.ts` and
 * `prod-assistant-writes.visual.spec.ts` open. It COMPOSES `testLibraryWorld()` and lists its own handlers FIRST.
 *
 *  - "Sprint 42 regression" shows no result, but an earlier run of it holds one: the server refuses to delete it (409,
 *    in its own sentence) and takes the archive. "Smoke test, never run" is deleted and leaves the list.
 *  - A proposal waits for a decision: an edit of a test case, as one sentence with its name, who asked, the time left
 *    and a before and after table. A wrong code is refused in the server's sentence; the right one approves it.
 *
 * Every write is recorded (`writes`). Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { isoAgo, LAYOUT, PROJECT_ID } from './fixtures'
import { recordIn, testLibraryWorld, TM_PLAN_ID, TM_PLAN_NAME } from './fixtures-in-page-b'

type Row = Record<string, unknown>

export const PLAN_API = '/api/v1/test-management/plans'
export const EMPTY_PLAN = { id: '9f800000-0000-4000-8000-000000000001', name: 'Smoke test, never run' }
export const HAS_RESULTS = `"${TM_PLAN_NAME}" has recorded results, so it cannot be deleted. Archive it instead.`

export function planDeleteWorld() {
  const base = testLibraryWorld({ lifecycleV2: true })
  const plan = (id: string, name: string, description: string): Row => ({
    id, project_id: PROJECT_ID, name, description, status: 'active', ai_generated: false, total_cases: 4, executed_cases: 0,
    passed_cases: 0, failed_cases: 0, blocked_cases: 0, created_at: isoAgo(5), updated_at: isoAgo(1), version: 1,
  })
  const plans = [
    plan(TM_PLAN_ID, TM_PLAN_NAME, 'Checkout before the cut'),
    plan(EMPTY_PLAN.id, EMPTY_PLAN.name, 'Made by mistake'),
  ]
  const onePlan = /^\/api\/v1\/test-management\/plans\/[^/]+$/
  const own: ApiHandlers = [
    [PLAN_API, () => ({ items: plans, total: plans.length, page: 1, size: 10, pages: 1 }), 'GET'],
    [onePlan, (request) => {
      recordIn(base.writes, request)
      if (request.path.endsWith(TM_PLAN_ID)) return respond(409, { detail: HAS_RESULTS })
      plans.splice(plans.findIndex((p) => request.path.endsWith(String(p.id))), 1)
      return respond(204)
    }, 'DELETE'],
    [onePlan, (request) => {
      const body = recordIn(base.writes, request) as Row
      const found = plans.find((p) => request.path.endsWith(String(p.id))) as Row
      return Object.assign(found, body, { version: Number(found.version) + 1 })
    }, 'PATCH'],
  ]
  return { ...base, plans, handlers: [...own, ...base.handlers] }
}

export const APPROVAL_ID = '9f810000-0000-4000-8000-000000000001'
export const APPROVAL_API = `/api/v1/mcp/write-approvals/${APPROVAL_ID}`
export const APPROVAL_TARGET = 'TC-1A2B3C Refund a card payment (version 3, active)'
/** The request as the server words it (issue 984): the page's heading. */
export const APPROVAL_SENTENCE = 'Edit test case TC-1A2B3C “Refund a card payment” in project Checkout'
export const APPROVAL_ASKER = 'QA Lead (qa_lead), through the API key “Claude Desktop”'
export const RIGHT_CODE = '492039'
export const WRONG_CODE_REFUSAL = 'The authenticator or recovery code is invalid or was already used.'

export function approvalWorld() {
  const writes: { line: string; body: unknown }[] = []
  const review: Row = {
    approval_id: APPROVAL_ID,
    project_id: PROJECT_ID,
    action: 'case.update',
    action_title: 'Edit a test case',
    argument_digest: '2f11ecef4fae961ab183cd2b5a9169ed5ae46cbc8f3f70185d4df26b9034c284',
    status: 'pending',
    expires_at: isoAgo(0, -1),
    target: APPROVAL_TARGET,
    target_kind: 'Test case',
    summary: APPROVAL_SENTENCE,
    project_name: 'Checkout',
    changes: [
      { field: 'Expected result', before: null, after: 'The whole amount is back on the card' },
      { field: 'Title', before: 'Refund a card payment', after: 'Refund a card payment in full' },
      { field: 'Note for the history', before: null, after: 'Say what to check' },
    ],
    requested_by: {
      name: 'QA Lead', username: 'qa_lead', credential_kind: 'api_key', client_name: 'Claude Desktop',
      via: 'the API key “Claude Desktop”',
    },
    requested_at: isoAgo(0, 0),
    // The page counts down from the server's seconds; the pinned clock keeps it at 4:32.
    seconds_left: 272,
    approve_window_seconds: 300,
    carry_out_window_seconds: 600,
    current: { expected_result: null, title: 'Refund a card payment' },
    arguments: {
      case_id: '1a2b3c00-0000-4000-8000-000000000001',
      change_summary: 'Say what to check',
      expected_result: 'The whole amount is back on the card',
      expected_version: 3,
      title: 'Refund a card payment in full',
    },
  }
  const handlers: ApiHandlers = [
    [`${APPROVAL_API}/review`, () => review],
    [`${APPROVAL_API}/decision`, (request) => {
      const body = recordIn(writes, request) as { decision: string; code?: string }
      if (body.decision === 'approved' && body.code !== RIGHT_CODE) {
        return respond(422, { detail: { code: 'approval_factor_invalid', message: WRONG_CODE_REFUSAL } })
      }
      review.status = body.decision
      // An approval starts the assistant's own ten minutes.
      if (body.decision === 'approved') Object.assign(review, { seconds_left: 600, expires_at: isoAgo(0, -1 / 6) })
      return review
    }, 'POST'],
  ]
  return { handlers: [...handlers, ['/api/v1/releases', () => ({ items: [], total: 0, page: 1, size: 100, pages: 0 })], ...LAYOUT], writes, review }
}
