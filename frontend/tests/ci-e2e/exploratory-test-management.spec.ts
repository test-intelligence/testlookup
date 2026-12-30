import { expect, test } from '@playwright/test'
import { opened } from '../lib/inPage'
import { assertHermetic, networkQuiet, openRollout } from '../lib/rollout'
import { testLibraryWorld, tmCaseId } from '../visual/production/fixtures-in-page-b'
import { EDIT_CASE, QA_ENGINEER, testCaseEditingWorld } from '../visual/production/fixtures-test-case-editing'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

test('TL-13 plan dates reject reversed ranges before a request and recover on correction', async ({ page }) => {
  const world = testLibraryWorld()
  const { api, errors } = await openRollout(page, '/test-management?tab=plans', {
    handlers: world.handlers, user: QA_ENGINEER,
    ready: p => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
  })
  await page.getByRole('button', { name: 'New Plan' }).first().click()
  const form = opened(page, 'New Test Plan')
  await form.getByLabel('Plan Name *').fill('Schedule validation')
  await form.getByLabel('Planned Start').fill('2026-12-31')
  await form.getByLabel('Planned End').fill('2026-12-01')
  await form.getByRole('button', { name: 'Create Plan' }).click()
  await expect(form.getByRole('alert')).toHaveText('Planned end must be on or after planned start.')
  await expect(form.getByLabel('Planned End')).toBeFocused()
  expect(world.writes).toEqual([])
  await form.getByLabel('Planned End').fill('2026-12-31')
  await form.getByRole('button', { name: 'Create Plan' }).click()
  await expect(form).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Schedule validation' })).toBeVisible()
  expect(world.writes).toHaveLength(1)
  expect(world.writes[0].body).toMatchObject({ planned_start_date: '2026-12-31', planned_end_date: '2026-12-31' })
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TL-12 negative duration is explained and correction saves the intended minutes', async ({ page }) => {
  const world = testCaseEditingWorld({ lifecycleV2: true })
  const { api, errors } = await openRollout(page, '/test-management', {
    handlers: world.handlers, user: QA_ENGINEER, flags: { test_case_lifecycle_v2: true },
    ready: p => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
  })
  await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(EDIT_CASE)}"]:not([data-in-page-row])`).click()
  const pane = page.locator('[data-case-panel]')
  const edit = () => pane.getByRole('group', { name: 'Case actions' }).getByRole('button', { name: 'Edit', exact: true }).click()
  await edit()
  const form = opened(page, 'Edit test case')
  const duration = form.getByLabel('Estimated duration (min)')
  await duration.fill('-2')
  await form.getByRole('button', { name: 'Save changes' }).click()
  await expect(form.getByRole('alert')).toContainText('Estimated duration must be a nonnegative whole number of minutes')
  await expect(duration).toBeFocused()
  expect(world.writes).toEqual([])
  await duration.fill('7')
  await form.getByRole('button', { name: 'Save changes' }).click()
  await expect(form).toHaveCount(0)
  expect(world.writes).toHaveLength(1)
  expect(world.writes[0].body).toMatchObject({ estimated_duration_minutes: 7, expected_version: 1 })
  await edit()
  await expect(opened(page, 'Edit test case').getByLabel('Estimated duration (min)')).toHaveValue('7')
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('TL-12 fractional duration is rejected while zero and clearing survive a reload', async ({ page }) => {
  const world = testCaseEditingWorld({ lifecycleV2: true })
  const { api, errors } = await openRollout(page, '/test-management', {
    handlers: world.handlers, user: QA_ENGINEER, flags: { test_case_lifecycle_v2: true },
    ready: p => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
  })
  const openEdit = async () => {
    await page.locator(`[data-primary] tbody tr[data-case-row="${tmCaseId(EDIT_CASE)}"]:not([data-in-page-row])`).click()
    await page.locator('[data-case-panel]').getByRole('group', { name: 'Case actions' }).getByRole('button', { name: 'Edit', exact: true }).click()
    return opened(page, 'Edit test case')
  }
  let form = await openEdit()
  await form.getByLabel('Estimated duration (min)').fill('1.5')
  await form.getByRole('button', { name: 'Save changes' }).click()
  await expect(form.getByRole('alert')).toContainText('nonnegative whole number')
  await expect(form.getByLabel('Estimated duration (min)')).toBeFocused()
  expect(world.writes).toEqual([])
  for (const value of ['0', '']) {
    await form.getByLabel('Estimated duration (min)').fill(value)
    await form.getByRole('button', { name: 'Save changes' }).click()
    await expect(form).toHaveCount(0)
    expect(world.writes.at(-1)?.body).toMatchObject({ estimated_duration_minutes: value === '' ? null : 0 })
    await page.goto('/test-management')
    await page.reload()
    form = await openEdit()
    await expect(form.getByLabel('Estimated duration (min)')).toHaveValue(value)
  }
  expect(world.writes).toHaveLength(2)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
