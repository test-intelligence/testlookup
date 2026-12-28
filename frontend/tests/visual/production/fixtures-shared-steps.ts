/**
 * TM-6 L2 "shared steps" and L4 "files on a test case" hermetic answers: the world
 * `tests/ci-e2e/test-case-shared-steps.spec.ts` and `prod-shared-steps.visual.spec.ts` open. It COMPOSES
 * `caseFiltersWorld()` (never edits it) and lists its own handlers FIRST (first match wins).
 *
 * A shop with three sets of shared steps: Sign in (version 3, four test cases, two of them at an older version), Fill
 * the cart and Sign out. The versions, and the steps the test cases have, are kept as the server keeps them: a test
 * case names a version and holds its text, a new version changes no test case, and an update of one is a new version of
 * it. `REFUSED` cannot be updated. Two files on the first test case. `none` starts without any. Every write is recorded
 * (`writes`).
 *
 * Not a spec file.
 */
import { respond, respondRaw, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID } from './fixtures'
import { bodyOf } from './fixtures-in-page'
import { SCREENSHOT } from './fixtures-plan-runs'
import { caseFiltersWorld, CASES_API, tmCaseId, type LibraryRole } from './fixtures-test-library'

type Row = Record<string, unknown>
type Step = { step_number: number; action: string; expected_result?: string | null; shared_block_id?: string; shared_block_version?: number }
interface Version { version: number; steps: Step[]; change_summary: string | null; changed_by_name: string; created_at: string }
interface Block { id: string; name: string; description: string | null; removed: boolean; versions: Version[] }

export const SHARED_API = '/api/v1/test-management/shared-steps'
export const CASE_FILES_API = '/api/v1/test-management/case-files'
const id = (n: number) => `9f800000-0000-4000-8000-0000000000${String(n).padStart(2, '0')}`
export const SHARED = { signIn: id(1), cart: id(2), signOut: id(3), added: id(11) }
export const CASE_FILE = { cards: id(21), picture: id(22) }
export const NEW_CASE = '9f810000-0000-4000-8000-000000000001'
/** The third test case: an open review holds it. */
export const REFUSED = { n: 2, reason: 'The test case is in review.' }
export const NAME_TAKEN = 'The project already has shared steps named "Sign out".'
export const malwareInFile = (name: string) => `The malware scanner found Win.Test.EICAR_HDB-1 in "${name}", so it was not attached.`

const step = (step_number: number, action: string, expected_result: string | null = null): Step => ({ step_number, action, expected_result })
const FIRST = [step(1, 'Open the sign-in page', 'The form is shown'), step(2, 'Sign in as a customer', "The customer's name is at the top")]
const SECOND = [FIRST[0], step(2, 'Enter the e-mail address and the password'), step(3, 'Press Sign in', "The customer's name is at the top")]
const THIRD = [...SECOND, step(4, 'Enter the code from the e-mail', 'The account page opens')]
const version = (n: number, steps: Step[], days: number, change_summary: string | null = null, changed_by_name = 'Priya Nair'): Version =>
  ({ version: n, steps, change_summary, changed_by_name, created_at: isoAgo(days) })
const BLOCKS: Block[] = [
  {
    id: SHARED.signIn, name: 'Sign in', description: 'For every test case that starts with a signed-in customer', removed: false,
    versions: [version(1, FIRST, 40), version(2, SECOND, 21, 'One step for each action'), version(3, THIRD, 2, 'Signing in now asks for a code')],
  },
  {
    id: SHARED.cart, name: 'Fill the cart', description: null, removed: false,
    versions: [version(1, [step(1, 'Add two items to the cart', 'The cart shows 2'), step(2, 'Open the cart')], 30, null, 'Dana Reyes')],
  },
  { id: SHARED.signOut, name: 'Sign out', description: null, removed: false, versions: [version(1, [step(1, 'Press Sign out', 'The sign-in page opens')], 30)] },
]
/** Which shared steps the test cases have, by their place in the list, before their own steps. */
const USES: [string, number][][] = [
  [[SHARED.signIn, 2], [SHARED.cart, 1]], [[SHARED.signIn, 3]], [[SHARED.signIn, 1]], [[SHARED.cart, 1]], [[SHARED.signIn, 3]],
]
const file = (fileId: string, file_name: string, media_type: string, size_bytes: number, over: Row = {}): Row => ({
  id: fileId, file_name, media_type, size_bytes, scan_status: 'clean', uploaded_by_name: 'Priya Nair', uploaded_at: isoAgo(6), ...over,
})
const FILE_RULES = {
  extensions: ['csv', 'gif', 'har', 'jpeg', 'jpg', 'json', 'log', 'mp4', 'pdf', 'png', 'txt', 'webm', 'webp', 'xml', 'zip'],
  max_bytes: 26_214_400, per_case: 10,
}

export interface SharedStepsOptions {
  role?: LibraryRole
  /** The project has no shared steps and no files yet. */
  none?: boolean
}

