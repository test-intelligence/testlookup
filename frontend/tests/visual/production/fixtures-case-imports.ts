/**
 * TM-1 I3, I7: large imports, the list of imports and undo, over `importWorld()`
 * of `fixtures-test-library.ts`. A small server: a file the direct import finds
 * too large is checked, imported and undone in steps, one step for each read of
 * the job. Every write is recorded in `writes`. Not a spec file.
 */
import { respond, respondRaw, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID } from './fixtures'
import {
  CASE_IMPORTS_API, IMPORT_FILE_NAME, LIBRARY_USERS, importMappingReport, importedCaseId, importTitle, importWorld, type LibraryRole,
} from './fixtures-test-library'

export const BIG_FILE = 'regression-library.csv'
export const importId = (n: number) => `1a000000-0000-4000-8000-00000000000${n}`
export const IMPORT_RUNNING = 'An import of this project is in progress. Wait for it to finish, or cancel it.'
const TOO_LARGE = 'The file has more than 2,000 rows: import it in the background, or split it.'

type Job = Record<string, unknown> & { id: string; status: string; summary: Record<string, number>; undo: Record<string, unknown> | null }

const ZERO = { rows: 0, create: 0, duplicate: 0, invalid: 0, created: 0, update: 0, unchanged: 0, conflict: 0, updated: 0, skipped: 0 }

const HEADERS = { recognised: ['Title', 'Type', 'Priority'], ignored: [], unknown: ['Reviewer'] }

export function caseImport(n: number, over: Record<string, unknown> = {}, summary: Partial<typeof ZERO> = {}): Job {
  return {
    id: importId(n), project_id: PROJECT_ID, kind: 'import', background: true, status: 'succeeded', file_name: BIG_FILE, format: 'csv',
    mode: 'create', apply_status: false, requested_by_id: LIBRARY_USERS.TESTER.id, requested_by: 'Tess Oduya',
    requested_at: isoAgo(n, 2), finished_at: isoAgo(n, 1), total_rows: summary.rows ?? 0, done_rows: summary.rows ?? 0, cancelling: false,
    headers: HEADERS, new_folders: [], new_folders_count: 0,
    mapping_report: importMappingReport(HEADERS, [['Priority', 'high', summary.rows ?? 0, 'high'], ['Type', 'functional', summary.rows ?? 0, 'functional']]),
    error_code: null, error: null, summary: { ...ZERO, ...summary }, undo: null, can_undo: true, ...over,
  }
}

const undoOf = (n: number, over: Record<string, unknown>) => ({
  id: importId(9), status: 'succeeded', requested_by: 'Lena Lead', requested_at: isoAgo(n, 1), finished_at: isoAgo(n, 0), total_rows: 0,
  done_rows: 0, cancelling: false, deprecated: 0, restored: 0, skipped: 0, error: null, ...over,
})

/** One of each: with updates, undone, being undone, cancelled half way, and one that set statuses. */
export function earlierImports(): Job[] {
  return [
    caseImport(1, { file_name: IMPORT_FILE_NAME, mode: 'upsert', background: false }, { rows: 30, created: 17, updated: 2, unchanged: 1, invalid: 3, conflict: 7 }),
    caseImport(2, { can_undo: false, undo: undoOf(2, { status: 'running', finished_at: null, total_rows: 11990, done_rows: 4800 }) }, { rows: 12000, created: 11990, invalid: 10 }),
    caseImport(3, { file_name: 'payments.xlsx', format: 'xlsx', can_undo: false, undo: undoOf(3, { deprecated: 38, restored: 3, skipped: 1 }) }, { rows: 42, created: 39, updated: 3 }),
    caseImport(4, {
      file_name: 'legacy-suite.csv', status: 'cancelled', error: 'The 4,000 test cases already imported stay as they are.',
    }, { rows: 12000, created: 4000, skipped: 8000 }),
    caseImport(5, { file_name: 'from-testrail.csv', apply_status: true, requested_by: 'Ada Admin' }, { rows: 250, created: 250 }),
  ]
}

export interface CaseImportsWorldOptions {
  role?: LibraryRole
  items?: Job[]
  check?: Job | null
  /** Refuse an undo with this sentence (409 `import_running`). */
  refuseUndo?: string
}

const ROWS = 12000
const INVALID = 10
const JOB = importId(1)
const STEP = /^\/api\/v1\/test-management\/case-imports\/([^/]+)\/(apply|cancel|undo)$/
const ONE = /^\/api\/v1\/test-management\/case-imports\/[^/]+$/
const ROWS_PATH = /^\/api\/v1\/test-management\/case-imports\/[^/]+\/rows$/
const REPORT_PATH = /^\/api\/v1\/test-management\/case-imports\/[^/]+\/report$/

