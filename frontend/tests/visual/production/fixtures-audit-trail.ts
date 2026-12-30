/**
 * The records of test management, and a file that updates existing cases: the hermetic answers the specs of both meet
 * (`tests/ci-e2e/test-management-audit.spec.ts`, `test-management-import.spec.ts`, `tests/visual/prod-audit-trail.visual.spec.ts`).
 *
 *  - `auditTrailWorld(options)`: `/test-management?tab=audit`. The entries under the filters the tab sends, a file that
 *    is too large for a direct download, and the background export that writes it instead;
 *  - `importUpdateDryRun()` / `importUpdateApplied()`: a file of five rows, checked with "Update existing cases".
 *
 * Over `importWorld()` of `fixtures-test-library.ts`: every read is recorded in `reads`, every write in `writes`.
 * Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID } from './fixtures'
import {
  EXPORT_JOBS_API, IMPORT_FILE_NAME, importMappingReport, importWorld, tmCaseId, tmCaseTitle, type LibraryRole, type LibraryWrite,
} from './fixtures-test-library'

export const AUDIT_API = '/api/v1/test-management/audit'
export const AUDIT_EXPORT_API = '/api/v1/test-management/audit/export'
export const AUDIT_JOBS_API = '/api/v1/test-management/case-exports/audit'
export const AUDIT_JOB_ID = '0a000000-aaaa-4000-8000-000000000001'
export const AUDIT_JOB_API = `/api/v1/test-management/case-exports/${AUDIT_JOB_ID}`
export const AUDIT_TICKET_API = `${AUDIT_JOB_API}/download-ticket`
export const AUDIT_TICKET_LINK = `/api/v1/test-management-downloads/${AUDIT_JOB_ID}?ticket=one-time`
export const AUDIT_DIGEST = '9f2c4be1d0a7356e8c1b0f64a2d97e35c8b6f10e4d3a29b7c5e8f01a6d4b3c29'
const AUDIT_TOO_LARGE =
  '61,204 audit entries match: a direct export holds at most 50,000. Export them in the background from the Audit tab, or narrow the dates or the filters.'
const PLAN_ID = '9a000000-0000-4000-8000-0000000000b1'
export const entryId = (n: number) => `0b000000-aaaa-4000-8000-0000000000${String(n).padStart(2, '0')}`

const entry = (n: number, fields: Record<string, unknown>) => ({
  id: entryId(n), entity_type: 'test_case', entity_id: tmCaseId(0), project_id: PROJECT_ID, action: 'updated',
  actor_id: '00000000-0000-4000-8000-000000000101', actor_name: 'Priya Shah', old_values: null, new_values: null,
  details: null, reason: null, transition_from: null, transition_to: null, actor_credential_kind: 'session',
  created_at: isoAgo(0, n), subject_name: null, link_kind: null, link_id: null, ...fields,
})

/** Newest first: an edit with both sides of each value, a status from a file, a plan, and a case that is gone. */
export const auditEntries = () => [
  entry(1, {
    subject_name: tmCaseTitle(0), link_kind: 'case', link_id: tmCaseId(0), reason: 'Checkout asks for the code now',
    old_values: { title: 'Pay with a saved card', priority: 'medium', tags: ['checkout'], is_automated: false },
    new_values: {
      title: tmCaseTitle(0), priority: 'high', tags: ['checkout', 'smoke'], is_automated: false,
      preconditions: 'A signed-in shopper with one saved card and an empty basket.\nThe card asks for a security code.',
    },
  }),
  entry(2, {
    entity_id: tmCaseId(1), action: 'status_imported', actor_name: 'Ada Admin', subject_name: tmCaseTitle(1), link_kind: 'case',
    link_id: tmCaseId(1), transition_from: 'draft', transition_to: 'active', reason: `Status set from ${IMPORT_FILE_NAME} (row 3)`,
    old_values: { status: 'draft' }, new_values: { status: 'active' },
  }),
  entry(3, {
    entity_type: 'test_plan', entity_id: PLAN_ID, action: 'cases_added', actor_name: 'Lena Lead', subject_name: 'Sprint 42 regression',
    link_kind: 'plan', link_id: PLAN_ID, details: '12 cases added', actor_credential_kind: 'api_key',
  }),
  entry(4, { entity_id: '0c000000-aaaa-4000-8000-000000000009', action: 'deleted', old_values: { title: 'Pay by cheque' } }),
]

const auditJob = (status: 'queued' | 'succeeded', format: string) => ({
  id: AUDIT_JOB_ID, project_id: PROJECT_ID, kind: 'audit', format, status, error_code: null, error: null, requested_at: isoAgo(0, 0),
  ...(status === 'succeeded'
    ? {
        row_count: 61204, bytes: 48_211_904, file_name: `test-management-audit.${format}`, finished_at: isoAgo(0, 0), expires_at: isoAgo(-1),
        manifest: { row_count: 61204, sha256: AUDIT_DIGEST, seal: { seq: 17, hash: '4be1d0a7356e8c1b' } },
      }
    : { row_count: null, bytes: null, file_name: null, finished_at: null, expires_at: null, manifest: null }),
})

