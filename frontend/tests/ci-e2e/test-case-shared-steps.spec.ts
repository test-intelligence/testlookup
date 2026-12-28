/**
 * TM-6 L2 "shared steps" and L4 "files on a test case", hermetic, 1440 × 900:
 *
 *  - Off for the project: no entry under More, no list under the steps, no files, and nothing is asked; a link to the
 *    section says that they are off.
 *  - The section: the shared steps by name, one of them with its test cases and versions. New steps are a new version
 *    that changes no test case; the test cases at an older one are updated together, and one that is refused is named
 *    with its reason. Deleting shared steps that are used keeps the steps in the test cases.
 *  - A test case shows shared steps under their name. In its form they read as they are, move and go as one, are updated,
 *    and can become the test case's own; New Test Case adds them from a list.
 *  - Files go on with the form: one that is refused is named, what is chosen is sent at once and saved with the case.
 *  - A tester updates test cases and changes no shared steps; a viewer reads.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `sharedStepsWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, opened, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, expectNoHorizontalOverflow, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import {
  CASE_FILE, CASE_FILES_API, malwareInFile, NAME_TAKEN, NEW_CASE, REFUSED, SHARED, SHARED_API, sharedStepsWorld, type SharedStepsOptions,
} from '../visual/production/fixtures-shared-steps'
import { CASES_API, LIBRARY_USERS, tmCaseId, tmCaseTitle } from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_case_shared_steps: true, test_case_files: true }
const TAB = '/test-management?tab=shared-steps'
const heading = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const pane = (page: Page) => page.locator('[data-case-panel]')
const caseRow = (page: Page, n: number) => page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(n)}"]:not([data-in-page-row])`)
const sharedRow = (page: Page, id: string) => page.locator(`[data-shared-row="${id}"]`)
const usedBy = (page: Page, n: number) => page.locator(`[data-shared-case="${tmCaseId(n)}"]`)
const upload = (name: string) => ({ name, mimeType: 'text/plain', buffer: Buffer.from('4111,Visa') })

async function open(page: Page, path: string, options: SharedStepsOptions = {}, flags: Record<string, boolean> = ON) {
  watchNativeDialogs(page)
  const world = sharedStepsWorld(options)
  const result = await openRollout(page, path, { handlers: world.handlers, ready: heading, user: LIBRARY_USERS[options.role ?? 'QA_LEAD'], flags })
  return { world, ...result }
}

test('TM-6 shared steps and files off for the project: nothing of them is shown or asked', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management', {}, { test_case_lifecycle_v2: true })
  await page.getByRole('tab', { name: /^More/ }).click()
  await expect(page.getByRole('menuitem', { name: 'Strategy' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Shared steps' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'New test case from catalog toolbar' }).click()
  const form = opened(page, 'New Test Case')
  await expect(form.getByRole('button', { name: 'Add Step' })).toBeVisible()
  await expect(form.getByLabel('Add shared steps')).toHaveCount(0)
  await expect(form.getByRole('button', { name: 'Attach files' })).toHaveCount(0)
  await page.goto(TAB)
  await expect(page.getByText('Shared steps are off')).toBeVisible()
  await networkQuiet(page, api)
  expect(requestsTo(api, new RegExp(`${SHARED_API}|${CASE_FILES_API}`))).toEqual([])
  assertHermetic(api, errors)
})

test('TM-6 shared steps are added, changed as a new version, and the test cases updated', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management')
  await page.getByRole('tab', { name: /^More/ }).click()
  await page.getByRole('menuitem', { name: 'Shared steps' }).click()
  await expect(page.locator('[data-shared-row]')).toHaveCount(3)
  await expect(sharedRow(page, SHARED.signIn)).toContainText('4 (2 to update)')
  await expectNoHorizontalOverflow(page, 'the shared steps')

  await page.getByRole('button', { name: 'New shared steps' }).click()
  const added = opened(page, 'New shared steps')
  await added.getByLabel('Name *').fill('Sign out')
  await added.getByLabel('Step 1 action').fill('Press Sign out')
  await added.getByRole('button', { name: 'Add shared steps' }).click()
  await expect(added.getByRole('alert')).toHaveText(NAME_TAKEN)
  await added.getByLabel('Name *').fill('Empty the cart')
  await added.getByRole('button', { name: 'Add shared steps' }).click()
  await expect(page.locator(`[data-shared-steps-detail="${SHARED.added}"]`)).toContainText('No test case uses them yet.')
  await page.getByRole('button', { name: 'All shared steps' }).click()

  await sharedRow(page, SHARED.signIn).click()
  await expect(page).toHaveURL(new RegExp(`shared=${SHARED.signIn}`))
  await expect(page.locator('[data-shared-case]')).toHaveCount(4)
  await page.locator('[data-shared-version="1"]').getByRole('button', { name: 'v1' }).click()
  await expect(page.getByText('Sign in as a customer')).toBeVisible()

  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  const form = opened(page, 'Edit Sign in')
  await expect(form.getByText('Saving makes version')).toHaveCount(0)
  await form.getByRole('button', { name: 'Remove step 4' }).click()
  await expect(form).toContainText('Saving makes version 4. 4 test cases keep their steps until you update them.')
  await form.getByLabel('What changed (optional)').fill('No code any more')
  await form.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('4 test cases have an older version.')).toBeVisible()

  await usedBy(page, 4).getByRole('checkbox').uncheck()
  await page.getByRole('button', { name: 'Update 3 test cases to version 4' }).click()
  await expect(page.locator('[data-shared-not-updated]')).toContainText(`${tmCaseTitle(REFUSED.n)}: ${REFUSED.reason}`)
  await expect(usedBy(page, 0)).toContainText('Version 4')
  await expect(usedBy(page, 4)).toContainText('Version 3')
  await expect(page.getByText('2 test cases have an older version.')).toBeVisible()

  const bodies = world.writes.map((one) => one.body as Record<string, unknown>)
  expect(world.writes.map((one) => one.path)).toEqual([
    `POST ${SHARED_API}`, `POST ${SHARED_API}`, `PATCH ${SHARED_API}/${SHARED.signIn}`, `POST ${CASES_API}/bulk`,
  ])
  expect(bodies[1]).toEqual({ project_id: PROJECT_ID, name: 'Empty the cart', description: null, steps: [{ action: 'Press Sign out', expected_result: null }] })
  expect(bodies[2]).toMatchObject({ expected_version: 3, change_summary: 'No code any more' })
  expect(bodies[2].steps).toHaveLength(3)
  expect(bodies[2]).not.toHaveProperty('name')
  expect(bodies[3]).toMatchObject({ action: 'update_shared_steps', shared_block_id: SHARED.signIn })
  expect([...(bodies[3].case_ids as string[])].sort()).toEqual([0, 1, 2].map(tmCaseId).sort())
  expect(Object.keys(bodies[3].expected_versions as object).sort()).toEqual([0, 1, 2].map(tmCaseId).sort())
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-6 deleted shared steps leave the list, and the test cases keep their steps', async ({ page }) => {
  const { world, api, errors } = await open(page, `${TAB}&shared=${SHARED.cart}`)
  await page.getByRole('button', { name: 'Delete' }).click()
  const question = page.getByTestId('shared-steps-delete')
  await expect(question).toContainText('Delete Fill the cart? 2 test cases keep the steps, and no other test case can add them.')
  await question.getByRole('button', { name: 'Delete' }).click()
  await expect(page.locator('[data-shared-row]')).toHaveCount(2)
  await expect(page).not.toHaveURL(/shared=/)
  await page.goto(`/test-management?tab=cases&case=${tmCaseId(0)}`)
  await expect(pane(page).locator('[data-shared-steps="Fill the cart"]')).toContainText('deleted')
  await expect(pane(page).locator('[data-shared-steps="Fill the cart"]')).toContainText('Add two items to the cart')
  expect(world.writes.map((one) => one.path)).toEqual([`DELETE ${SHARED_API}/${SHARED.cart}`])
  assertHermetic(api, errors)
})

test('TM-6 shared steps in the form of a test case: updated, moved as one, made its own', async ({ page }) => {
  const { world, api, errors } = await open(page, `/test-management?case=${tmCaseId(0)}`, { role: 'QA_ENGINEER' })
  const shown = pane(page).locator('[data-shared-steps="Sign in"]')
  await expect(shown).toContainText('version 2 · version 3 is available')
  await expect(shown.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', new RegExp(`tab=shared-steps&shared=${SHARED.signIn}`))

  await pane(page).getByRole('button', { name: 'Edit', exact: true }).click()
  const form = opened(page, 'Edit test case')
  const signIn = form.locator('[data-edit-shared="Sign in"]')
  await expect(signIn.getByRole('textbox')).toHaveCount(0)
  await signIn.getByRole('button', { name: 'Update to version 3' }).click()
  await expect(signIn).toContainText('Enter the code from the e-mail')
  await expect(signIn.getByRole('button', { name: /^Update/ })).toHaveCount(0)
  await form.getByRole('button', { name: 'Move shared steps Fill the cart up' }).click()
  await expect(form.locator('[data-edit-shared]').first()).toContainText('Fill the cart')
  await form.getByRole('button', { name: 'Unlink shared steps Fill the cart' }).click()
  await expect(form.locator('[data-edit-shared]')).toHaveCount(1)
  await form.getByLabel('Step 1 action').fill('Add three items to the cart')
  await form.getByRole('button', { name: 'Save changes' }).click()
  await expect(pane(page).locator('[data-shared-steps]')).toHaveCount(1)
  const steps = (world.writes[0].body as { steps: Record<string, unknown>[] }).steps
  expect(steps.map((one) => [one.step_number, one.shared_block_version ?? null])).toEqual([[1, null], [2, null], [3, 3], [4, 3], [5, 3], [6, 3], [7, null]])
  expect(steps[0]).toMatchObject({ action: 'Add three items to the cart', expected_result: 'The cart shows 2' })
  assertHermetic(api, errors)
})

test('TM-6 a new test case takes shared steps and files', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management', { role: 'TESTER' })
  await page.getByRole('button', { name: 'New test case from catalog toolbar' }).click()
  const form = opened(page, 'New Test Case')
  await form.getByLabel('Title *').fill('A customer signs out')
  await form.getByLabel('Add shared steps').selectOption({ label: 'Sign in (4 steps)' })
  await expect(form.locator('[data-edit-shared="Sign in"]')).toContainText('version 3')
  await form.getByRole('button', { name: 'Add Step' }).click()
  await form.getByLabel('Step 5 action').fill('Press Sign out')

  await form.locator('input[type="file"]').setInputFiles([upload('accounts.csv'), upload('infected.csv'), upload('setup.exe')])
  const files = form.locator('[data-case-files-field]')
  await expect(files.locator('[data-file]')).toHaveText([/accounts\.csv/])
  await expect(files.getByRole('alert')).toHaveText([/"setup.exe" cannot be attached\./, malwareInFile('infected.csv')])
  await expectNoHorizontalOverflow(page, 'the form with shared steps and files')
  await form.getByRole('button', { name: 'Create Test Case' }).click()
  await expect(page.locator(`tr[data-case-row="${NEW_CASE}"]`)).toBeVisible()
  const created = world.writes.slice(-1)[0].body as { steps: Record<string, unknown>[]; file_ids: string[] }
  expect(created.steps.map((one) => one.shared_block_id ?? null)).toEqual([...Array(4).fill(SHARED.signIn), null])
  expect(created.file_ids).toHaveLength(1)
  expect(world.writes.map((one) => one.path)).toEqual([`POST ${CASE_FILES_API}`, `POST ${CASE_FILES_API}`, `POST ${CASES_API}`])
  assertHermetic(api, errors)
})

test('TM-6 the files of a test case: shown when asked for, dropped on the form, taken off with a save', async ({ page }) => {
  const { world, api, errors } = await open(page, `/test-management?case=${tmCaseId(0)}`)
  const listed = pane(page).locator('[data-case-files] [data-file]')
  await expect(listed).toHaveText([/test-cards\.csv.*2 KB/, /cart-with-two-items\.png.*180 KB.*Not scanned/])
  await networkQuiet(page, api)
  expect(world.fileReads, 'opening a test case reads no file').toEqual([])
  await listed.getByRole('button', { name: 'cart-with-two-items.png', exact: true }).click()
  await expect(pane(page).getByRole('img', { name: 'cart-with-two-items.png' })).toBeVisible()
  const download = page.waitForEvent('download')
  await listed.getByRole('button', { name: 'Download test-cards.csv' }).click()
  expect((await download).suggestedFilename()).toBe('test-cards.csv')
  expect(world.fileReads).toEqual([CASE_FILE.picture, CASE_FILE.cards])

  await pane(page).getByRole('button', { name: 'Edit', exact: true }).click()
  const field = opened(page, 'Edit test case').locator('[data-case-files-field]')
  await field.getByRole('button', { name: 'Remove test-cards.csv' }).click()
  await page.evaluate(() => {
    const data = new DataTransfer()
    data.items.add(new File(['10:00 total 41.99'], 'checkout.log', { type: 'text/plain' }))
    const target = document.querySelector('[data-case-files-field]') as Element
    for (const type of ['dragenter', 'dragover', 'drop']) target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: data }))
  })
  await expect(field.locator('[data-file]')).toHaveText([/cart-with-two-items\.png/, /checkout\.log/])
  await opened(page, 'Edit test case').getByRole('button', { name: 'Save changes' }).click()
  await expect(listed).toHaveText([/cart-with-two-items\.png/, /checkout\.log/])
  const { file_ids: saved } = world.writes[1].body as { file_ids: string[] }
  expect(world.writes[1].body).toEqual({ expected_version: 1, file_ids: [CASE_FILE.picture, saved[1]] })
  assertHermetic(api, errors)
})

test('TM-6 a tester updates the test cases and changes no shared steps; a viewer reads', async ({ page }) => {
  const { api, errors } = await open(page, `${TAB}&shared=${SHARED.signIn}`, { role: 'TESTER' })
  await expect(page.getByRole('button', { name: 'Update 2 test cases to version 3' })).toBeVisible()
  await expect(page.getByRole('button', { name: /^(Edit|Delete)$/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'All shared steps' }).click()
  await expect(page.locator('[data-shared-row]')).toHaveCount(3)
  await expect(page.getByRole('button', { name: 'New shared steps' })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-6 a viewer reads the shared steps and is offered nothing that changes them', async ({ page }) => {
  const { api, errors } = await open(page, `${TAB}&shared=${SHARED.signIn}`, { role: 'VIEWER' })
  await expect(page.locator('[data-shared-case]')).toHaveCount(4)
  await expect(page.locator('[data-shared-steps-detail]').getByRole('checkbox')).toHaveCount(0)
  await expect(page.locator('[data-shared-steps-detail]').getByRole('button', { name: /^(Update|Edit|Delete)/ })).toHaveCount(0)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-6 a project without shared steps says what they are for', async ({ page }) => {
  const { api, errors } = await open(page, TAB, { none: true })
  await expect(page.getByRole('button', { name: 'New shared steps' })).toBeVisible()
  await page.goto('/test-management')
  await page.getByRole('button', { name: 'New test case from catalog toolbar' }).click()
  await expect(opened(page, 'New Test Case').getByLabel('Add shared steps')).toHaveCount(0)
  assertHermetic(api, errors)
})