export const bigCheck = () =>
  caseImport(1, { kind: 'check', status: 'checked', requested_at: isoAgo(0, 1), finished_at: null, can_undo: false }, { rows: ROWS, create: ROWS - INVALID, invalid: INVALID })

export function caseImportsWorld(options: CaseImportsWorldOptions = {}) {
  const base = importWorld({
    role: options.role ?? 'TESTER',
    refuse: { status: 422, detail: { code: 'import_too_large', message: TOO_LARGE } },
  })
  const jobs = new Map((options.items ?? []).map((one) => [one.id, one]))
  let check = options.check ?? null
  const steps = new Map<string, Job[]>()
  const note = (request: ApiRequest, body: unknown = null) => base.writes.push({ line: `${request.method} ${request.path}${request.url.search}`, body })
  const held = (id: string) => (check?.id === id ? check : jobs.get(id))
  const put = (one: Job) => {
    if (one.kind === 'check') check = one
    else {
      if (check?.id === one.id) check = null
      jobs.set(one.id, one)
    }
    return one
  }
  const rowsOf = (one: Job, outcome: string | null) => {
    const done = one.kind === 'check' ? 'create' : 'created'
    return Array.from({ length: 101 }, (_, i) => i + 2).map((row) => (row % 25 === 0
      ? { row, outcome: 'invalid', title: importTitle(row), reasons: ['Automated must be Yes or No.'], warnings: [] }
      : { row, outcome: done, title: importTitle(row), reasons: [], warnings: [], ...(done === 'created' ? { case_id: importedCaseId(4) } : {}) }
    )).filter((row) => !outcome || row.outcome === outcome)
  }

  const handlers: ApiHandlers = [
    [CASE_IMPORTS_API, (request) => {
      const req = request.route.request()
      note(request, { fileName: /filename="([^"]*)"/.exec(req.postData() ?? '')?.[1] ?? null })
      const running = { kind: 'check', finished_at: null, can_undo: false, total_rows: null, requested_at: isoAgo(0, 0) }
      steps.set(JOB, [caseImport(1, { ...running, status: 'running', done_rows: 6000 }), bigCheck()])
      return respond(202, put(caseImport(1, { ...running, status: 'queued', done_rows: 0 })))
    }, 'POST'],
    [CASE_IMPORTS_API, () => ({ items: [...jobs.values()], total: jobs.size, check })],
    [ROWS_PATH, (request) => {
      const one = held(request.path.split('/').slice(-2)[0])
      return one ? { rows: rowsOf(one, request.url.searchParams.get('outcome')).slice(0, 100), next_after: null } : respond(404, { detail: 'Import not found.' })
    }],
    [REPORT_PATH, () => respondRaw('Row,Outcome\r\n2,created\r\n', 'text/csv; charset=utf-8')],
    [ONE, (request) => {
      const id = request.path.split('/').pop() as string
      const next = steps.get(id)?.shift()
      return (next ? put(next) : held(id)) ?? respond(404, { detail: { code: 'import_not_found', message: 'Import not found.' } })
    }],
    [STEP, (request) => {
      const [, id, step] = STEP.exec(request.path) as RegExpExecArray
      const one = held(id)
      note(request)
      if (!one) return respond(404, { detail: { code: 'import_not_found', message: 'Import not found.' } })
      if (step === 'apply') {
        const running = { ...one, kind: 'import', finished_at: null, can_undo: false, total_rows: ROWS }
        steps.set(id, [
          { ...running, status: 'running', done_rows: 6000 },
          caseImport(1, { requested_at: isoAgo(0, 1), finished_at: isoAgo(0, 0) }, { rows: ROWS, created: ROWS - INVALID, invalid: INVALID }),
        ])
        return respond(202, put({ ...running, status: 'queued', done_rows: 0 }))
      }
      if (step === 'undo') {
        if (options.refuseUndo) return respond(409, { detail: { code: 'import_running', message: options.refuseUndo } })
        const { created, updated } = one.summary
        const undo = (over: Record<string, unknown>) => ({ ...one, can_undo: false, undo: undoOf(0, { total_rows: created + updated, ...over }) })
        steps.set(id, [
          undo({ status: 'running', finished_at: null, done_rows: 10 }),
          undo({ done_rows: created + updated, deprecated: created, restored: updated - 1, skipped: 1 }),
        ])
        return respond(202, put(undo({ status: 'queued', finished_at: null })))
      }
      steps.delete(id)
      if (one.kind === 'check') {
        check = null
        return { ...one, status: 'cancelled' }
      }
      return put({ ...one, status: 'cancelled' })
    }, 'POST'],
    ...base.handlers,
  ]
  return { ...base, handlers }
}