/** The audit trail's world. The export is too large for a direct file; its background job is ready at the second read. */
export function auditTrailWorld(options: { role?: LibraryRole } = {}) {
  const base = importWorld({ role: options.role ?? 'QA_LEAD' })
  const note = (list: LibraryWrite[], method: string, url: URL, body: unknown = null) =>
    list.push({ line: `${method} ${url.pathname}${url.search}`, body })
  let asked = 0
  let format = 'csv'
  const handlers: ApiHandlers = [
    [AUDIT_API, ({ url }) => {
      note(base.reads, 'GET', url)
      const type = url.searchParams.get('entity_type')
      const actions = url.searchParams.getAll('action')
      const items = auditEntries().filter((one) => (!type || one.entity_type === type) && (!actions.length || actions.includes(one.action)))
      return { items, total: items.length, page: 1, pages: 1, size: 25 }
    }],
    [AUDIT_EXPORT_API, ({ url }) => {
      note(base.reads, 'GET', url)
      return respond(422, { detail: { code: 'export_too_large', message: AUDIT_TOO_LARGE } })
    }],
    [AUDIT_JOBS_API, (request) => {
      const body = request.route.request().postDataJSON() as { format: string }
      note(base.writes, 'POST', request.url, body)
      format = body.format
      return respond(202, auditJob('queued', format))
    }, 'POST'],
    [AUDIT_JOB_API, () => auditJob(++asked > 1 ? 'succeeded' : 'queued', format)],
    [AUDIT_TICKET_API, ({ url }) => {
      note(base.writes, 'POST', url)
      return { url: AUDIT_TICKET_LINK, expires_in: 60 }
    }, 'POST'],
    [EXPORT_JOBS_API, () => ({ items: [], total: 0 })],
    ...base.handlers,
  ]
  return { ...base, handlers }
}

// ── A file that updates existing cases ─────────────────────────────────────

export const IMPORT_CONFLICT =
  'Priya Shah changed the case after the export: it is at version 4 and the file has version 3. Export it again and reapply the edit.'
const headers = { recognised: ['ID', 'Version', 'Title', 'Priority', 'Steps', 'Tags', 'Owner', 'Status', 'External Ref'], ignored: [], unknown: [] }
const row = (n: number, fields: Record<string, unknown>) => ({
  row: n, outcome: 'update', title: tmCaseTitle(n - 2), reasons: [], warnings: [], duplicate_of: null, case_id: tmCaseId(n - 2),
  changed_fields: [], changes: null, new_status: null, ...fields,
})

/** Row 2: title, priority and one step. Row 3: a status. Row 4: nothing. Row 5: changed since. Row 6: a new case. */
const updateRows = (applied: boolean) => [
  row(2, {
    outcome: applied ? 'updated' : 'update', title: 'Pay with a saved card and its code', changed_fields: ['priority', 'steps', 'title'],
    changes: [
      { field: 'title', label: 'Title', before: tmCaseTitle(0), after: 'Pay with a saved card and its code' },
      { field: 'priority', label: 'Priority', before: 'medium', after: 'high' },
      {
        field: 'steps', label: 'Steps',
        steps: [
          { position: 2, kind: 'changed', part: 'expected_result', before: 'The payment is taken', after: 'The page asks for the security code' },
          { position: 3, kind: 'added', part: null, before: null, after: 'Enter the code' },
        ],
      },
    ],
  }),
  row(3, {
    outcome: applied ? 'updated' : 'update', changed_fields: ['status'], new_status: 'active',
    changes: [{ field: 'status', label: 'Status', before: 'draft', after: 'active' }],
  }),
  row(4, { outcome: 'unchanged' }),
  row(5, { outcome: 'conflict', reasons: [IMPORT_CONFLICT] }),
  row(6, { outcome: applied ? 'created' : 'create', title: 'Pay with a gift card', case_id: applied ? tmCaseId(4) : null }),
]

const importUpdate = (applied: boolean) => ({
  project_id: PROJECT_ID, dry_run: !applied, mode: 'upsert', apply_status: true, file_name: IMPORT_FILE_NAME, format: 'csv', headers,
  summary: { rows: 5, create: 1, update: 2, unchanged: 1, conflict: 1, duplicate: 0, invalid: 0, created: applied ? 1 : 0, updated: applied ? 2 : 0 },
  rows: updateRows(applied), mapping_report: importMappingReport(headers, [['Priority', 'high', 2, 'high'], ['Priority', 'medium', 3, 'medium']]),
})
export const importUpdateDryRun = () => importUpdate(false)
export const importUpdateApplied = () => importUpdate(true)
