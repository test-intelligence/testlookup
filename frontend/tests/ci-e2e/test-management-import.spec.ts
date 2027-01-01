/**
 * W13 TCL-04 "import test cases from CSV or Excel, with a preview in the page" (`docs/deferred-scope-2026-10-13/work/
 * W13-contract.md` §2.5, §4.2), hermetic, 1440 × 900. The CSV is BUILT IN THE SPEC (`setInputFiles({ name, mimeType,
 * buffer })`, the `characterize-runs.spec.ts` precedent):
 *
 *  - as a TESTER: **Import** opens `Import test cases` IN the page's top slot (no overlay); choosing the file sends ONE
 *    multipart `POST /cases/import?project_id=<P>&dry_run=true` (the part `file`, the file's name); the preview
 *    `20 rows: 17 to create · 0 duplicates · 3 invalid`, the header report, the reasons; a formula title is shown as
 *    those characters (never a link); **Import 17 cases** sends the same file with `dry_run=false` → the result line,
 *    the toast, the cases roll AND the health re-read, a created row opens its case;
 *  - a refusal renders the server's sentence in the section (no toast);
 *  - a VIEWER has no Import;
 *  - TM-1 I1, as an ADMIN: "Update existing cases" and the status of the file each check the chosen file again; a row
 *    opens to the old and the new value of each field, a case that changed since is a conflict that says who changed
 *    it, and the button updates and adds;
 *  - TM-1 I3: a file the direct import finds too large is checked and imported in the background, with its progress; a
 *    check left behind comes back; TM-1 I7: a QA lead undoes an earlier import, and a refused undo says why;
 *  - TM-1 I4: a file with its own column names and priorities is mapped in the page, checked again and imported with
 *    that mapping; the mapping is saved for the project, used for the next file, changed and deleted;
 *  - TM-1 I6: a Gherkin feature file is shown as its scenarios with their lines, and imported; a FOLDER of feature
 *    files (a real folder on disk, chosen as a browser gives it) goes up as one `.zip` of its feature files only, each
 *    row says its file and line, "Update existing cases" updates the case of a scenario that was imported before;
 *    several feature files chosen together go the same way, and a mixed choice says why it does not;
 *  - TM-1 I5: a TestRail XML export is shown as its cases, with what TestRail's columns were read as and which were
 *    not imported; "Update existing cases" updates the case that an earlier import made, with no ID or Version help;
 *    an XML file that is no TestRail export says so in the section. A Zephyr Scale XML export is shown the same way,
 *    under its own name: its key finds a case again, and its word for a priority is said with what it was read as.
 *    Jira's export of Xray's tests is shown as Xray's, with the issues that are no tests counted as left out; its
 *    Jira key finds a case again. A qTest workbook, which is an Excel file like any other, is shown as qTest's once
 *    the check says so: each case with the sheet and row it starts on, and its qTest ID finds a case again.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `importWorld()` (`fixtures-test-library.ts`).
 */
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, opened, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { IMPORT_CONFLICT, importUpdateApplied, importUpdateDryRun } from '../visual/production/fixtures-audit-trail'
import {
  BIG_FILE, IMPORT_RUNNING, bigCheck, caseImportsWorld, earlierImports, importId, type CaseImportsWorldOptions,
} from '../visual/production/fixtures-case-imports'
import {
  CHECKOUT_CASE_ID, FEATURE, FEATURE_FILE, FEATURE_FILES, FEATURE_PATHS, FEATURE_TEXT, FEATURE_TEXT_UPSERT, FEATURES_FOLDER,
  FEATURES_ZIP, LOOSE_ZIP, NOT_READ, SAME_NAME, SCENARIO_DIFFERS, featureApplied, featureDryRun, featuresAnswer,
} from '../visual/production/fixtures-feature-import'
import { FULL_MAPPING, NO_TITLE, TOOL_FILE, importMappingWorld, savedMappingRow, toolCsv } from '../visual/production/fixtures-import-mapping'
import {
  CASE_DIFFERS, SHARED_CASE_ID, TESTRAIL_FILE, TESTRAIL_FOLDERS, TESTRAIL_NOT_IMPORTED, TESTRAIL_READ, TESTRAIL_TEXT, TESTRAIL_TEXT_UPSERT,
  TESTRAIL_XML, testrailAnswer,
} from '../visual/production/fixtures-testrail-import'
import {
  WRONG_PASSWORD_CASE_ID, ZEPHYR_CASE_DIFFERS, ZEPHYR_FILE, ZEPHYR_FOLDERS, ZEPHYR_LEFT_OUT, ZEPHYR_NOT_IMPORTED, ZEPHYR_PICTURE, ZEPHYR_READ,
  ZEPHYR_READ_VALUES, ZEPHYR_TEXT, ZEPHYR_TEXT_UPSERT, ZEPHYR_XML, zephyrAnswer,
} from '../visual/production/fixtures-zephyr-scale-import'
import {
  LATE_RETURN_CASE_ID, XRAY_FILE, XRAY_FOLDERS, XRAY_LEFT_OUT, XRAY_NO_STEP_TEXT, XRAY_NOT_IMPORTED, XRAY_PICTURE, XRAY_READ,
  XRAY_READ_VALUES, XRAY_SAME_CASE, XRAY_TEXT, XRAY_TEXT_UPSERT, XRAY_XML, xrayAnswer,
} from '../visual/production/fixtures-xray-import'
import {
  PAY_BY_CARD_CASE_ID, QTEST_BYTES, QTEST_FILE, QTEST_FOLDERS, QTEST_LEFT_OUT, QTEST_NO_STEP_TEXT, QTEST_NOT_IMPORTED, QTEST_PLACES,
  QTEST_READ, QTEST_READ_VALUES, QTEST_SAME_CASE, QTEST_TEXT, QTEST_TEXT_UPSERT, QTEST_TYPE, qtestAnswer,
} from '../visual/production/fixtures-qtest-import'
import {
  CASE_IMPORTS_API,
  CASES_API,
  FORMULA_TITLE,
  HEALTH_API,
  IMPORT_API,
  IMPORT_FILE_NAME,
  importCsv,
  importedCaseId,
  importTitle,
  importWorld,
  LIBRARY_TEXT,
  LIBRARY_USERS,
  NEW_CASE_VIEW_ID,
  SAVED_VIEWS_API,
  type ImportWorldOptions,
  type LibraryRole,
} from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test cases', level: 1 })
const importButton = (p: Page) => p.getByRole('button', { name: 'Import', exact: true })
const section = (p: Page) => opened(p, 'Import test cases')
const FILE = () => ({ name: IMPORT_FILE_NAME, mimeType: 'text/csv', buffer: Buffer.from(importCsv(), 'utf8') })

