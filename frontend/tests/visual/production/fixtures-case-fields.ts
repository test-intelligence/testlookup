/**
 * TM-6 L3 "custom fields" and L5 "templates" hermetic answers: the world `tests/ci-e2e/test-case-custom-fields.spec.ts`
 * and `prod-test-case-fields.visual.spec.ts` open. It COMPOSES `caseFiltersWorld()` (never edits it) and lists its own
 * handlers FIRST (first match wins).
 *
 * A shop's test cases with five fields: Browser (required), Platforms, Release date, Load time and Signed off by; the
 * removed Region is still counted on two cases. Two templates. The fields, templates and values are kept as the server
 * keeps them, so what a form saves shows in the lists that are read next. `none` starts without any. Every write is
 * recorded (`writes`).
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID } from './fixtures'
import { bodyOf } from './fixtures-in-page'
import { caseFiltersWorld, caseListAnswer, CASES_API, type LibraryRole } from './fixtures-test-library'

type Row = Record<string, unknown>

export const CASE_FIELDS_API = '/api/v1/test-management/case-fields'
export const CASE_TEMPLATES_API = '/api/v1/test-management/case-templates'
export const CASES_BULK_API = `${CASES_API}/bulk`
/** A member of the project: `membersOf()` lists them, so a Person field offers them. */
export const PRIYA = '00000000-0000-4000-8000-0000000000b1'
export const NEW_CASE = '9f710000-0000-4000-8000-000000000001'
const id = (n: number) => `9f700000-0000-4000-8000-0000000000${String(n).padStart(2, '0')}`
export const NAME_REMOVED = '"Region" is a removed field of this project: bring it back instead.'

const field = (n: number, key: string, name: string, type: string, over: Row = {}): Row => ({
  id: id(n), project_id: PROJECT_ID, key, name, type, options: [], required: false, help_text: null, position: n, removed: false, ...over,
})
const FIELDS = [
  field(1, 'browser', 'Browser', 'single_choice', { options: ['Chrome', 'Firefox', 'Safari'], required: true }),
  field(2, 'platforms', 'Platforms', 'multi_choice', { options: ['Web', 'iOS', 'Android'], help_text: 'Every platform the test case runs on' }),
  field(3, 'release_date', 'Release date', 'date'),
  field(4, 'load_time', 'Load time', 'number', { help_text: 'In seconds, at most' }),
  field(5, 'signed_off_by', 'Signed off by', 'user'),
  field(6, 'region', 'Region', 'text', { removed: true }),
]
const template = (n: number, name: string, over: Row = {}): Row => ({
  id: id(20 + n), project_id: PROJECT_ID, name, description: null, test_type: null, priority: null, preconditions: null, steps: null, expected_result: null,
  tags: null, custom_fields: null, created_at: isoAgo(3), updated_at: isoAgo(1), ...over,
})
const TEMPLATES = [
  template(1, 'API check', {
    description: 'One endpoint and its answer', test_type: 'integration', priority: 'high', preconditions: 'The service is running.',
    steps: [
      { step_number: 1, action: 'Send the request', expected_result: 'The status is 200' },
      { step_number: 2, action: 'Read the answer', expected_result: 'Every field of the contract is there' },
    ],
    tags: ['api'], custom_fields: { browser: 'Chrome', load_time: 2 },
  }),
  template(2, 'Smoke check', { test_type: 'smoke', tags: ['smoke'] }),
]
/** The values of the eight cases, by their place in the list. */
const VALUES: (Row | null)[] = [
  { browser: 'Chrome', platforms: ['Web', 'iOS'], release_date: '2026-10-01', load_time: 2.5, signed_off_by: PRIYA },
  { browser: 'Firefox', platforms: ['Web'], load_time: 4 }, { browser: 'Chrome', release_date: '2026-11-15' }, { browser: 'Safari', region: 'EU' },
  { browser: 'Chrome', load_time: 9 }, null, null, { region: 'US' },
]

export interface CaseFieldsOptions {
  role?: LibraryRole
  /** The project has no field and no template yet. */
  none?: boolean
}

