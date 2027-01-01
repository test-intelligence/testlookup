/**
 * TM-1 I5: importing a qTest workbook. The answers are what the server gives for the workbook `EXPORT` of
 * `backend/tests/qtest_workbooks.py`, in a project with folders and requirement links. In the workbook a case
 * is several rows, one for each step, and each module has a sheet: the rows here are its cases, in the order of
 * the workbook, and each says the sheet and the row where its case starts. The columns are qTest's, with what
 * each was read as.
 *
 * The first case has the priority Urgent (read as Critical) and a step with no text, the second has no priority
 * of its own (Undecided, read as Medium). The project has the two cases of the Checkout module already, from an
 * earlier import: "Pay by card" had the priority Low then, so an update changes it, and the other is unchanged.
 * A third sheet, Notes, is not a module's and is left out. A status of qTest is not applied, which each row says.
 *
 * The file is an `.xlsx` like any spreadsheet: only the server's answer says that it is qTest's.
 *
 * CONSUMERS: `tests/ci-e2e/test-management-import.spec.ts`, `tests/visual/prod-test-library.visual.spec.ts`.
 */
import { PROJECT_ID } from './fixtures'
import { importedCaseId } from './fixtures-test-library'

export const QTEST_FILE = 'Test Cases.xlsx'
export const QTEST_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
/** What the page sends: the fixture answers for the workbook, whatever the bytes (these start as a workbook's do). */
export const QTEST_BYTES = 'PK\u0003\u0004 a qTest workbook'
export const QTEST_TEXT =
  'Each case of the qTest export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.'
export const QTEST_TEXT_UPSERT =
  'Each case of the qTest export is one row, in the order of the file. A case that was imported before updates its test case, found by its qTest ID, in the columns the file has. The rest of the test case stays.'
export const QTEST_READ = 'Read: Name as Title, Id as External Ref, Precondition as Preconditions, Test Steps as Steps JSON, Module as Folder path'
export const QTEST_READ_VALUES = 'Read values: Urgent as Critical, Undecided as Medium'
const IGNORED = ['Status', 'Test Step Attachment', 'Sheet Notes (its first row has no Name column)']
export const QTEST_LEFT_OUT = `Not imported: ${IGNORED.join(', ')}`
export const QTEST_NOT_IMPORTED = 'Columns not imported: Attachments, Version (qTest), Assigned To, Field: Browser'
export const QTEST_FOLDERS = '1 new folder: Homepage'
export const QTEST_PICTURE = 'A picture in the text of the case was left out: the file has only its address.'
export const QTEST_NO_STEP_TEXT = 'A step with an expected result and no text of its own was left out.'
export const QTEST_SAME_CASE = 'Same title, objective, steps and expected result as an existing case.'
const statusIgnored = (status: string) => `Status '${status}' is ignored: imported cases start as Draft.`
const statusKept = (status: string) => `Status '${status}' is not applied: the case keeps the status it has.`
export const PAY_BY_CARD_CASE_ID = '5e6f7a8b-0000-4000-8000-000000000061'
/** Another case: its short name in the page (TC- and the start of its ID) differs from the first one's. */
const BASKET_CASE_ID = '6f7a8b9c-0000-4000-8000-000000000062'

const column = (name: string, reads_as: string | null, state?: string) => ({ name, state: state ?? (reads_as ? 'read' : 'unknown'), reads_as })
const COLUMNS = [
  column('Name', 'Title'), column('Id', 'External Ref'), column('Attachments', null), column('Status', null, 'ignored'), column('Type', 'Type'),
  column('Description', 'Description'), column('Precondition', 'Preconditions'), column('Requirements', 'Requirements'),
  column('Version (qTest)', null), column('Assigned To', null), column('Priority', 'Priority'), column('Field: Browser', null),
  column('Test Steps', 'Steps JSON'), column('Module', 'Folder path'),
]
const TARGETS = [
  'Title', 'Type', 'Priority', 'Severity', 'Feature Area', 'Objective', 'Preconditions', 'Steps', 'Expected Result', 'Automated',
  'Automation Status', 'Tags', 'Suite', 'Description', 'Test Data', 'Steps JSON', 'Parameters JSON', 'Owner', 'External Ref',
  'Requirements', 'Folder path',
]
const value = (name: string, text: string, rows: number, reads_as: string) => ({ column: name, value: text, rows, mapped: false, reads_as })
const VALUES = [
  value('Priority', 'Urgent', 1, 'critical'), value('Priority', 'Undecided', 1, 'medium'), value('Priority', 'Medium', 1, 'medium'),
  value('Priority', 'Low', 1, 'low'), value('Type', 'Manual', 2, 'manual'), value('Type', 'Automation', 1, 'automation'),
  value('Type', 'Performance', 1, 'performance'),
]
const NEW_FOLDERS = ['Homepage']

