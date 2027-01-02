import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { opened } from '../lib/inPage'
import { landmark } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, queryOf } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { defectsIntakeWorld, NEW_DEFECT_ID } from '../visual/production/fixtures-in-page'
import { GLOBAL_API, globalAnswer, searchWorld, type GlobalRow } from '../visual/production/fixtures-search'

test.describe.configure({ retries: 0 })
test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

test('#1106 a defect created without Jira appears in global search by title and increments Defects', async ({ page }) => {
  const title = 'Checkout failed'
  const intake = defectsIntakeWorld()
  // Replay global_search(..., entity_types={'defect'}) for this title-only intake.
  // test_search_defects_frontend_fixture_matches_adapter verifies the response in SQLite.
  const capture: { query: string, items: Omit<GlobalRow, 'entity_id' | 'project_id' | 'project_name'>[] } =
    JSON.parse(readFileSync('tests/fixtures/search-defect.json', 'utf8'))
  const search = searchWorld({
    global: globalAnswer({ rows: q => {
      const created = intake.rows.find(row => row.id === NEW_DEFECT_ID)
      if (!created || created.jira_ticket_id || q !== capture.query) return []
      return capture.items.map(item => ({ ...item, entity_id: created.id, project_id: created.project_id, project_name: null }))
    } }),
  })
  const box = page.getByPlaceholder('Search tests, runs, defects… (Enter)')
  const defects = page.getByRole('radiogroup', { name: 'Entity scope' }).getByRole('radio', { name: /^Defects/ })
  const { api, errors } = await openRollout(page, '/defects', {
    handlers: [...search.handlers, ...intake.handlers], ready: p => landmark(p, 'Defect KPIs'),
  })
  const searchTitle = async () => {
    await box.fill('CHECKOUT')
    await box.press('Enter')
    await expect(page).toHaveURL(/\/search\?/)
    await expect(page.getByLabel('Search across the workspace')).toHaveValue('CHECKOUT')
  }
  await searchTitle()
  await expect(defects).toHaveText(/^Defects\s*0$/)

  await page.goBack()
  await page.locator('[data-page-header]').getByRole('button', { name: 'New defect' }).click()
  const form = opened(page, 'New defect')
  await form.getByLabel(/^Title/).fill(title)
  await form.getByRole('button', { name: 'Create defect' }).click()
  await expect(form).toHaveCount(0)
  const createdRow = page.getByRole('table', { name: 'Defects' }).getByText(title, { exact: true })
  await expect(createdRow).toBeVisible()
  expect(intake.writes).toEqual([{
    line: 'POST /api/v1/analytics/defects',
    body: { project_id: PROJECT_ID, title, severity: 'P1', failure_category: 'PRODUCT_BUG' },
  }])

  await searchTitle()
  await expect(defects).toHaveText(/^Defects\s*1$/)
  const result = page.getByRole('button').filter({ has: page.locator('[data-search-result-line="defect"]') })
  await expect(result.getByText(title, { exact: true })).toBeVisible()
  const query = queryOf(api, GLOBAL_API, q => q.get('size') === '25').at(-1)
  expect(query?.get('project_id')).toBe(PROJECT_ID)
  expect(query?.get('q')).toBe('CHECKOUT')
  expect(query?.has('entity_types')).toBe(false)
  await expect(page.getByTestId('search-matched-fields')).toContainText('title, description, component or Jira ID')
  await result.click()
  await expect(page).toHaveURL(/\/defects$/)
  await expect(createdRow).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
