/**
 * TM-1 I5: importing a Zephyr Scale XML export. The answers are what the server gives for the export in
 * `backend/tests/fixtures/zephyr_scale/export.xml`, in a project with folders and requirement links: the rows are
 * the export's cases in the order of the file, the columns are Zephyr Scale's, with what each was read as.
 *
 * The first case has a picture in a step (a note on its row), two cases have the priority Normal (read as Medium),
 * and the project has the third case already, from an earlier import: only an update takes it. A status of
 * Zephyr Scale is not applied (a tester's import), which each such row says.
 *
 * CONSUMERS: `tests/ci-e2e/test-management-import.spec.ts`, `tests/visual/prod-test-library.visual.spec.ts`.
 */
import { PROJECT_ID } from './fixtures'
import { importedCaseId } from './fixtures-test-library'

export const ZEPHYR_FILE = 'atm-exporter.xml'
/** What the page sends: the fixture answers for the export, whatever the bytes. */
export const ZEPHYR_XML = '<?xml version="1.0" encoding="UTF-8"?>\n<project>\n\t<projectKey>SHOP</projectKey>\n\t<testCases/>\n</project>\n'
export const ZEPHYR_TEXT =
  'Each case of the Zephyr Scale export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.'
export const ZEPHYR_TEXT_UPSERT =
  'Each case of the Zephyr Scale export is one row, in the order of the file. A case that was imported before updates its test case, found by its Zephyr Scale key, in the columns the file has. The rest of the test case stays.'
export const ZEPHYR_READ =
  'Read: Key as External Ref, Name as Title, Folder as Folder path, Component as Feature Area, Labels as Tags, Coverage as Requirements, Precondition as Preconditions, Steps as Steps JSON'
export const ZEPHYR_READ_VALUES = 'Read values: Normal as Medium'
export const ZEPHYR_LEFT_OUT = 'Not imported: Status, Folders with no test case'
export const ZEPHYR_NOT_IMPORTED =
  'Columns not imported: Owner (Zephyr Scale), Created By, Created On, Field: Automation, Field: Browsers, Estimated Time, Updated By, Updated On'
export const ZEPHYR_FOLDERS = '3 new folders: Accounts, Checkout, Checkout / Payments'
export const ZEPHYR_PICTURE = 'A picture in the text of the case was left out: the file has only its address.'
const statusIgnored = (status: string) => `Status '${status}' is ignored: imported cases start as Draft.`
/** What each row says beside its outcome, in the order of the file. */
const WARNINGS = [[statusIgnored('Approved'), ZEPHYR_PICTURE], [], [statusIgnored('Deprecated')], []]
export const ZEPHYR_CASE_DIFFERS =
  'This case was imported before, and its test case differs from the file. To update the test case, import with Update existing cases (--update on the command line).'
export const WRONG_PASSWORD_CASE_ID = '3c4d5e6f-0000-4000-8000-000000000041'

const column = (name: string, reads_as: string | null, state?: string) => ({ name, state: state ?? (reads_as ? 'read' : 'unknown'), reads_as })
const COLUMNS = [
  column('Key', 'External Ref'), column('Name', 'Title'), column('Folder', 'Folder path'), column('Status', null, 'ignored'),
  column('Priority', 'Priority'), column('Component', 'Feature Area'), column('Labels', 'Tags'), column('Coverage', 'Requirements'),
  column('Objective', 'Objective'), column('Precondition', 'Preconditions'), column('Steps', 'Steps JSON'), column('Test Data', 'Test Data'),
  column('Owner (Zephyr Scale)', null), column('Created By', null), column('Created On', null), column('Field: Automation', null),
  column('Field: Browsers', null), column('Estimated Time', null), column('Updated By', null), column('Updated On', null),
]
const TARGETS = [
  'Title', 'Type', 'Priority', 'Severity', 'Feature Area', 'Objective', 'Preconditions', 'Steps', 'Expected Result', 'Automated',
  'Automation Status', 'Tags', 'Suite', 'Description', 'Test Data', 'Steps JSON', 'Parameters JSON', 'Owner', 'External Ref',
  'Requirements', 'Folder path',
]
const value = (text: string, rows: number, reads_as: string) => ({ column: 'Priority', value: text, rows, mapped: false, reads_as })
const VALUES = [value('High', 1, 'high'), value('Normal', 2, 'medium'), value('Low', 1, 'low')]
const NEW_FOLDERS = ['Accounts', 'Checkout', 'Checkout/Payments']

/** The export's cases, in its order. The third is the one the project has. */
const TITLES = ['Pay an order by card', 'A declined card is explained', 'Sign in with a wrong password', 'Pay an order twice']
const HAS_A_CASE = 3

const change = (field: string, label: string, over: Record<string, unknown>) => ({
  field, label, before: null, after: null, steps: null, parameters: null, requirement_links: null, custom_fields: null,
  shared_steps: null, files: null, ...over,
})
/** What the update of the third case changes: its priority was lowered in Zephyr Scale. */
const CHANGES = [change('priority', 'Priority', { before: 'medium', after: 'low' })]

/** What the server answers for the export: its check, or (`applied`) its import. */
export function zephyrAnswer(mode: 'create' | 'upsert', applied = false) {
  const rows = TITLES.map((title, index) => {
    const row = index + 1
    const known = row === HAS_A_CASE
    const update = known && mode === 'upsert'
    const differs = known && mode === 'create'
    const outcome = update ? (applied ? 'updated' : 'update') : differs ? 'duplicate' : applied ? 'created' : 'create'
    return {
      row, outcome, title, reasons: differs ? [ZEPHYR_CASE_DIFFERS] : [], warnings: WARNINGS[index],
      duplicate_of: differs ? { case_id: WRONG_PASSWORD_CASE_ID, title, row: null } : null,
      case_id: known && !differs ? WRONG_PASSWORD_CASE_ID : applied && !known ? importedCaseId(row) : null,
      changed_fields: update ? CHANGES.map((one) => one.field) : [],
      changes: update ? CHANGES : null,
      new_status: null,
    }
  })
  const upsert = mode === 'upsert'
  return {
    project_id: PROJECT_ID, dry_run: !applied, file_name: ZEPHYR_FILE, format: 'xml', mode,
    mapping_report: { tool: 'Zephyr Scale', columns: COLUMNS, targets: TARGETS, values: VALUES },
    headers: {
      recognised: COLUMNS.filter((one) => one.state === 'read').map((one) => one.name),
      ignored: ['Status', 'Folders with no test case'],
      unknown: COLUMNS.filter((one) => one.state === 'unknown').map((one) => one.name),
    },
    new_folders: NEW_FOLDERS,
    summary: {
      rows: 4, create: 3, update: upsert ? 1 : 0, unchanged: 0, conflict: 0, duplicate: upsert ? 0 : 1, invalid: 0,
      created: applied ? 3 : 0, updated: applied && upsert ? 1 : 0,
    },
    rows,
  }
}