interface Case { title: string; place: string; status: string; notes: string[]; has?: string }
/** The workbook's cases, in its order: where each starts, qTest's status of it, and the case the project has of it. */
const CASES: Case[] = [
  { title: 'Open the home page', place: 'MD-2 Homepage, row 2', status: 'New', notes: [QTEST_NO_STEP_TEXT] },
  { title: 'Search a product', place: 'MD-2 Homepage, row 5', status: 'New', notes: [] },
  { title: 'Pay by card', place: 'MD-3 Checkout, row 2', status: 'Baselined', notes: [QTEST_PICTURE], has: PAY_BY_CARD_CASE_ID },
  { title: 'A basket without steps', place: 'MD-3 Checkout, row 4', status: 'New', notes: [], has: BASKET_CASE_ID },
]
export const QTEST_PLACES = CASES.map((one) => one.place)
/** The one case of the project that the workbook changes. */
const CHANGED = PAY_BY_CARD_CASE_ID

const change = (field: string, label: string, over: Record<string, unknown>) => ({
  field, label, before: null, after: null, steps: null, parameters: null, requirement_links: null, custom_fields: null,
  shared_steps: null, files: null, ...over,
})
/** What the update of "Pay by card" changes: its priority was raised in qTest. */
const CHANGES = [change('priority', 'Priority', { before: 'low', after: 'medium' })]

/** What the server answers for the workbook: its check, or (`applied`) its import. */
export function qtestAnswer(mode: 'create' | 'upsert', applied = false) {
  const upsert = mode === 'upsert'
  const rows = CASES.map((one, index) => {
    const row = index + 1
    const known = one.has !== undefined
    const update = upsert && one.has === CHANGED
    const unchanged = upsert && known && !update
    const same = known && !upsert
    const outcome = update ? (applied ? 'updated' : 'update') : unchanged ? 'unchanged' : same ? 'duplicate' : applied ? 'created' : 'create'
    return {
      row, outcome, title: one.title, reasons: same ? [QTEST_SAME_CASE] : [],
      // The status of an updated case is judged after the tool's own notes, so it is said after them.
      warnings: known && upsert ? [...one.notes, statusKept(one.status)] : [statusIgnored(one.status), ...one.notes],
      duplicate_of: same ? { case_id: one.has, title: one.title, row: null } : null,
      case_id: known && upsert ? one.has : applied && !known ? importedCaseId(row) : null,
      changed_fields: update ? CHANGES.map((each) => each.field) : [],
      changes: update ? CHANGES : null,
      new_status: null, source_file: one.place, source_line: null,
    }
  })
  return {
    project_id: PROJECT_ID, dry_run: !applied, file_name: QTEST_FILE, format: 'xlsx', mode,
    mapping_report: { tool: 'qTest', columns: COLUMNS, targets: TARGETS, values: VALUES },
    headers: {
      recognised: COLUMNS.filter((each) => each.state === 'read').map((each) => each.name),
      ignored: IGNORED,
      unknown: COLUMNS.filter((each) => each.state === 'unknown').map((each) => each.name),
    },
    new_folders: NEW_FOLDERS,
    summary: {
      rows: 4, create: 2, update: upsert ? 1 : 0, unchanged: upsert ? 1 : 0, conflict: 0, duplicate: upsert ? 0 : 2, invalid: 0,
      created: applied ? 2 : 0, updated: applied && upsert ? 1 : 0,
    },
    rows,
  }
}
