/**
 * TM-6 L1 "folders" beside the case list, and L5 "clone", hermetic, 1440 × 900:
 *
 *  - Off for the project: no Folders button, and nothing is asked. Without a folder a tester is offered the first one, a
 *    viewer sees nothing of it.
 *  - Choosing a folder filters the list by it and by what is below it, in the address; Include subfolders leaves that
 *    out; the exports ask for the same. No folder lists the rest. A case opened from the list takes the tree's room.
 *  - A real drag: a row onto a folder sends ONE bulk move with the version seen; ticked rows go together; a folder onto
 *    another one moves with what is in it. The tree's numbers and the list follow.
 *  - A new folder goes into the chosen one; a name that is taken is said in the form; Delete says what happens first.
 *  - Move to folder in the bulk bar. Create from suites shows what it will do, then does it.
 *  - Clone opens the new draft, which leads back to its original; a cloned plan opens in the list of plans.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). Fixtures: `foldersWorld()`.
 */
import { expect, test, type Page } from '@playwright/test'
import { expectNoOverlay, opened, watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, expectNoHorizontalOverflow, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { TM_PLAN_NAME, tmCaseId, tmCaseTitle } from '../visual/production/fixtures-in-page-b'
import {
  BULK_API, CLONED_CASE, CLONED_PLAN, FOLDER, FOLDERS_API, foldersWorld, NAME_TAKEN, type FoldersOptions,
} from '../visual/production/fixtures-folders'
import { CASES_API, EXPORT_V2_API, LIBRARY_USERS } from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ON = { test_case_lifecycle_v2: true, test_case_folders: true }
const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const tree = (page: Page) => page.locator('[data-folder-tree]')
const row = (page: Page, path: string) => page.locator(`[data-folder-row="${path}"]`)
const caseRows = (page: Page) => page.locator('[data-primary] tbody tr[data-case-row]:not([data-in-page-row])')
const caseRow = (page: Page, n: number) => page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(n)}"]:not([data-in-page-row])`)

async function open(page: Page, path = '/test-management', options: FoldersOptions = {}, flags: Record<string, boolean> = ON) {
  watchNativeDialogs(page)
  const world = foldersWorld(options)
  const result = await openRollout(page, path, { handlers: world.handlers, ready: tmReady, user: LIBRARY_USERS[options.role ?? 'QA_ENGINEER'], flags })
  const lastList = () => {
    const urls = requestsTo(result.api, CASES_API).filter((line) => line.startsWith('GET'))
    return new URL(urls[urls.length - 1].replace(/^\S+ /, ''), 'http://x').searchParams
  }
  return { world, lastList, ...result }
}

test('TM-6 off for the project: no Folders button and nothing asked', async ({ page }) => {
  const { api, errors } = await open(page, `/test-management?folder=${FOLDER.checkout}`, {}, { test_case_lifecycle_v2: true })
  await expect(caseRows(page)).toHaveCount(8)
  await expect(page.getByRole('button', { name: 'Folders', exact: true })).toHaveCount(0)
  expect(requestsTo(api, new RegExp(FOLDERS_API))).toEqual([])
  assertHermetic(api, errors)
})

test('TM-6 a folder filters the list with what is below it, in the address and in the exports', async ({ page }) => {
  const { lastList, api, errors } = await open(page)
  await expect(caseRows(page)).toHaveCount(8)
  await expect(row(page, 'Checkout')).toHaveText('Checkout4')
  await expect(row(page, 'Checkout/Payments')).toHaveCount(0)

  await row(page, 'Checkout').click()
  await expect(caseRows(page)).toHaveCount(4)
  await expect(page).toHaveURL(new RegExp(`folder=${FOLDER.checkout}`))
  expect(lastList().get('folder')).toBe(FOLDER.checkout)

  await tree(page).getByRole('button', { name: 'Open Checkout' }).click()
  await row(page, 'Checkout/Payments').click()
  await expect(caseRows(page)).toHaveCount(3)
  await page.getByLabel('Include subfolders').click()
  await expect(caseRows(page)).toHaveCount(2)
  await expect(row(page, 'Checkout/Payments')).toHaveText('Payments2')
  expect(lastList().get('subfolders')).toBe('false')

  await page.getByRole('button', { name: /^Export/ }).click()
  await Promise.all([page.waitForEvent('download'), page.getByRole('menuitem', { name: /CSV/ }).first().click()])
  const [asked] = requestsTo(api, EXPORT_V2_API)
  expect(asked).toContain(`folder=${FOLDER.payments}`)
  expect(asked).toContain('subfolders=false')

  // A case takes the tree's room, and the line over the list says which folder is shown.
  await caseRow(page, 0).click()
  await expect(page.locator('[data-case-folder]')).toContainText('Checkout / Payments')
  await expect(tree(page)).toHaveCount(0)
  await expect(page.locator('[data-folder-filter]')).toContainText('Folder: Checkout / Payments, without subfolders')
  await page.getByRole('button', { name: 'Remove the folder filter' }).click()
  await expect(caseRows(page)).toHaveCount(8)
  await expectNoHorizontalOverflow(page, 'a case beside the list')
  assertHermetic(api, errors)
})