export function sharedStepsWorld(options: SharedStepsOptions = {}) {
  const base = caseFiltersWorld({ role: options.role ?? 'QA_LEAD', views: () => [] })
  const { cases } = base
  const writes: { path: string; body: unknown }[] = []
  /** What was downloaded or shown: every read of a file is kept in the audit log. */
  const fileReads: string[] = []
  let blocks: Block[] = options.none ? [] : BLOCKS.map((one) => ({ ...one, versions: [...one.versions] }))
  const files = new Map<string, Row>()
  let made = 0

  const newest = (block: Block) => block.versions[block.versions.length - 1]
  const blockOf = (blockId: unknown) => blocks.find((one) => one.id === blockId)
  const textOf = (blockId: string, n: number): Step[] =>
    ((blockOf(blockId)?.versions.find((one) => one.version === n)?.steps ?? []).map((one) => ({ ...one, shared_block_id: blockId, shared_block_version: n })))
  const stepsOf = (row: Row) => (row.steps ?? []) as Step[]
  const usedVersions = (row: Row, blockId: string) =>
    [...new Set(stepsOf(row).filter((one) => one.shared_block_id === blockId).map((one) => Number(one.shared_block_version)))].sort()
  const retired = (row: Row) => row.status === 'deprecated' || row.status === 'archived'

  /** The steps and the files of a test case, with what the server says of them. */
  function put(row: Row, steps: Step[], fileIds: string[]): Row {
    const numbered = steps.map((one, index) => ({ ...one, step_number: index + 1 }))
    const pairs = [...new Set(numbered.filter((one) => one.shared_block_id).map((one) => `${one.shared_block_id}@${one.shared_block_version}`))]
    const shared = pairs.map((pair) => {
      const [blockId, n] = [pair.slice(0, pair.indexOf('@')), Number(pair.slice(pair.indexOf('@') + 1))]
      const block = blockOf(blockId) as Block
      return { id: blockId, name: block.name, version: n, step_count: textOf(blockId, n).length, current_version: newest(block).version, removed: block.removed }
    })
    return Object.assign(row, {
      steps: numbered.length ? numbered : null, shared_steps: shared.length ? shared : null,
      file_ids: fileIds.length ? fileIds : null, files: fileIds.length ? fileIds.map((one) => files.get(one)) : null,
    })
  }
  const again = (row: Row) => put(row, stepsOf(row), (row.file_ids as string[] | null) ?? [])
  if (!options.none) {
    files.set(CASE_FILE.cards, file(CASE_FILE.cards, 'test-cards.csv', 'text/csv', 2_048))
    files.set(CASE_FILE.picture, file(CASE_FILE.picture, 'cart-with-two-items.png', 'image/png', 184_320, { scan_status: 'not_scanned' }))
  }
  cases.forEach((row, i) => {
    const uses = options.none ? [] : (USES[i] ?? [])
    const own = [step(0, 'Refresh the page', 'The cart still shows both items')]
    put(row, [...uses.flatMap(([blockId, n]) => textOf(blockId, n)), ...own], i === 0 ? [...files.keys()] : [])
  })

  const record = (request: ApiRequest): Row => {
    const body = (bodyOf(request) ?? {}) as Row
    writes.push({ path: `${request.method} ${request.path}`, body })
    return body
  }
  const last = (request: ApiRequest) => request.path.split('/')[5]
  const summary = (block: Block): Row => {
    const using = cases.filter((row) => usedVersions(row, block.id).length)
    const now = newest(block)
    return {
      id: block.id, project_id: PROJECT_ID, name: block.name, description: block.description, version: now.version, step_count: now.steps.length,
      used_by: using.length, outdated: using.filter((row) => !retired(row) && usedVersions(row, block.id).some((n) => n < now.version)).length,
      updated_at: now.created_at, updated_by_name: now.changed_by_name,
    }
  }
  const detail = (block: Block): Row => ({
    ...summary(block), steps: newest(block).steps,
    test_cases: cases.filter((row) => usedVersions(row, block.id).length).map((row) => ({
      id: row.id, title: row.title, status: row.status, version: row.version, uses_versions: usedVersions(row, block.id),
      outdated: !retired(row) && usedVersions(row, block.id).some((n) => n < newest(block).version),
    })).sort((a, b) => String(a.title).localeCompare(String(b.title))),
  })
  const numberedOf = (steps: unknown) => (steps as Step[]).map((one, index) => step(index + 1, one.action, one.expected_result ?? null))
  const missing = () => respond(404, { detail: 'Shared steps not found' })

  const oneBlock = new RegExp(`^${SHARED_API}/[0-9a-f-]+$`)
  const handlers: ApiHandlers = [
    [SHARED_API, () => ({
      project_id: PROJECT_ID, max_blocks: 500, items: blocks.filter((one) => !one.removed).map(summary).sort((a, b) => String(a.name).localeCompare(String(b.name))),
    })],
    [SHARED_API, (request) => {
      const body = record(request)
      if (body.name === 'Sign out') return respond(409, { detail: NAME_TAKEN })
      const block: Block = {
        id: SHARED.added, name: String(body.name), description: (body.description as string | null) ?? null, removed: false,
        versions: [version(1, numberedOf(body.steps), 0, null, base.user.full_name)],
      }
      blocks.push(block)
      return respond(201, detail(block))
    }, 'POST'],
    [new RegExp(`^${SHARED_API}/[0-9a-f-]+/versions$`), (request) => {
      const block = blockOf(last(request))
      return block ? [...block.versions].reverse() : missing()
    }],
    [oneBlock, (request) => {
      const block = blockOf(last(request))
      return block && !block.removed ? detail(block) : missing()
    }],
    [oneBlock, (request) => {
      const body = record(request)
      const block = blockOf(last(request)) as Block
      if (body.name) block.name = String(body.name)
      if ('description' in body) block.description = body.description as string | null
      if (body.steps) {
        block.versions.push(version(newest(block).version + 1, numberedOf(body.steps), 0, (body.change_summary as string) ?? null, base.user.full_name))
      }
      cases.forEach(again)
      return detail(block)
    }, 'PATCH'],
    [oneBlock, (request) => {
      record(request)
      const block = blockOf(last(request)) as Block
      const using = cases.filter((row) => usedVersions(row, block.id).length).length
      if (using) block.removed = true
      else blocks = blocks.filter((one) => one !== block)
      cases.forEach(again)
      return { id: block.id, deleted: using === 0, test_cases: using }
    }, 'DELETE'],
    [`${CASE_FILES_API}/rules`, () => FILE_RULES],
    [CASE_FILES_API, (request) => {
      const name = /filename="([^"]+)"/.exec(request.route.request().postDataBuffer()?.toString('utf8') ?? '')?.[1] ?? 'file'
      writes.push({ path: `POST ${request.path}`, body: { file: name } })
      if (name.startsWith('infected')) return respond(422, { detail: malwareInFile(name) })
      made += 1
      const row = file(id(30 + made), name, name.endsWith('.png') ? 'image/png' : 'text/plain', 4_096, { uploaded_by_name: base.user.full_name, uploaded_at: isoAgo(0) })
      files.set(String(row.id), row)
      return respond(201, row)
    }, 'POST'],
    [new RegExp(`^${CASE_FILES_API}/[0-9a-f-]+$`), (request) => {
      fileReads.push(last(request))
      return files.get(last(request))?.media_type === 'image/png' ? respondRaw(SCREENSHOT, 'image/png') : respondRaw('number,name\n4111,Visa\n', 'text/csv')
    }],
    [`${CASES_API}/bulk`, (request) => {
      const body = record(request)
      const block = blockOf(body.shared_block_id) as Block
      const ids = body.case_ids as string[]
      const results = ids.map((caseId) => {
        const row = cases.find((other) => other.id === caseId) as Row
        if (caseId === tmCaseId(REFUSED.n)) return { id: caseId, title: row.title, outcome: 'skipped', version: row.version, reason: REFUSED.reason }
        const seen = new Set<string>()
        const steps = stepsOf(row).flatMap((one) => {
          if (one.shared_block_id !== block.id) return [one]
          const use = `${one.shared_block_id}@${one.shared_block_version}`
          if (seen.has(use)) return []
          seen.add(use)
          return textOf(block.id, newest(block).version)
        })
        put(Object.assign(row, { version: Number(row.version) + 1 }), steps, (row.file_ids as string[] | null) ?? [])
        return { id: caseId, title: row.title, outcome: 'changed', version: row.version, reason: null }
      })
      const changed = results.filter((one) => one.outcome === 'changed').length
      return { action: body.action, requested: ids.length, changed, unchanged: 0, skipped: ids.length - changed, not_found: 0, results }
    }, 'POST'],
    [CASES_API, (request) => {
      const { steps, file_ids: fileIds, ...body } = record(request)
      const row: Row = { ...cases[0], ...body, id: NEW_CASE, status: 'draft', version: 1, assignee_id: null, created_at: isoAgo(0), updated_at: isoAgo(0) }
      cases.unshift(put(row, (steps as Step[]) ?? [], (fileIds as string[]) ?? []) as (typeof cases)[number])
      return respond(201, row)
    }, 'POST'],
    [new RegExp(`^${CASES_API}/[0-9a-f-]+$`), (request) => {
      const { steps, file_ids: fileIds, expected_version: _seen, ...body } = record(request)
      const row = cases.find((one) => one.id === last(request)) as Row
      Object.assign(row, body, { version: Number(row.version) + 1 })
      return put(row, (steps as Step[] | undefined) ?? stepsOf(row), (fileIds as string[] | null | undefined) ?? (fileIds === undefined ? ((row.file_ids as string[] | null) ?? []) : []))
    }, 'PATCH'],
    ...base.handlers,
  ]
  return { ...base, handlers, writes, fileReads }
}
