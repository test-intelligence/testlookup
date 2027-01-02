/**
 * TM-1 I5: importing Jira's XML export of Xray's tests. The answers are what the server gives for the export in
 * `backend/tests/fixtures/xray/export.xml`, in a project with folders and requirement links: the rows are the
 * export's tests in the order of the file, the columns are Jira's, with what each was read as.
 *
 * The export also holds a precondition, a test set and a story, which are not tests and are counted as left out.
 * The first test has the priority Highest (read as Critical). The third has a picture in a step and a step with
 * no text (two notes on its row). The project has the second test already, from an earlier import in which its
 * priority was High: as it is the same in its title and steps, only an update takes it. A status of Jira is not
 * applied, which each row says.
 *
 * CONSUMERS: `tests/ci-e2e/test-management-import.spec.ts`, `tests/visual/prod-test-library.visual.spec.ts`.
 */
import { PROJECT_ID } from './fixtures'
import { importedCaseId } from './fixtures-test-library'

/** The name Jira gives the file of an exported search. */
export const XRAY_FILE = 'SearchRequest.xml'
/** What the page sends: the fixture answers for the export, whatever the bytes. */
export const XRAY_XML = '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="0.92">\n<channel>\n\t<title>Jira</title>\n</channel>\n</rss>\n'
export const XRAY_TEXT =
  'Each case of the Xray export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.'
export const XRAY_TEXT_UPSERT =
  'Each case of the Xray export is one row, in the order of the file. A case that was imported before updates its test case, found by its Jira key, in the columns the file has. The rest of the test case stays.'
export const XRAY_READ =
  'Read: Key as External Ref, Summary as Title, Test Repository Path as Folder path, Test Type as Type, Component as Feature Area, Labels as Tags, Coverage as Requirements, Steps as Steps JSON'
export const XRAY_READ_VALUES = 'Read values: Highest as Critical'
const NOT_TESTS = 'Issues that are not tests: 3 (Pre-Condition, Test Set, Story)'
const IGNORED = ['Status', 'Votes and watchers', 'Time tracking', 'Comments', 'Attachments', NOT_TESTS]
export const XRAY_LEFT_OUT = `Not imported: ${IGNORED.join(', ')}`
export const XRAY_NOT_IMPORTED =
  'Columns not imported: Issue Type, Links, Environment, Affects Version, Fix Version, Assignee, Reporter, Resolution, Created, Updated, Link, Field: Automation, Field: Browsers, Field: Rank, Field: Cucumber Test Type'
export const XRAY_FOLDERS = '2 new folders: Orders, Orders / Returns'
export const XRAY_PICTURE = 'A picture in the text of the case was left out: the file has only its address.'
export const XRAY_NO_STEP_TEXT = 'A step with an expected result and no text of its own was left out.'
export const XRAY_SAME_CASE = 'Same title, objective, steps and expected result as an existing case.'
const statusIgnored = (status: string) => `Status '${status}' is ignored: imported cases start as Draft.`
const statusKept = (status: string) => `Status '${status}' is not applied: the case keeps the status it has.`
export const LATE_RETURN_CASE_ID = '4d5e6f7a-0000-4000-8000-000000000051'

