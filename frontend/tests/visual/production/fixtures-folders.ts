/**
 * TM-6 L1 "folders" and L5 "clone" hermetic answers: the world `tests/ci-e2e/test-case-folders.spec.ts` and
 * `prod-test-folders.visual.spec.ts` open. It COMPOSES `caseFiltersWorld()` (never edits it) and lists its own handlers
 * FIRST (first match wins).
 *
 * The eight cases of the list, in the folders of a shop: Checkout holds Payments (which holds Refunds) and Basket,
 * Accounts holds Sign in; two cases are in no folder. The tree is kept as the server keeps it (a parent before what is
 * in it, by name, with the counts of each folder and of what is below), so a move, a new folder or a deletion shows in
 * the tree and in the list that is read next. `none` starts without a folder. Every write is recorded (`writes`).
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID } from './fixtures'
import { bodyOf } from './fixtures-in-page'
import { TM_PLAN_ID, TM_PLAN_NAME, tmCaseId } from './fixtures-in-page-b'
import { caseFiltersWorld, caseListAnswer, CASES_API, type LibraryRole } from './fixtures-test-library'

type Row = Record<string, unknown>

export const FOLDERS_API = '/api/v1/test-management/folders'
export const BULK_API = `${CASES_API}/bulk`
export const PLANS_API = '/api/v1/test-management/plans'
const id = (n: number) => `9f600000-0000-4000-8000-00000000000${n}`
export const FOLDER = { accounts: id(1), signIn: id(2), checkout: id(3), basket: id(4), payments: id(5), refunds: id(6), made: id(7) }
export const CLONED_CASE = '9f610000-0000-4000-8000-000000000001'
export const CLONED_PLAN = '9f620000-0000-4000-8000-000000000001'
const nameTaken = (name: string) => `There is already a folder named "${name}" here.`
export const NAME_TAKEN = nameTaken('Payments')

interface Folder { id: string; name: string; parent: string | null }

const TREE: Folder[] = [
  { id: FOLDER.accounts, name: 'Accounts', parent: null },
  { id: FOLDER.signIn, name: 'Sign in', parent: FOLDER.accounts },
  { id: FOLDER.checkout, name: 'Checkout', parent: null },
  { id: FOLDER.basket, name: 'Basket', parent: FOLDER.checkout },
  { id: FOLDER.payments, name: 'Payments', parent: FOLDER.checkout },
  { id: FOLDER.refunds, name: 'Refunds', parent: FOLDER.payments },
]
/** Where the eight cases are; cases 7 and 8 are in no folder. */
const PLACES = [FOLDER.payments, FOLDER.signIn, FOLDER.payments, FOLDER.basket, FOLDER.refunds, FOLDER.signIn, null, null]

export interface FoldersOptions {
  role?: LibraryRole
  /** The project has no folder yet. */
  none?: boolean
}