test('TM-6 a link opens its folder; one the project does not have is dropped', async ({ page }) => {
  const { api, errors } = await open(page, `/test-management?folder=${FOLDER.refunds}`)
  await expect(caseRows(page)).toHaveCount(1)
  await expect(row(page, 'Checkout/Payments/Refunds')).toHaveAttribute('aria-current', 'true')
  await row(page, 'none').click()
  await expect(caseRows(page)).toHaveCount(2)
  await page.goto('/test-management?folder=9f600000-0000-4000-8000-0000000000ff')
  await expect(caseRows(page)).toHaveCount(8)
  await expect(page).not.toHaveURL(/folder=/)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-6 test cases and folders are moved by dragging them', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await tree(page).getByRole('button', { name: 'Open Checkout' }).click()

  // One row: one request, with the version that was seen.
  await caseRow(page, 6).dragTo(row(page, 'Checkout/Basket'))
  await expect(page.getByText('1 test case moved to Checkout / Basket')).toBeVisible()
  await expect(row(page, 'Checkout/Basket')).toHaveText('Basket2')
  expect(world.writes).toEqual([{ path: `POST ${BULK_API}`, body: {
    project_id: PROJECT_ID, case_ids: [tmCaseId(6)], expected_versions: { [tmCaseId(6)]: 1 }, action: 'move_to_folder', folder_id: FOLDER.basket,
  } }])

  // The ticked rows go together.
  for (const n of [0, 2]) await page.getByRole('checkbox', { name: `Select ${tmCaseTitle(n)}`, exact: true }).check()
  await caseRow(page, 2).dragTo(row(page, 'none'))
  await expect(page.getByText('2 test cases moved out of their folder')).toBeVisible()
  await expect(row(page, 'none')).toHaveText('No folder3')
  expect([world.placeOf(0), world.placeOf(2)]).toEqual([null, null])

  // A folder with what is in it. It cannot go into itself.
  await row(page, 'Checkout/Payments').dragTo(row(page, 'Accounts'))
  await expect(row(page, 'Accounts')).toHaveText('Accounts3')
  expect(world.placeOf(4)).toBe('Accounts/Payments/Refunds')
  await tree(page).getByRole('button', { name: 'Open Accounts' }).click()
  const before = world.writes.length
  await row(page, 'Accounts').dragTo(row(page, 'Accounts/Payments'))
  await networkQuiet(page, api)
  expect(world.writes).toHaveLength(before)
  assertHermetic(api, errors)
})

test('TM-6 a folder is added, renamed, moved and deleted in the column', async ({ page }) => {
  const { world, api, errors } = await open(page)
  await row(page, 'Checkout').click()
  await page.getByRole('button', { name: 'New folder in Checkout' }).click()
  await page.getByLabel('New folder in Checkout', { exact: true }).last().fill('Payments')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(tree(page).getByRole('alert')).toHaveText(NAME_TAKEN)
  await page.getByLabel('New folder in Checkout', { exact: true }).last().fill('Gift cards')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(row(page, 'Checkout/Gift cards')).toHaveAttribute('aria-current', 'true')

  await page.getByRole('button', { name: 'Rename Gift cards' }).click()
  await page.getByLabel('New name for Gift cards').fill('Vouchers')
  await page.getByRole('button', { name: 'Rename', exact: true }).click()
  await expect(row(page, 'Checkout/Vouchers')).toBeVisible()
  await page.getByRole('button', { name: 'Move Vouchers' }).click()
  await page.getByLabel('Move Vouchers to').selectOption({ label: 'Top level' })
  await page.getByRole('button', { name: 'Move', exact: true }).click()
  await expect(row(page, 'Vouchers')).toBeVisible()

  await row(page, 'Checkout/Payments').click()
  await page.getByRole('button', { name: 'Delete Payments' }).click()
  await expect(page.locator('[data-folder-form="delete"]')).toContainText('The folder in it is deleted too. Its 3 test cases move to Checkout.')
  await page.locator('[data-folder-form="delete"]').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(page.getByText('Folder Payments deleted')).toBeVisible()
  await expect(row(page, 'Checkout')).toHaveAttribute('aria-current', 'true')
  await expect(caseRows(page)).toHaveCount(4)
  expect(world.placeOf(4)).toBe('Checkout')
  expect(world.writes.map((write) => write.path.split(' ')[0])).toEqual(['POST', 'POST', 'PATCH', 'PATCH', 'DELETE'])
  await expectNoOverlay(page)
  assertHermetic(api, errors)
})