const column = (name: string, reads_as: string | null, state?: string) => ({ name, state: state ?? (reads_as ? 'read' : 'unknown'), reads_as })
const COLUMNS = [
  column('Key', 'External Ref'), column('Summary', 'Title'), column('Test Repository Path', 'Folder path'), column('Issue Type', null),
  column('Status', null, 'ignored'), column('Priority', 'Priority'), column('Test Type', 'Type'), column('Component', 'Feature Area'),
  column('Labels', 'Tags'), column('Coverage', 'Requirements'), column('Links', null), column('Description', 'Description'),
  column('Steps', 'Steps JSON'), column('Test Data', 'Test Data'), column('Environment', null), column('Affects Version', null),
  column('Fix Version', null), column('Assignee', null), column('Reporter', null), column('Resolution', null), column('Created', null),
  column('Updated', null), column('Link', null), column('Field: Automation', null), column('Field: Browsers', null), column('Field: Rank', null),
  column('Field: Cucumber Test Type', null),
]
const TARGETS = [
  'Title', 'Type', 'Priority', 'Severity', 'Feature Area', 'Objective', 'Preconditions', 'Steps', 'Expected Result', 'Automated',
  'Automation Status', 'Tags', 'Suite', 'Description', 'Test Data', 'Steps JSON', 'Parameters JSON', 'Owner', 'External Ref',
  'Requirements', 'Folder path',
]
const value = (name: string, text: string, rows: number, reads_as: string) => ({ column: name, value: text, rows, mapped: false, reads_as })
const VALUES = [
  value('Priority', 'Highest', 1, 'critical'), value('Priority', 'Medium', 1, 'medium'), value('Priority', 'Low', 1, 'low'),
  value('Type', 'Manual', 2, 'manual'), value('Type', 'Cucumber', 1, 'cucumber'),
]
const NEW_FOLDERS = ['Orders', 'Orders/Returns']

/** The export's tests, in its order, with Jira's status of each. The second is the one the project has. */
const TESTS: Array<[string, string, string[]]> = [
  ['Return an order', 'To Do', []],
  ['A return after 30 days is refused', 'Done', []],
  ['The refund reaches the card', 'To Do', [XRAY_PICTURE, XRAY_NO_STEP_TEXT]],
]
const HAS_A_CASE = 2

const change = (field: string, label: string, over: Record<string, unknown>) => ({
  field, label, before: null, after: null, steps: null, parameters: null, requirement_links: null, custom_fields: null,
  shared_steps: null, files: null, ...over,
})
/** What the update of the second test changes: its priority was lowered in Jira. */
const CHANGES = [change('priority', 'Priority', { before: 'high', after: 'medium' })]

/** What the server answers for the export: its check, or (`applied`) its import. */
export function xrayAnswer(mode: 'create' | 'upsert', applied = false) {
  const rows = TESTS.map(([title, status, notes], index) => {
    const row = index + 1
    const known = row === HAS_A_CASE
    const update = known && mode === 'upsert'
    const same = known && mode === 'create'
    const outcome = update ? (applied ? 'updated' : 'update') : same ? 'duplicate' : applied ? 'created' : 'create'
    return {
      row, outcome, title, reasons: same ? [XRAY_SAME_CASE] : [],
      warnings: [update ? statusKept(status) : statusIgnored(status), ...notes],
      duplicate_of: same ? { case_id: LATE_RETURN_CASE_ID, title, row: null } : null,
      case_id: update ? LATE_RETURN_CASE_ID : applied && !known ? importedCaseId(row) : null,
      changed_fields: update ? CHANGES.map((one) => one.field) : [],
      changes: update ? CHANGES : null,
      new_status: null, source_file: null, source_line: null,
    }
  })
  const upsert = mode === 'upsert'
  return {
    project_id: PROJECT_ID, dry_run: !applied, file_name: XRAY_FILE, format: 'xml', mode,
    mapping_report: { tool: 'Xray', columns: COLUMNS, targets: TARGETS, values: VALUES },
    headers: {
      recognised: COLUMNS.filter((one) => one.state === 'read').map((one) => one.name),
      ignored: IGNORED,
      unknown: COLUMNS.filter((one) => one.state === 'unknown').map((one) => one.name),
    },
    new_folders: NEW_FOLDERS,
    summary: {
      rows: 3, create: 2, update: upsert ? 1 : 0, unchanged: 0, conflict: 0, duplicate: upsert ? 0 : 1, invalid: 0,
      created: applied ? 2 : 0, updated: applied && upsert ? 1 : 0,
    },
    rows,
  }
}