export function foldersWorld(options: FoldersOptions = {}) {
  const base = caseFiltersWorld({ role: options.role ?? 'QA_ENGINEER', views: () => [] })
  const { cases } = base
  const writes: { path: string; body: unknown }[] = []
  let tree: Folder[] = options.none ? [] : TREE.map((folder) => ({ ...folder }))

  const pathOf = (folderId: string | null): string | null => {
    const folder = tree.find((one) => one.id === folderId)
    if (!folder) return null
    const above = pathOf(folder.parent)
    return above ? `${above}/${folder.name}` : folder.name
  }
  const below = (folderId: string): string[] => {
    const children = tree.filter((one) => one.parent === folderId).map((one) => one.id)
    return children.flatMap((child) => [child, ...below(child)])
  }
  const put = (row: Row, folderId: string | null) => Object.assign(row, { folder_id: folderId, folder_path: pathOf(folderId) })
  const replace = () => cases.forEach((row) => put(row, (row.folder_id as string | null) ?? null))
  cases.forEach((row, i) => put(row, options.none ? null : PLACES[i]))

  const inside = (ids: (string | null)[]) => cases.filter((row) => ids.includes((row.folder_id as string | null) ?? null)).length
  const answer = (folder: Folder): Row => {
    const path = pathOf(folder.id) as string
    return {
      id: folder.id, project_id: PROJECT_ID, parent_id: folder.parent, name: folder.name, path, depth: path.split('/').length,
      cases: inside([folder.id]), cases_below: inside(below(folder.id)),
    }
  }
  const list = (parent: string | null = null): Row[] =>
    tree.filter((one) => one.parent === parent).sort((a, b) => a.name.localeCompare(b.name)).flatMap((one) => [answer(one), ...list(one.id)])
  const taken = (name: string, parent: string | null, but?: string) =>
    tree.some((one) => one.id !== but && one.parent === parent && one.name.toLowerCase() === name.toLowerCase())
  const refuse = (name: string) => respond(409, { detail: nameTaken(name) })
  const record = (request: ApiRequest): Row => {
    const body = (bodyOf(request) ?? {}) as Row
    writes.push({ path: `${request.method} ${request.path}`, body })
    return body
  }
  const byId = (request: ApiRequest) => tree.find((one) => one.id === request.path.split('/')[5]) as Folder

  // The suites of the eight cases as folders: what "Create from suites" reports, and makes.
  const setUp = (source: string, dry: boolean): Row => {
    const values = source === 'suite' ? ['Auth', 'Checkout'] : []
    const report = values.map((path) => ({ path, cases: cases.filter((row) => row.suite_name === path && !row.folder_id).length, new: !tree.some((one) => one.name === path) }))
    if (!dry) {
      values.forEach((name, i) => {
        const folder = tree.find((one) => one.name === name) ?? { id: id(8 + i), name, parent: null }
        if (!tree.includes(folder)) tree.push(folder)
        cases.filter((row) => row.suite_name === name && !row.folder_id).forEach((row) => put(row, folder.id))
      })
    }
    return {
      project_id: PROJECT_ID, source, dry_run: dry, folders: report, folders_new: report.filter((one) => one.new).length,
      cases: report.reduce((sum, one) => sum + one.cases, 0), without_value: source === 'suite' ? 0 : cases.length, left_out: [],
    }
  }

  const plan: Row = {
    id: CLONED_PLAN, project_id: PROJECT_ID, name: `Copy of ${TM_PLAN_NAME}`, description: 'Checkout before the cut', status: 'draft', ai_generated: false,
    total_cases: 0, executed_cases: 0, passed_cases: 0, failed_cases: 0, blocked_cases: 0, created_at: isoAgo(0), updated_at: isoAgo(0), version: 1,
    cloned_from_id: TM_PLAN_ID,
  }
  const plans: Row[] = [{ ...plan, id: TM_PLAN_ID, name: TM_PLAN_NAME, status: 'active', cloned_from_id: null, created_at: isoAgo(5), updated_at: isoAgo(1) }]

  const one = new RegExp(`^${FOLDERS_API}/[0-9a-f-]+$`)
  const handlers: ApiHandlers = [
    [`${FOLDERS_API}/set-up`, (request) => {
      const body = record(request)
      return setUp(String(body.source), body.dry_run !== false)
    }, 'POST'],
    [FOLDERS_API, () => ({ project_id: PROJECT_ID, items: list(), without_folder: inside([null]), max_depth: 6 })],
    [FOLDERS_API, (request) => {
      const body = record(request)
      const parent = (body.parent_id as string | null) ?? null
      if (taken(String(body.name), parent)) return refuse(String(body.name))
      const folder = { id: FOLDER.made, name: String(body.name), parent }
      tree.push(folder)
      return respond(201, answer(folder))
    }, 'POST'],
    [one, (request) => {
      const body = record(request)
      const folder = byId(request)
      const name = (body.name as string | undefined) ?? folder.name
      const parent = 'parent_id' in body ? body.parent_id as string | null : folder.parent
      if (taken(name, parent, folder.id)) return refuse(name)
      Object.assign(folder, { name, parent })
      replace()
      return answer(folder)
    }, 'PATCH'],
    [one, (request) => {
      record(request)
      const folder = byId(request)
      const gone = [folder.id, ...below(folder.id)]
      const moved = cases.filter((row) => gone.includes(String(row.folder_id)))
      tree = tree.filter((other) => !gone.includes(other.id))
      moved.forEach((row) => put(row, folder.parent))
      return { deleted: gone.length, cases_moved: moved.length, moved_to: folder.parent }
    }, 'DELETE'],
    [BULK_API, (request) => {
      const body = record(request)
      const ids = body.case_ids as string[]
      const results = ids.map((caseId) => {
        const row = cases.find((other) => other.id === caseId) as Row
        const same = (row.folder_id ?? null) === (body.folder_id ?? null)
        if (!same) put(row, (body.folder_id as string | null) ?? null)
        return { id: caseId, title: row.title, outcome: same ? 'unchanged' : 'changed', version: row.version, reason: null }
      })
      const count = (outcome: string) => results.filter((result) => result.outcome === outcome).length
      return { action: body.action, requested: ids.length, changed: count('changed'), unchanged: count('unchanged'), skipped: 0, not_found: 0, results }
    }, 'POST'],
    [new RegExp(`^${CASES_API}/[0-9a-f-]+/clone$`), (request) => {
      record(request)
      const from = cases.find((row) => row.id === request.path.split('/')[5]) as Row
      const made = {
        ...from, id: CLONED_CASE, title: `Copy of ${from.title}`, status: 'draft', version: 1, is_automated: false, automation_status: 'not_automated',
        cloned_from_id: from.id, cloned_from_version: from.version, cloned_from_title: from.title, created_at: isoAgo(0), updated_at: isoAgo(0),
      }
      cases.unshift(made)
      return respond(201, made)
    }, 'POST'],
    [CASES_API, (request) => {
      base.reads.push({ line: `${request.method} ${request.path}${request.url.search}`, body: null })
      const params = request.url.searchParams
      const folder = params.get('folder')
      const wanted = !folder || folder === 'none' ? [null] : [folder, ...(params.get('subfolders') === 'false' ? [] : below(folder))]
      const rows = folder ? cases.filter((row) => (wanted as unknown[]).includes(row.folder_id ?? null)) : cases
      const page = caseListAnswer(rows, params, String(base.user.id))
      return folder && params.get('include_automation') === 'true' ? { ...page, automation_rows_excluded: true } : page
    }],
    [`${PLANS_API}/${TM_PLAN_ID}/clone`, (request) => {
      record(request)
      plans.unshift(plan)
      return respond(201, plan)
    }, 'POST'],
    [`${PLANS_API}/${TM_PLAN_ID}`, () => plans[plans.length - 1]],
    [PLANS_API, () => ({ items: plans, total: plans.length, page: 1, size: 10, pages: 1 })],
    ...base.handlers,
  ]
  /** Which folder a case is in now. */
  const placeOf = (n: number) => (cases.find((row) => row.id === tmCaseId(n)) as Row).folder_path
  return { ...base, handlers, writes, placeOf }
}