test('TM-6 Move to folder in the bulk bar', async ({ page }) => {
  const { world, api, errors } = await open(page)
  for (const n of [1, 6]) await page.getByRole('checkbox', { name: `Select ${tmCaseTitle(n)}`, exact: true }).check()
  const bar = page.getByRole('toolbar', { name: 'Bulk edit' })
  await bar.getByLabel('Action').selectOption({ label: 'Move to folder' })
  await bar.getByLabel('Folder').selectOption({ label: 'Accounts / Sign in' })
  await bar.getByRole('button', { name: 'Apply' }).click()
  await expect(bar.or(page.locator('[data-bulk-result]')).first()).toContainText('1 changed · 1 unchanged')
  expect(world.placeOf(6)).toBe('Accounts/Sign in')
  await expect(row(page, 'Accounts')).toHaveText('Accounts3')
  assertHermetic(api, errors)
})

test('TM-6 the first folders are made from the suites, after a report', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management', { none: true })
  await expect(page.locator('[data-folders-empty]')).toHaveText('No folders yet. A folder groups test cases; a case in a folder keeps its suite.')
  await page.getByRole('button', { name: 'Create from suites' }).click()
  const form = opened(page, 'Create folders from what your test cases have')
  await expect(form.locator('[data-folder-set-up-line]')).toContainText('2')
  await expect(form.getByRole('row', { name: /Checkout New 4/ })).toBeVisible()
  expect(world.writes.map((write) => write.body)).toEqual([{ project_id: PROJECT_ID, source: 'suite', dry_run: true }])
  await form.getByRole('button', { name: 'Create folders' }).click()
  await expect(row(page, 'Checkout')).toHaveText('Checkout4')
  await expect(row(page, 'Auth')).toHaveText('Auth4')
  await expect(form).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Create from suites' })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-6 a viewer reads the folders and changes none; without a folder there is nothing to see', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management', { role: 'VIEWER' })
  await row(page, 'Checkout').click()
  await expect(caseRows(page)).toHaveCount(4)
  await expect(tree(page).getByRole('button', { name: /New folder|Rename|Move|Delete/ })).toHaveCount(0)
  await expect(caseRow(page, 0)).not.toHaveAttribute('draggable', 'true')
  await caseRow(page, 0).click()
  await expect(page.getByRole('button', { name: 'Clone' })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-6 a viewer of a project without folders sees no Folders button', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management', { role: 'VIEWER', none: true })
  await expect(caseRows(page)).toHaveCount(8)
  await networkQuiet(page, api)
  await expect(page.getByRole('button', { name: 'Folders', exact: true })).toHaveCount(0)
  assertHermetic(api, errors)
})

test('TM-6 a cloned test case opens as a draft and leads back to its original', async ({ page }) => {
  const { world, api, errors } = await open(page, '/test-management', { role: 'TESTER' })
  await caseRow(page, 0).click()
  await page.getByRole('button', { name: 'Clone' }).click()
  await expect(page.getByText(`Copy of ${tmCaseTitle(0)} created as a draft`)).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`case=${CLONED_CASE}`))
  const pane = page.locator('[data-case-panel]')
  await expect(pane.getByRole('heading', { name: `Copy of ${tmCaseTitle(0)}` })).toBeVisible()
  await expect(pane.locator('[data-case-folder]')).toContainText('Checkout / Payments')
  await expect(pane.locator('[data-cloned-from]')).toHaveText(`Cloned from ${tmCaseTitle(0)}, version 1`)
  await pane.locator('[data-cloned-from]').getByRole('button').click()
  await expect(pane.getByRole('heading', { name: tmCaseTitle(0), exact: true })).toBeVisible()
  expect(world.writes).toEqual([{ path: `POST ${CASES_API}/${tmCaseId(0)}/clone`, body: {} }])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TM-6 a cloned plan opens in the list and says what it was cloned from', async ({ page }) => {
  const { api, errors } = await open(page, '/test-management?tab=plans', { role: 'TESTER' })
  await page.getByText(TM_PLAN_NAME, { exact: true }).click()
  await page.getByRole('button', { name: 'Clone' }).click()
  await expect(page.getByText(`Copy of ${TM_PLAN_NAME} created as a draft`)).toBeVisible()
  await expect(page.locator('[data-cloned-from]')).toHaveText(`Cloned from ${TM_PLAN_NAME}`)
  await networkQuiet(page, api)
  expect(requestsTo(api, new RegExp(`/plans/${CLONED_PLAN}/items`))).not.toHaveLength(0)
  assertHermetic(api, errors)
})
