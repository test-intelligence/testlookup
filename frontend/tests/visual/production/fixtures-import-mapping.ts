/**
 * TM-1 I4: a file with its own column names and words, over `importWorld()` of
 * `fixtures-test-library.ts`. A small server that reads the `mapping` field of
 * the form as `core/case_import_mapping.py` does for this one file: without a
 * column for the titles it refuses the file and names its columns; a priority
 * it does not know makes a row invalid until the mapping says what it means.
 * The saved mappings live in the world's saved views. Not a spec file.
 */
import { respond, type ApiHandlers } from '../../lib/production-pages'
import { PROJECT_ID } from './fixtures'
import {
  IMPORT_API, IMPORT_TARGETS, LIBRARY_USERS, caseView, importWorld, importedCaseId, type CaseViewRow, type LibraryRole,
} from './fixtures-test-library'

export const TOOL_FILE = 'from-the-old-tool.csv'
export const NO_TITLE = 'The first row must name the columns, and one of them must be Title.'
export interface Mapping { columns: Record<string, string | null>; values: Record<string, Record<string, string>> }
const NONE: Mapping = { columns: {}, values: {} }

const COLUMNS = ['Case name', 'Importance', 'Kind', 'Tags', 'Reviewer', 'Created By']
const OWN: Record<string, string> = { Tags: 'Tags' }
const CASES = [
  ['Pay with a saved card', 'Must have', 'Regression'],
  ['Pay with a voucher', 'Must have', 'Regression'],
  ['Refund part of an order', 'P2', 'Smoke'],
  ['Change the delivery address', 'Nice to have', 'Smoke'],
  ['Print the invoice', 'P1', 'Smoke'],
]
const KNOWN: Record<string, Record<string, string>> = {
  Priority: { P1: 'high', P2: 'medium' },
  Type: { Regression: 'regression', Smoke: 'smoke' },
}

/** The mapping that imports the whole file. */
export const FULL_MAPPING: Mapping = {
  columns: { 'Case name': 'Title', Importance: 'Priority', Kind: 'Type', Reviewer: null },
  values: { Priority: { 'Must have': 'critical', 'Nice to have': 'low' } },
}

const csv = (cells: string[]) => cells.join(',')
export const toolCsv = () => `${[csv(COLUMNS), ...CASES.map(([name, importance, kind]) => csv([name, importance, kind, 'checkout', 'Priya', 'import']))].join('\r\n')}\r\n`

export const savedMappingRow = (n: number, name: string, mapping: Mapping, over: Partial<CaseViewRow> = {}) =>
  caseView(n, name, { kind: 'case_import_mapping', ...mapping }, { is_shared: true, ...over })

function reportOf(mapping: Mapping) {
  const readAs = (name: string) => (name in mapping.columns ? mapping.columns[name] : OWN[name] ?? null)
  const state = (name: string) => {
    if (name in mapping.columns) return mapping.columns[name] === null ? 'left_out' : 'mapped'
    return OWN[name] ? 'read' : name === 'Created By' ? 'ignored' : 'unknown'
  }
  const valuesOf = (target: 'Priority' | 'Type') => {
    const at = COLUMNS.findIndex((name) => readAs(name) === target)
    if (at < 0) return []
    return [...new Set(CASES.map((row) => row[at]))].map((value) => {
      const said = mapping.values[target]?.[value]
      return { column: target, value, rows: CASES.filter((row) => row[at] === value).length, mapped: Boolean(said), reads_as: said ?? KNOWN[target][value] ?? null }
    })
  }
  return {
    columns: COLUMNS.map((name) => ({ name, state: state(name), reads_as: readAs(name) })),
    targets: IMPORT_TARGETS,
    values: [...valuesOf('Priority'), ...valuesOf('Type')],
  }
}

/** What the server answers for the file read with `mapping`. */
export function mappedAnswer(mapping: Mapping, dry = true) {
  const report = reportOf(mapping)
  if (!report.columns.some((column) => column.reads_as === 'Title')) {
    return respond(422, { detail: { code: 'import_no_title_column', message: NO_TITLE, mapping_report: report } })
  }
  const unread = report.values.filter((value) => value.reads_as === null).map((value) => value.value)
  const rows = CASES.map(([title, importance], index) => {
    const bad = unread.includes(importance)
    return {
      row: index + 2, title, duplicate_of: null, warnings: [],
      outcome: bad ? 'invalid' : dry ? 'create' : 'created',
      reasons: bad ? ['Priority must be critical, high, medium or low (or P0 to P3).'] : [],
      case_id: bad || dry ? null : importedCaseId(index + 2),
    }
  })
  const invalid = rows.filter((row) => row.outcome === 'invalid').length
  const names = (state: string) => report.columns.filter((column) => column.state === state).map((column) => column.name)
  return {
    project_id: PROJECT_ID, dry_run: dry, file_name: TOOL_FILE, format: 'csv',
    headers: { recognised: [...names('read'), ...names('mapped')], ignored: [...names('ignored'), ...names('left_out')], unknown: names('unknown') },
    summary: { rows: rows.length, create: rows.length - invalid, duplicate: 0, invalid, created: dry ? 0 : rows.length - invalid },
    rows, mapping_report: report,
  }
}

export function importMappingWorld(options: { role?: LibraryRole; saved?: CaseViewRow[] } = {}) {
  const base = importWorld({ role: options.role ?? 'TESTER' })
  base.state.views.push(...(options.saved ?? []))
  /** The mapping each import request carried; null: none was sent. */
  const sent: { dry: boolean; mapping: Mapping | null }[] = []
  const handlers: ApiHandlers = [
    [IMPORT_API, (request) => {
      const raw = request.route.request().postData() ?? ''
      const field = /name="mapping"\r\n\r\n([\s\S]*?)\r\n--/.exec(raw)?.[1]
      const mapping = field ? (JSON.parse(field) as Mapping) : null
      const dry = request.url.searchParams.get('dry_run') !== 'false'
      sent.push({ dry, mapping })
      return mappedAnswer(mapping ?? NONE, dry)
    }, 'POST'],
    ...base.handlers,
  ]
  return { ...base, handlers, sent, user: LIBRARY_USERS[options.role ?? 'TESTER'] }
}