async function open(page: Page, role: LibraryRole = 'TESTER', options: ImportWorldOptions = {}) {
  const world = importWorld({ role, ...options })
  const opened_ = await openRollout(page, '/test-management', { handlers: world.handlers, ready: tmReady, user: LIBRARY_USERS[role] })
  await expect(page.locator('[data-primary] tbody tr[data-case-row]').first()).toBeVisible()
  return { world, ...opened_ }
}

const importPosts = (world: ReturnType<typeof importWorld>) => world.writes.filter((w) => w.line.startsWith(`POST ${IMPORT_API}`))

test('TCL-04 as a tester: the dry run on file choice, the preview, Import 17 cases → the result, the toast, the re-reads', async ({ page }) => {
  watchNativeDialogs(page)
  const { world, api, errors } = await open(page)
  await networkQuiet(page, api)
  await importButton(page).click()
  const form = section(page)
  await expect(form).toBeVisible()
  await expect(form.locator('#tm-import-title')).toHaveText('Import test cases')
  await expect(form).toContainText(LIBRARY_TEXT.importLimits)
  await expect(form.locator('[data-import-file]')).toHaveAttribute('accept', '.csv,.xlsx,.xml,.feature,.zip')
  await expectNoOverlay(page)
  expect(importPosts(world), 'opening the section sends nothing').toEqual([])

  await form.locator('[data-import-file]').setInputFiles(FILE())
  await expect(form.locator('[data-import-summary]')).toHaveText('20 rows: 17 to create · 0 duplicates · 3 invalid')
  await expect(form).toContainText('Ignored columns: Status, Version')
  await expect(form).toContainText('Unknown columns: Reviewer')
  await expect(form.locator('[data-import-row]')).toHaveCount(20)
  await expect(form.locator('[data-import-row="19"]')).toContainText(LIBRARY_TEXT.importRowTitle)
  await expect(form.locator('[data-import-row="3"]')).toContainText(LIBRARY_TEXT.importWarnStatus)
  const formulaCell = form.locator('[data-import-row="2"] td').nth(1)
  await expect(formulaCell).toHaveText(FORMULA_TITLE)
  await expect(formulaCell.locator('a')).toHaveCount(0)
  await networkQuiet(page, api)
  expect(importPosts(world)).toEqual([{
    line: `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=true`,
    body: { contentType: 'multipart/form-data', part: 'file', fileName: IMPORT_FILE_NAME, bytes: expect.any(Number) },
  }])

  await form.locator('[data-import-chip="invalid"]').click()
  await expect(form.locator('[data-import-row]')).toHaveCount(3)
  await form.locator('[data-import-chip="all"]').click()

  const rollBefore = requestsTo(api, CASES_API).length
  const healthBefore = requestsTo(api, HEALTH_API).length
  await form.getByRole('button', { name: 'Import 17 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('17 cases imported as Draft. 3 rows were not imported.')
  await expect(page.getByText('17 test cases imported', { exact: true })).toBeVisible()
  await networkQuiet(page, api)
  const posts = importPosts(world)
  expect(posts).toHaveLength(2)
  expect(posts[1].line).toBe(`POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=false`)
  expect(posts[1].body).toEqual(posts[0].body)
  expect(requestsTo(api, CASES_API).length, 'the cases roll is re-read').toBeGreaterThan(rollBefore)
  expect(requestsTo(api, HEALTH_API).length, 'the library health is re-read').toBeGreaterThan(healthBefore)

  await form.getByRole('button', { name: importTitle(4), exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(importedCaseId(4))
  assertHermetic(api, errors)
})

test('TCL-04 a refusal renders the server sentence in the section', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { refuse: { status: 400, detail: LIBRARY_TEXT.importNotAFile } })
  await importButton(page).click()
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles(FILE())
  await expect(form.getByRole('alert')).toHaveText(LIBRARY_TEXT.importNotAFile)
  await expect(form.getByRole('button', { name: /^Import \d/ })).toHaveCount(0)
  expect(importPosts(world)).toHaveLength(1)
  assertHermetic(api, errors)
})

test('TCL-04 a viewer has no Import', async ({ page }) => {
  const { api, errors } = await open(page, 'VIEWER')
  await networkQuiet(page, api)
  await expect(importButton(page)).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-1 I1 as an administrator: a file updates its cases, with the old and new values and the status it has', async ({ page }) => {
  const { world, api, errors } = await open(page, 'ADMIN', { dryRun: importUpdateDryRun(), apply: importUpdateApplied() })
  await importButton(page).click()
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles(FILE())
  await expect(form.locator('[data-import-row]')).toHaveCount(5)
  await form.getByRole('radio', { name: /^Update existing cases/ }).check()
  await expect(form.getByRole('checkbox', { name: /^Set the status from the file/ })).toBeEnabled()
  await form.getByRole('checkbox', { name: /^Set the status from the file/ }).check()
  await expect(form.locator('[data-import-summary]')).toHaveText('5 rows: 1 to create · 2 to update · 1 unchanged · 1 conflict · 0 duplicates · 0 invalid')
  const checks = `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=true`
  expect(importPosts(world).map((one) => one.line)).toEqual([checks, `${checks}&mode=upsert`, `${checks}&mode=upsert&apply_status=true`])

  const row = form.locator('[data-import-row="2"]')
  await row.locator('[data-import-changes-toggle]').click()
  await expect(row).toContainText('Pay with a saved card and its code')
  await expect(row).toContainText('The page asks for the security code')
  await expect(form.locator('[data-import-row="5"]')).toContainText(IMPORT_CONFLICT)

  await form.getByRole('button', { name: 'Update 2 and add 1 case', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('1 case imported. 2 cases updated. 1 row had no changes. 1 row was not applied.')
  await networkQuiet(page, api)
  const posts = importPosts(world)
  expect(posts).toHaveLength(4)
  expect(posts[3].line).toBe(`POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=false&mode=upsert&apply_status=true`)
  assertHermetic(api, errors)
})

test('TM-1 I6 a feature file is shown as its scenarios with their lines, and imported', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { dryRun: featureDryRun(), apply: featureApplied() })
  await importButton(page).click()
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles({ name: FEATURE_FILE, mimeType: 'text/plain', buffer: Buffer.from(FEATURE, 'utf8') })
  await expect(form.locator('[data-import-summary]')).toHaveText('5 scenarios: 3 to create · 1 duplicate · 1 invalid')
  await expect(form).toContainText(FEATURE_TEXT)
  await expect(form).toContainText('Not imported: Feature description, Comments')
  await expect(form.getByRole('columnheader', { name: 'Line', exact: true })).toBeVisible()
  await expect(form.locator('[data-import-row="17"]')).toContainText('Refuse an expired <card>')
  await expect(form.locator('[data-import-row="26"]')).toContainText('The scenario needs a name (3 to 500 characters).')
  await expect(form.locator('[data-import-row="30"]')).toContainText('Duplicate of line 9')
  await expect(form.getByRole('button', { name: 'Map columns and values' })).toHaveCount(0)
  await form.getByRole('button', { name: 'Import 3 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('3 cases imported as Draft. 2 scenarios were not imported.')
  await networkQuiet(page, api)
  expect(importPosts(world).map((one) => (one.body as { fileName: string }).fileName)).toEqual([FEATURE_FILE, FEATURE_FILE])
  await form.getByRole('button', { name: 'Pay by bank transfer', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(importedCaseId(13))
  assertHermetic(api, errors)
})

/** `FEATURE_FILES` as a folder on disk, for the browser to read as a chosen folder. */
function featuresFolder(): string {
  const folder = test.info().outputPath(FEATURES_FOLDER)
  for (const [path, text] of Object.entries(FEATURE_FILES)) {
    mkdirSync(dirname(join(folder, path)), { recursive: true })
    writeFileSync(join(folder, path), text, 'utf8')
  }
  return folder
}

const uploads = (world: ReturnType<typeof importWorld>) =>
  importPosts(world).map((one) => one.body as { fileName: string; zipped?: string[] })

test('TM-1 I6 a folder of feature files is imported in one go, and updates the cases it made before', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { answer: (mode, applied) => featuresAnswer(mode, applied) })
  await importButton(page).click()
  const form = section(page)
  await expect(form.getByRole('button', { name: 'Choose a folder', exact: true })).toBeVisible()
  await form.locator('[data-import-folder-input]').setInputFiles(featuresFolder())
  await expect(form.locator('[data-import-summary]')).toHaveText('7 rows: 4 to create · 1 duplicate · 2 invalid')
  await expect(form.locator('[data-import-packed]')).toHaveText(`3 feature files from the folder ${FEATURES_FOLDER}`)
  // The feature files of the folder and no other file, under their paths in it.
  expect(uploads(world)).toEqual([expect.objectContaining({ fileName: FEATURES_ZIP, zipped: FEATURE_PATHS })])
  await expect(form).toContainText(FEATURE_TEXT)
  await expect(form).toContainText('Not imported: Feature description, Comments, 2 other files')
  await expect(form.getByRole('columnheader', { name: 'Row', exact: true })).toBeVisible()
  await expect(form.locator('[data-import-row="1"] [data-import-source]')).toHaveText('login.feature, line 3')
  await expect(form.locator('[data-import-row="2"]')).toContainText(SCENARIO_DIFFERS)
  await expect(form.locator('[data-import-row="6"]')).toContainText(SAME_NAME)
  await expect(form.locator('[data-import-row="7"] [data-import-source]')).toHaveText('shop/returns.feature')
  await expect(form.locator('[data-import-row="7"]')).toContainText(NOT_READ)

  await form.getByRole('radio', { name: /^Update existing cases/ }).check()
  await expect(form.locator('[data-import-summary]')).toHaveText('7 rows: 4 to create · 1 to update · 0 unchanged · 0 conflicts · 0 duplicates · 2 invalid')
  await expect(form).toContainText(FEATURE_TEXT_UPSERT)
  await expect(form.locator('[data-import-upsert-help]')).toHaveCount(0)
  const changed = form.locator('[data-import-row="2"]')
  await expect(changed.locator('[data-import-source]')).toHaveText('shop/checkout.feature, line 9')
  await changed.locator('[data-import-changes-toggle]').click()
  await expect(changed).toContainText('When I pay with the saved card')

  await form.getByRole('button', { name: 'Update 1 and add 4 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('4 cases imported as Draft. 1 case updated. 2 rows were not applied.')
  await networkQuiet(page, api)
  const checks = `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=true`
  expect(importPosts(world).map((one) => one.line)).toEqual([
    checks, `${checks}&mode=upsert`, `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=false&mode=upsert`,
  ])
  // The same packed folder each time: nothing is read from the disk again.
  expect(uploads(world).map((one) => [one.fileName, one.zipped])).toEqual(Array(3).fill([FEATURES_ZIP, FEATURE_PATHS]))
  await form.getByRole('button', { name: 'Pay with a saved card', exact: true }).first().click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(CHECKOUT_CASE_ID)
  assertHermetic(api, errors)
})

test('TM-1 I6 several feature files chosen together go as one file; a mixed choice says why it does not', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { answer: (mode, applied) => featuresAnswer(mode, applied, LOOSE_ZIP) })
  await importButton(page).click()
  const form = section(page)
  const feature = (path: string) => ({ name: path.split('/').pop() as string, mimeType: 'text/plain', buffer: Buffer.from(FEATURE_FILES[path], 'utf8') })
  await form.locator('[data-import-file]').setInputFiles([feature('login.feature'), FILE()])
  await expect(form).toContainText('Choose one CSV, Excel, XML or .zip file, or feature files only.')
  expect(importPosts(world), 'a mixed choice sends nothing').toEqual([])

  await form.locator('[data-import-file]').setInputFiles(FEATURE_PATHS.map(feature))
  await expect(form.locator('[data-import-summary]')).toHaveText('7 rows: 4 to create · 1 duplicate · 2 invalid')
  await expect(form).not.toContainText('Choose one CSV, Excel, XML or .zip file, or feature files only.')
  await expect(form.locator('[data-import-packed]')).toHaveText('3 feature files')
  // Chosen one by one, the files have no folder: each is under its own name.
  expect(uploads(world)).toEqual([expect.objectContaining({ fileName: LOOSE_ZIP, zipped: ['checkout.feature', 'login.feature', 'returns.feature'] })])
  await form.getByRole('button', { name: 'Import 4 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('4 cases imported as Draft. 3 rows were not imported.')
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

async function openImports(page: Page, options: CaseImportsWorldOptions = {}) {
  const world = caseImportsWorld(options)
  const rollout = await openRollout(page, '/test-management', { handlers: world.handlers, ready: tmReady, user: LIBRARY_USERS[options.role ?? 'TESTER'] })
  await expect(page.locator('[data-primary] tbody tr[data-case-row]').first()).toBeVisible()
  await importButton(page).click()
  return { world, ...rollout }
}

const TESTRAIL_UPLOAD = () => ({ name: TESTRAIL_FILE, mimeType: 'text/xml', buffer: Buffer.from(TESTRAIL_XML, 'utf8') })

test('TM-1 I5 a TestRail export is shown as its cases with what its columns were read as, and updates the case it made before', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { answer: (mode, applied) => testrailAnswer(mode, applied) })
  await importButton(page).click()
  const form = section(page)
  await expect(form.locator('[data-import-file]')).toHaveAttribute('accept', '.csv,.xlsx,.xml,.feature,.zip')
  await form.locator('[data-import-file]').setInputFiles(TESTRAIL_UPLOAD())
  await expect(form.locator('[data-import-summary]')).toHaveText('6 rows: 5 to create · 1 duplicate · 0 invalid')
  await expect(form.locator('[data-import-headers] p')).toHaveText([TESTRAIL_TEXT, TESTRAIL_READ, TESTRAIL_NOT_IMPORTED])
  await expect(form.locator('[data-import-folders]')).toHaveText(TESTRAIL_FOLDERS)
  await expect(form.getByRole('columnheader', { name: 'Row', exact: true })).toBeVisible()
  await expect(form.locator('[data-import-row="4"]')).toContainText(CASE_DIFFERS)
  // Its columns are mapped like a spreadsheet's: the step lists TestRail's own.
  await form.getByRole('button', { name: 'Map columns and values' }).click()
  await expect(form.getByLabel('Import the column Assigned To as')).toBeVisible()
  await form.locator('[data-import-mapping]').getByRole('button', { name: 'Hide', exact: true }).click()

  await form.getByRole('radio', { name: /^Update existing cases/ }).check()
  await expect(form.locator('[data-import-summary]')).toHaveText('6 rows: 5 to create · 1 to update · 0 unchanged · 0 conflicts · 0 duplicates · 0 invalid')
  await expect(form.locator('[data-import-headers] p')).toHaveText([TESTRAIL_TEXT_UPSERT, TESTRAIL_READ, TESTRAIL_NOT_IMPORTED])
  await expect(form.locator('[data-import-upsert-help]')).toHaveCount(0)
  const changed = form.locator('[data-import-row="4"]')
  await changed.locator('[data-import-changes-toggle]').click()
  await expect(changed).toContainText('DH-28')

  await form.getByRole('button', { name: 'Update 1 and add 5 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('5 cases imported as Draft. 1 case updated.')
  await expect(form.locator('[data-import-headers] p')).toHaveText([TESTRAIL_NOT_IMPORTED])
  await networkQuiet(page, api)
  const checks = `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=true`
  expect(importPosts(world).map((one) => one.line)).toEqual([
    checks, `${checks}&mode=upsert`, `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=false&mode=upsert`,
  ])
  expect(importPosts(world).map((one) => (one.body as { fileName: string }).fileName)).toEqual(Array(3).fill(TESTRAIL_FILE))
  await form.getByRole('button', { name: 'An editor can share a document with a group', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(SHARED_CASE_ID)
  assertHermetic(api, errors)
})

test('TM-1 I5 a Zephyr Scale export is shown under its own name, with its word for a priority, and updates the case it made before', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { answer: (mode, applied) => zephyrAnswer(mode, applied) })
  await importButton(page).click()
  const form = section(page)
  await expect(form).toContainText('CSV (UTF-8), Excel (a qTest export too) or an XML export of TestRail, Zephyr Scale or Xray, up to 50 MB and 50,000 rows')
  await form.locator('[data-import-file]').setInputFiles({ name: ZEPHYR_FILE, mimeType: 'text/xml', buffer: Buffer.from(ZEPHYR_XML, 'utf8') })
  await expect(form.locator('[data-import-summary]')).toHaveText('4 rows: 3 to create · 1 duplicate · 0 invalid')
  await expect(form.locator('[data-import-headers] p')).toHaveText([ZEPHYR_TEXT, ZEPHYR_READ, ZEPHYR_READ_VALUES, ZEPHYR_LEFT_OUT, ZEPHYR_NOT_IMPORTED])
  await expect(form.locator('[data-import-folders]')).toHaveText(ZEPHYR_FOLDERS)
  await expect(form.locator('[data-import-row="1"]')).toContainText(ZEPHYR_PICTURE)
  await expect(form.locator('[data-import-row="3"]')).toContainText(ZEPHYR_CASE_DIFFERS)
  // Normal is Zephyr Scale's word: the step shows what it is read as, and anybody can say otherwise.
  await form.getByRole('button', { name: 'Map columns and values' }).click()
  await expect(form.getByLabel('Import the column Owner (Zephyr Scale) as')).toBeVisible()
  await form.getByRole('button', { name: 'Show all columns and values', exact: true }).click()
  await expect(form.getByLabel('Import the priority Normal as').locator('option:checked')).toHaveText('Medium')
  await form.locator('[data-import-mapping]').getByRole('button', { name: 'Hide', exact: true }).click()

  await form.getByRole('radio', { name: /^Update existing cases/ }).check()
  await expect(form.locator('[data-import-summary]')).toHaveText('4 rows: 3 to create · 1 to update · 0 unchanged · 0 conflicts · 0 duplicates · 0 invalid')
  await expect(form.locator('[data-import-headers] p').first()).toHaveText(ZEPHYR_TEXT_UPSERT)
  await expect(form.locator('[data-import-upsert-help]')).toHaveCount(0)

  await form.getByRole('button', { name: 'Update 1 and add 3 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('3 cases imported as Draft. 1 case updated.')
  await expect(form.locator('[data-import-headers] p')).toHaveText([ZEPHYR_LEFT_OUT, ZEPHYR_NOT_IMPORTED])
  await networkQuiet(page, api)
  expect(importPosts(world).map((one) => (one.body as { fileName: string }).fileName)).toEqual(Array(3).fill(ZEPHYR_FILE))
  await form.getByRole('button', { name: 'Sign in with a wrong password', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(WRONG_PASSWORD_CASE_ID)
  assertHermetic(api, errors)
})

test("TM-1 I5 Jira's export of Xray's tests is shown as Xray's, with the other issues left out, and updates the case it made before", async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { answer: (mode, applied) => xrayAnswer(mode, applied) })
  await importButton(page).click()
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles({ name: XRAY_FILE, mimeType: 'text/xml', buffer: Buffer.from(XRAY_XML, 'utf8') })
  await expect(form.locator('[data-import-summary]')).toHaveText('3 rows: 2 to create · 1 duplicate · 0 invalid')
  // The story, the precondition and the test set of the search are counted in the line of what was not imported.
  await expect(form.locator('[data-import-headers] p')).toHaveText([XRAY_TEXT, XRAY_READ, XRAY_READ_VALUES, XRAY_LEFT_OUT, XRAY_NOT_IMPORTED])
  await expect(form.locator('[data-import-folders]')).toHaveText(XRAY_FOLDERS)
  await expect(form.locator('[data-import-row="2"]')).toContainText(XRAY_SAME_CASE)
  await expect(form.locator('[data-import-row="3"]')).toContainText(XRAY_PICTURE)
  await expect(form.locator('[data-import-row="3"]')).toContainText(XRAY_NO_STEP_TEXT)
  // A test has no line in the file to show: only a row of a workbook or of several feature files has a place.
  await expect(form.locator('[data-import-source]')).toHaveCount(0)
  // Highest is Jira's word: the step shows what it is read as, and the assignee can be made the owner.
  await form.getByRole('button', { name: 'Map columns and values' }).click()
  await expect(form.getByLabel('Import the column Assignee as')).toBeVisible()
  await form.getByRole('button', { name: 'Show all columns and values', exact: true }).click()
  await expect(form.getByLabel('Import the priority Highest as').locator('option:checked')).toHaveText('Critical')
  await form.locator('[data-import-mapping]').getByRole('button', { name: 'Hide', exact: true }).click()

  await form.getByRole('radio', { name: /^Update existing cases/ }).check()
  await expect(form.locator('[data-import-summary]')).toHaveText('3 rows: 2 to create · 1 to update · 0 unchanged · 0 conflicts · 0 duplicates · 0 invalid')
  await expect(form.locator('[data-import-headers] p').first()).toHaveText(XRAY_TEXT_UPSERT)
  await expect(form.locator('[data-import-upsert-help]')).toHaveCount(0)
  await expect(form.locator('[data-import-row="2"]')).toContainText("Status 'Done' is not applied: the case keeps the status it has.")

  await form.getByRole('button', { name: 'Update 1 and add 2 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('2 cases imported as Draft. 1 case updated.')
  await expect(form.locator('[data-import-headers] p')).toHaveText([XRAY_LEFT_OUT, XRAY_NOT_IMPORTED])
  await networkQuiet(page, api)
  expect(importPosts(world).map((one) => (one.body as { fileName: string }).fileName)).toEqual(Array(3).fill(XRAY_FILE))
  await form.getByRole('button', { name: 'A return after 30 days is refused', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(LATE_RETURN_CASE_ID)
  assertHermetic(api, errors)
})

test('TM-1 I5 a qTest workbook is shown as qTest\'s once it is checked, each case with its sheet and row, and updates the cases it made before', async ({ page }) => {
  const { world, api, errors } = await open(page, 'TESTER', { answer: (mode, applied) => qtestAnswer(mode, applied) })
  await importButton(page).click()
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles({ name: QTEST_FILE, mimeType: QTEST_TYPE, buffer: Buffer.from(QTEST_BYTES, 'latin1') })
  await expect(form.locator('[data-import-summary]')).toHaveText('4 rows: 2 to create · 2 duplicates · 0 invalid')
  await expect(form.locator('[data-import-headers] p')).toHaveText([QTEST_TEXT, QTEST_READ, QTEST_READ_VALUES, QTEST_LEFT_OUT, QTEST_NOT_IMPORTED])
  await expect(form.locator('[data-import-folders]')).toHaveText(QTEST_FOLDERS)
  // A case is several rows of a sheet: each row of the check says where its case starts.
  await expect(form.locator('[data-import-source]')).toHaveText(QTEST_PLACES)
  await expect(form.locator('[data-import-row="1"]')).toContainText(QTEST_NO_STEP_TEXT)
  await expect(form.locator('[data-import-row="3"]')).toContainText(QTEST_SAME_CASE)
  await form.getByRole('button', { name: 'Map columns and values' }).click()
  await expect(form.getByLabel('Import the column Assigned To as')).toBeVisible()
  await form.getByRole('button', { name: 'Show all columns and values', exact: true }).click()
  await expect(form.getByLabel('Import the priority Urgent as').locator('option:checked')).toHaveText('Critical')
  await expect(form.getByLabel('Import the priority Undecided as').locator('option:checked')).toHaveText('Medium')
  await form.locator('[data-import-mapping]').getByRole('button', { name: 'Hide', exact: true }).click()

  // The file needs no ID or Version column: the help for a spreadsheet is not shown for it.
  await form.getByRole('radio', { name: /^Update existing cases/ }).check()
  await expect(form.locator('[data-import-summary]')).toHaveText('4 rows: 2 to create · 1 to update · 1 unchanged · 0 conflicts · 0 duplicates · 0 invalid')
  await expect(form.locator('[data-import-headers] p').first()).toHaveText(QTEST_TEXT_UPSERT)
  await expect(form.locator('[data-import-upsert-help]')).toHaveCount(0)
  await expect(form.locator('[data-import-source]')).toHaveText(QTEST_PLACES)

  await form.getByRole('button', { name: 'Update 1 and add 2 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('2 cases imported as Draft. 1 case updated. 1 row had no changes.')
  await expect(form.locator('[data-import-headers] p')).toHaveText([QTEST_LEFT_OUT, QTEST_NOT_IMPORTED])
  await networkQuiet(page, api)
  expect(importPosts(world).map((one) => (one.body as { fileName: string }).fileName)).toEqual(Array(3).fill(QTEST_FILE))
  await form.getByRole('button', { name: 'Pay by card', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('case')).toBe(PAY_BY_CARD_CASE_ID)
  assertHermetic(api, errors)
})

test('TM-1 I5 an XML file that is no export the import reads says so in the section', async ({ page }) => {
  const sentence = "This XML file is not an export of test cases that the import reads. Of XML files, it reads the ones that Export to XML writes in TestRail and in Zephyr Scale, and the one that Jira's XML export writes of Xray's tests."
  const { api, errors } = await open(page, 'TESTER', { refuse: { status: 422, detail: sentence } })
  await importButton(page).click()
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles({ name: 'junit.xml', mimeType: 'text/xml', buffer: Buffer.from('<testsuites/>', 'utf8') })
  await expect(form.locator('[data-import-error]')).toHaveText(sentence)
  await expect(form.getByRole('button', { name: /^Import \d/ })).toHaveCount(0)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-1 I3 a large file is checked and imported in the background, with its progress', async ({ page }) => {
  const { world, api, errors } = await openImports(page)
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles({ ...FILE(), name: BIG_FILE })
  await expect(form.getByText('Checking the file: 6,000 rows checked')).toBeVisible()
  await expect(form).toContainText('You can leave this page')
  await expect(form.getByRole('alert')).toHaveCount(0)
  await expect(form.locator('[data-import-summary]')).toHaveText('12,000 rows: 11,990 to create · 0 duplicates · 10 invalid')
  await expect(form.locator('[data-import-chip="invalid"]')).toHaveText('Invalid 10')
  await expect(form.locator('[data-import-row]')).toHaveCount(100)
  await form.locator('[data-import-chip="invalid"]').click()
  await expect(form.locator('[data-import-row]')).toHaveCount(4)

  const rollBefore = requestsTo(api, CASES_API).length
  await form.getByRole('button', { name: 'Import 11,990 cases', exact: true }).click()
  await expect(form.getByText('Importing: 6,000 of 12,000 rows')).toBeVisible()
  await expect(form.locator('[data-import-summary]')).toHaveText('11,990 cases imported as Draft. 10 rows were not imported.')
  await expect(page.getByText('11,990 test cases imported', { exact: true })).toBeVisible()
  await expect(form.locator(`[data-import-item="${importId(1)}"] [data-import-result]`)).toHaveText('11,990 added · 10 not imported')
  await networkQuiet(page, api)
  expect(requestsTo(api, CASES_API).length, 'the cases roll is re-read').toBeGreaterThan(rollBefore)
  expect(world.writes.map((one) => one.line)).toEqual([
    `POST ${IMPORT_API}?project_id=${PROJECT_ID}&dry_run=true`,
    `POST ${CASE_IMPORTS_API}?project_id=${PROJECT_ID}&mode=create`,
    `POST ${CASE_IMPORTS_API}/${importId(1)}/apply`,
  ])
  expect(world.writes[1].body).toEqual({ fileName: BIG_FILE })
  assertHermetic(api, errors)
})

test('TM-1 I3 a check that was left behind is there on return, and can be discarded', async ({ page }) => {
  const { world, api, errors } = await openImports(page, { check: bigCheck() })
  const form = section(page)
  await expect(form.getByRole('button', { name: 'Import 11,990 cases', exact: true })).toBeEnabled()
  await expect(form).toContainText(BIG_FILE)
  await form.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveCount(0)
  await networkQuiet(page, api)
  expect(world.writes.map((one) => one.line)).toEqual([`POST ${CASE_IMPORTS_API}/${importId(1)}/cancel`])
  assertHermetic(api, errors)
})

test('TM-1 I7 a QA lead undoes an earlier import; one that set statuses is an administrator\'s', async ({ page }) => {
  const [withUpdates, , , cancelled, withStatus] = earlierImports()
  const { world, api, errors } = await openImports(page, { role: 'QA_LEAD', items: [withUpdates, cancelled, withStatus] })
  const form = section(page)
  const item = (n: number) => form.locator(`[data-import-item="${importId(n)}"]`)
  await expect(item(1).locator('[data-import-result]')).toHaveText('17 added · 2 updated · 1 unchanged · 10 not imported')
  await expect(item(4)).toContainText('The import was cancelled. The 4,000 test cases already imported stay as they are.')
  await expect(item(5)).toContainText('Only an administrator can undo it')
  await expect(item(5).getByRole('button', { name: 'Undo', exact: true })).toHaveCount(0)

  const download = page.waitForEvent('download')
  await item(1).getByRole('button', { name: 'Report', exact: true }).click()
  expect((await download).suggestedFilename()).toBe('import-report-checkout-cases.csv')

  await item(1).getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(item(1)).toContainText('The 17 test cases it added are deprecated. The 2 test cases it updated go back to the earlier version.')
  expect(world.writes, 'the question sends nothing').toEqual([])
  const rollBefore = requestsTo(api, CASES_API).length
  await item(1).getByRole('button', { name: 'Undo the import', exact: true }).click()
  await expect(item(1).getByText('Undoing: 10 of 19 test cases')).toBeVisible()
  await expect(item(1).locator('[data-import-undone]')).toContainText('by Lena Lead: 17 deprecated, 1 restored, 1 left as it is')
  await expect(item(1).getByRole('button', { name: 'Undo', exact: true })).toHaveCount(0)
  await networkQuiet(page, api)
  expect(world.writes.map((one) => one.line)).toEqual([`POST ${CASE_IMPORTS_API}/${importId(1)}/undo`])
  expect(requestsTo(api, CASES_API).length, 'the cases roll is re-read').toBeGreaterThan(rollBefore)
  assertHermetic(api, errors)
})

test('TM-1 I7 a refused undo says why at its import', async ({ page }) => {
  const { api, errors } = await openImports(page, { role: 'QA_LEAD', items: [earlierImports()[0]], refuseUndo: IMPORT_RUNNING })
  const item = section(page).locator(`[data-import-item="${importId(1)}"]`)
  await item.getByRole('button', { name: 'Undo', exact: true }).click()
  await item.getByRole('button', { name: 'Undo the import', exact: true }).click()
  await expect(item.getByRole('alert')).toHaveText(IMPORT_RUNNING)
  await expect(item.getByRole('button', { name: 'Undo', exact: true })).toBeEnabled()
  assertHermetic(api, errors)
})

const TOOL = (name = TOOL_FILE) => ({ name, mimeType: 'text/csv', buffer: Buffer.from(toolCsv(), 'utf8') })

async function openMapping(page: Page, options: Parameters<typeof importMappingWorld>[0] = {}) {
  const world = importMappingWorld(options)
  const rollout = await openRollout(page, '/test-management', { handlers: world.handlers, ready: tmReady, user: world.user })
  await expect(page.locator('[data-primary] tbody tr[data-case-row]').first()).toBeVisible()
  await importButton(page).click()
  return { world, ...rollout }
}

test('TM-1 I4 a file with its own columns and words is mapped in the page, checked again, and imported with that mapping', async ({ page }) => {
  const { world, api, errors } = await openMapping(page)
  const form = section(page)
  await form.locator('[data-import-file]').setInputFiles(TOOL())
  await expect(form.getByRole('alert')).toHaveText(NO_TITLE)
  const step = form.getByRole('region', { name: 'Map columns and values' })
  await expect(step).toContainText('Choose the column that holds the titles: a case needs one.')
  await expect(step.locator('[data-import-column]')).toHaveCount(4)
  const again = step.getByRole('button', { name: 'Check the file again', exact: true })
  await expect(again).toBeDisabled()
  await step.getByLabel('Import the column Case name as').selectOption('Title')
  await step.getByLabel('Import the column Importance as').selectOption('Priority')
  await step.getByLabel('Import the column Kind as').selectOption('Type')
  await step.getByLabel('Import the column Reviewer as').selectOption('')
  await expect(step).toContainText('The mapping changed. Check the file again before you import it.')
  await again.click()

  await expect(form.locator('[data-import-summary]')).toHaveText('5 rows: 2 to create · 0 duplicates · 3 invalid')
  await expect(form.getByRole('alert')).toHaveCount(0)
  await expect(form).toContainText('Mapped columns: Case name as Title, Importance as Priority, Kind as Type')
  await expect(step.locator('[data-import-value]')).toHaveCount(2)
  await expect(step.locator('[data-import-value="Priority:Must have"]')).toContainText('2')
  await step.getByLabel('Import the priority Must have as').selectOption('critical')
  await step.getByLabel('Import the priority Nice to have as').selectOption('low')
  await expect(form.getByRole('button', { name: 'Import 2 cases', exact: true })).toBeDisabled()
  await again.click()
  await expect(form.locator('[data-import-summary]')).toHaveText('5 rows: 5 to create · 0 duplicates · 0 invalid')
  await expect(form).toContainText('Mapped values: Must have as Critical, Nice to have as Low')

  await form.getByRole('button', { name: 'Import 5 cases', exact: true }).click()
  await expect(form.locator('[data-import-summary]')).toHaveText('5 cases imported as Draft.')
  await expect(step).toHaveCount(0)
  await networkQuiet(page, api)
  const columns = { 'Case name': 'Title', Importance: 'Priority', Kind: 'Type' }
  const whole = { columns, values: FULL_MAPPING.values }
  expect(world.sent).toEqual([
    { dry: true, mapping: null }, { dry: true, mapping: { columns, values: {} } }, { dry: true, mapping: whole }, { dry: false, mapping: whole },
  ])
  assertHermetic(api, errors)
})

test('TM-1 I4 a mapping is saved for the project, used for the next file, changed and deleted', async ({ page }) => {
  const someone = savedMappingRow(3, 'Spreadsheet of the payments team', { columns: { Name: 'Title' }, values: {} }, { user_id: LIBRARY_USERS.QA_LEAD.id })
  const { world, api, errors } = await openMapping(page, { saved: [someone] })
  const form = section(page)
  const step = form.getByRole('region', { name: 'Map columns and values' })
  const saved = form.getByLabel('Saved mapping', { exact: true })
  await expect(saved.locator('option')).toHaveText(['None', 'Spreadsheet of the payments team'])
  await form.locator('[data-import-file]').setInputFiles(TOOL())
  await step.getByLabel('Import the column Case name as').selectOption('Title')
  await step.getByRole('button', { name: 'Save this mapping', exact: true }).click()
  await step.getByLabel('Name', { exact: true }).fill('Old tool')
  await step.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved the mapping “Old tool”', { exact: true })).toBeVisible()
  await expect(saved.locator('option:checked')).toHaveText('Old tool')

  await form.locator('[data-import-file]').setInputFiles(TOOL('next-month.csv'))
  await expect(form.locator('[data-import-summary]')).toHaveText('5 rows: 5 to create · 0 duplicates · 0 invalid')
  await form.getByRole('button', { name: 'Map columns and values', exact: true }).click()
  await step.getByLabel('Import the column Kind as').selectOption('Type')
  await step.getByRole('button', { name: 'Update “Old tool”', exact: true }).click()
  await expect(page.getByText('Updated the mapping “Old tool”', { exact: true })).toBeVisible()
  await step.getByRole('button', { name: 'Delete “Old tool”', exact: true }).click()
  await expect(step).toContainText('Delete the mapping “Old tool” for the whole project?')
  await step.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(saved.locator('option')).toHaveText(['None', 'Spreadsheet of the payments team'])
  await networkQuiet(page, api)
  const first = { columns: { 'Case name': 'Title' }, values: {} }
  expect(world.sent).toEqual([{ dry: true, mapping: null }, { dry: true, mapping: first }])
  const row = `${SAVED_VIEWS_API}/${NEW_CASE_VIEW_ID}`
  expect(world.writes).toEqual([
    { line: `POST ${SAVED_VIEWS_API}`, body: { project_id: PROJECT_ID, name: 'Old tool', page: 'test_management', filters: { kind: 'case_import_mapping', ...first }, is_shared: true } },
    { line: `PATCH ${row}`, body: { filters: { kind: 'case_import_mapping', columns: { 'Case name': 'Title', Kind: 'Type' }, values: {} } } },
    { line: `DELETE ${row}`, body: null },
  ])
  assertHermetic(api, errors)
})
