/**
 * TM-1 I5: importing a TestRail XML export. The answers are what the server gives for the export in
 * `backend/tests/fixtures/testrail/export.xml`, in a project with folders and requirement links: the rows are the
 * export's cases in the order of the file, the columns are TestRail's, with what each was read as.
 *
 * The project has one of the cases already, from an earlier import of the same suite, and it was edited in
 * TestRail since: only an update takes it.
 *
 * CONSUMERS: `tests/ci-e2e/test-management-import.spec.ts`, `tests/visual/prod-test-library.visual.spec.ts`.
 */
import { PROJECT_ID } from './fixtures'
import { importedCaseId } from './fixtures-test-library'

export const TESTRAIL_FILE = 'master.xml'
/** What the page sends: the fixture answers for the export, whatever the bytes. */
export const TESTRAIL_XML = '<?xml version="1.0" encoding="UTF-8"?>\n<suite>\n\t<id>S39</id>\n\t<name>Master</name>\n</suite>\n'
export const TESTRAIL_TEXT =
  'Each case of the TestRail export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.'
export const TESTRAIL_TEXT_UPSERT =
  'Each case of the TestRail export is one row, in the order of the file. A case that was imported before updates its test case, found by its TestRail ID, in the columns the file has. The rest of the test case stays.'
export const TESTRAIL_READ = 'Read: TestRail ID as External Ref, Section as Folder path, References as Requirements, Mission as Objective, Goals as Description'
export const TESTRAIL_NOT_IMPORTED = 'Columns not imported: Template, Assigned To, Estimate, Field: Automation Type'
export const TESTRAIL_FOLDERS =
  '5 new folders: Administration, Administration / Users & Roles, Administration / Users & Roles / Groups, Administration / Users & Roles / Permissions, Prerequisites'
export const CASE_DIFFERS =
  'This case was imported before, and its test case differs from the file. To update the test case, import with Update existing cases (--update on the command line).'
export const SHARED_CASE_ID = '3c4d5e6f-0000-4000-8000-000000000039'

const column = (name: string, reads_as: string | null) => ({ name, state: reads_as ? 'read' : 'unknown', reads_as })
const COLUMNS = [
  column('TestRail ID', 'External Ref'), column('Title', 'Title'), column('Section', 'Folder path'), column('Suite', 'Suite'),
  column('Template', null), column('Type', 'Type'), column('Priority', 'Priority'), column('Assigned To', null),
  column('Estimate', null), column('References', 'Requirements'), column('Mission', 'Objective'), column('Goals', 'Description'),
  column('Field: Automation Type', null),
]
const TARGETS = [
  'Title', 'Type', 'Priority', 'Severity', 'Feature Area', 'Objective', 'Preconditions', 'Steps', 'Expected Result', 'Automated',
  'Automation Status', 'Tags', 'Suite', 'Description', 'Test Data', 'Steps JSON', 'Parameters JSON', 'Owner', 'External Ref',
  'Requirements', 'Folder path',
]
const value = (name: string, text: string, rows: number, reads_as: string) => ({ column: name, value: text, rows, mapped: false, reads_as })
const VALUES = [
  value('Priority', 'Medium', 3, 'medium'), value('Priority', 'Low', 1, 'low'), value('Priority', 'Critical', 1, 'critical'),
  value('Priority', 'High', 1, 'high'), value('Type', 'Other', 2, 'other'), value('Type', 'Acceptance', 1, 'acceptance'),
  value('Type', 'Security', 1, 'security'), value('Type', 'Smoke & Sanity', 1, 'smoke and sanity'), value('Type', 'Compatibility', 1, 'compatibility'),
]
const NEW_FOLDERS = [
  'Administration', 'Administration/Users & Roles', 'Administration/Users & Roles/Groups', 'Administration/Users & Roles/Permissions',
  'Prerequisites',
]

/** The export's cases, in its order. The fourth is the one the project has. */
const TITLES = [
  'Sign in with an account from the company directory',
  'A new user gets the default role',
  'A viewer cannot change the margins of a shared document',
  'An editor can share a document with a group',
  'A group with no members is listed',
  'The installer checks the version of the database',
]
const HAS_A_CASE = 4

const change = (field: string, label: string, over: Record<string, unknown>) => ({
  field, label, before: null, after: null, steps: null, parameters: null, requirement_links: null, custom_fields: null,
  shared_steps: null, files: null, ...over,
})
/** What the update of the fourth case changes: it was made critical in TestRail, and linked to a second requirement. */
const SHARED_CHANGES = [
  change('priority', 'Priority', { before: 'high', after: 'critical' }),
  change('requirement_links', 'Requirements', { requirement_links: [{ requirement_key: 'DH-28', kind: 'added', before: null, after: 'verifies' }] }),
]

/** What the server answers for the export: its check, or (`applied`) its import. */
export function testrailAnswer(mode: 'create' | 'upsert', applied = false) {
  const rows = TITLES.map((title, index) => {
    const row = index + 1
    const known = row === HAS_A_CASE
    const update = known && mode === 'upsert'
    const differs = known && mode === 'create'
    const outcome = update ? (applied ? 'updated' : 'update') : differs ? 'duplicate' : applied ? 'created' : 'create'
    return {
      row, outcome, title, reasons: differs ? [CASE_DIFFERS] : [], warnings: [],
      duplicate_of: differs ? { case_id: SHARED_CASE_ID, title, row: null } : null,
      case_id: known && !differs ? SHARED_CASE_ID : applied && !known ? importedCaseId(row) : null,
      changed_fields: update ? SHARED_CHANGES.map((one) => one.field) : [],
      changes: update ? SHARED_CHANGES : null,
      new_status: null,
    }
  })
  const upsert = mode === 'upsert'
  return {
    project_id: PROJECT_ID, dry_run: !applied, file_name: TESTRAIL_FILE, format: 'xml', mode,
    mapping_report: { tool: 'TestRail', columns: COLUMNS, targets: TARGETS, values: VALUES },
    headers: {
      recognised: COLUMNS.filter((one) => one.reads_as).map((one) => one.name), ignored: [],
      unknown: COLUMNS.filter((one) => !one.reads_as).map((one) => one.name),
    },
    new_folders: NEW_FOLDERS,
    summary: {
      rows: 6, create: 5, update: upsert ? 1 : 0, unchanged: 0, conflict: 0, duplicate: upsert ? 0 : 1, invalid: 0,
      created: applied ? 5 : 0, updated: applied && upsert ? 1 : 0,
    },
    rows,
  }
}