export function caseFieldsWorld(options: CaseFieldsOptions = {}) {
  const base = caseFiltersWorld({ role: options.role ?? 'QA_LEAD', views: () => [] })
  const { cases } = base
  const writes: { path: string; body: unknown }[] = []
  let fields: Row[] = options.none ? [] : FIELDS.map((one) => ({ ...one }))
  let templates: Row[] = options.none ? [] : TEMPLATES.map((one) => ({ ...one }))
  let made = 0
  const put = (row: Row, values: Row | null) => Object.assign(row, {
    custom_fields: values && Object.keys(values).length ? values : null, custom_field_people: { [PRIYA]: 'Priya Nair' },
  })
  cases.forEach((row, i) => put(row, options.none ? null : VALUES[i]))
  const valuesOf = (row: Row) => (row.custom_fields ?? {}) as Row
  /** What a write names changes, null takes a value out. */
  const merge = (row: Row, change: Row) => put(row, Object.fromEntries(Object.entries({ ...valuesOf(row), ...change }).filter(([, value]) => value !== null)))

  const record = (request: ApiRequest): Row => {
    const body = (bodyOf(request) ?? {}) as Row
    writes.push({ path: `${request.method} ${request.path}`, body })
    return body
  }
  const last = (request: ApiRequest) => request.path.split('/')[5]
  const used = (one: Row) => cases.filter((row) => String(one.key) in valuesOf(row)).length
  const fieldList = (usage: boolean): Row => ({
    project_id: PROJECT_ID, max_fields: 30,
    items: [...fields].sort((a, b) => Number(a.removed) - Number(b.removed) || Number(a.position) - Number(b.position))
      .map((one) => (usage ? { ...one, cases: used(one) } : one)),
  })
  const matches = (row: Row, filter: string) => {
    const [key, wanted] = [filter.slice(0, filter.indexOf(':')), filter.slice(filter.indexOf(':') + 1)]
    const value = valuesOf(row)[key]
    if (!wanted) return value === undefined
    if (wanted.includes('..')) {
      const [from, to] = wanted.split('..')
      return value !== undefined && (!from || Number(value) >= Number(from)) && (!to || Number(value) <= Number(to))
    }
    return Array.isArray(value) ? value.includes(wanted) : String(value) === wanted
  }

  const oneField = new RegExp(`^${CASE_FIELDS_API}/[0-9a-f-]+$`)
  const oneTemplate = new RegExp(`^${CASE_TEMPLATES_API}/[0-9a-f-]+$`)
  const handlers: ApiHandlers = [
    [`${CASE_FIELDS_API}/order`, (request) => {
      const order = record(request).field_ids as string[]
      fields = fields.map((one) => (order.includes(String(one.id)) ? { ...one, position: order.indexOf(String(one.id)) } : one))
      return fieldList(false)
    }, 'PUT'],
    [CASE_FIELDS_API, (request) => fieldList(request.url.searchParams.get('usage') === 'true')],
    [CASE_FIELDS_API, (request) => {
      const body = record(request)
      if (body.name === 'Region') return respond(409, { detail: NAME_REMOVED })
      made += 1
      const name = String(body.name)
      const row = field(10 + made, name.toLowerCase().replace(/ /g, '_'), name, String(body.type), {
        required: body.required, options: body.options ?? [], help_text: body.help_text ?? null,
      })
      fields.push(row)
      return respond(201, row)
    }, 'POST'],
    [oneField, (request) => {
      const body = record(request)
      return Object.assign(fields.find((one) => one.id === last(request)) as Row, body)
    }, 'PATCH'],
    [oneField, (request) => {
      record(request)
      const row = fields.find((one) => one.id === last(request)) as Row
      const count = used(row)
      if (count) row.removed = true
      else fields = fields.filter((one) => one !== row)
      return { deleted: count === 0, cases: count }
    }, 'DELETE'],
    [CASE_TEMPLATES_API, () => ({ project_id: PROJECT_ID, items: [...templates].sort((a, b) => String(a.name).localeCompare(String(b.name))), max_templates: 50 })],
    [CASE_TEMPLATES_API, (request) => {
      const { project_id: _project, ...body } = record(request)
      made += 1
      const row = template(10 + made, String(body.name), body)
      templates.push(row)
      return respond(201, row)
    }, 'POST'],
    [oneTemplate, (request) => {
      const body = record(request)
      return Object.assign(templates.find((one) => one.id === last(request)) as Row, body)
    }, 'PATCH'],
    [oneTemplate, (request) => {
      record(request)
      templates = templates.filter((one) => one.id !== last(request))
      return respond(204, '')
    }, 'DELETE'],
    [CASES_BULK_API, (request) => {
      const body = record(request)
      const ids = body.case_ids as string[]
      const results = ids.map((caseId) => {
        const row = cases.find((other) => other.id === caseId) as Row
        merge(row, { [String(body.field)]: body.value })
        return { id: caseId, title: row.title, outcome: 'changed', version: Number(row.version) + 1, reason: null }
      })
      return { action: body.action, requested: ids.length, changed: ids.length, unchanged: 0, skipped: 0, not_found: 0, results }
    }, 'POST'],
    [CASES_API, (request) => {
      const { custom_fields: values, ...body } = record(request)
      const row = put({ ...cases[0], ...body, id: NEW_CASE, status: 'draft', version: 1, assignee_id: null, created_at: isoAgo(0), updated_at: isoAgo(0) }, (values as Row) ?? null)
      cases.unshift(row as (typeof cases)[number])
      return respond(201, row)
    }, 'POST'],
    [new RegExp(`^${CASES_API}/[0-9a-f-]+$`), (request) => {
      const { custom_fields: values, expected_version: _seen, ...body } = record(request)
      const row = cases.find((one) => one.id === last(request)) as Row
      Object.assign(row, body, { version: Number(row.version) + 1 })
      return merge(row, (values as Row) ?? {})
    }, 'PATCH'],
    [CASES_API, (request) => {
      base.reads.push({ line: `${request.method} ${request.path}${request.url.search}`, body: null })
      const params = request.url.searchParams
      const filters = params.getAll('custom_field')
      // One value of a field or another; every field that is named.
      const keys = [...new Set(filters.map((one) => one.slice(0, one.indexOf(':'))))]
      const rows = cases.filter((row) => keys.every((key) => filters.some((one) => one.startsWith(`${key}:`) && matches(row, one))))
      const page = caseListAnswer(rows, params, String(base.user.id))
      return filters.length && params.get('include_automation') === 'true' ? { ...page, automation_rows_excluded: true } : page
    }],
    ...base.handlers,
  ]
  return { ...base, handlers, writes }
}
