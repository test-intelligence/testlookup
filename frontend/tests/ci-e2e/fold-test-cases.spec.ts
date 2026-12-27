/**
 * UX redesign P4 item 7 (`03-implementation-plan.md`; `02-design-spec.md` §5
 * "Test cases"), hermetic: /test-management has five tabs — Cases · Suites ·
 * Plans · Approvals · More ▾ (Strategy, Duplicates, Audit log, Knowledge, Pull requests) —
 * and on Cases, at 1440 x 900, the cases table (`[data-primary]`) starts at
 * most 300 px below the top of `#main-content`. The former right rail is the
 * "Insights" drawer; "Generate test cases" is the AI Generate modal's
 * "From documents" option.
 *
 * The scroller's `scrollHeight` is printed (FOLD line) for a before/after
 * comparison (measured on the unchanged page first).
 *
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock). The page has
 * no visual-spec fixtures: its answers are `TEST_CASES` in
 * `fixtures-pages.ts` (shared with the fold budget, P6).
 */
import { expect, test, type Page } from '@playwright/test'
import { opened } from '../lib/inPage'
import { MAIN, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { TEST_CASES, TEST_CASES_SUITE_IDS as SUITE_IDS } from '../visual/production/fixtures-pages'

/** The fold budget of the page template (§2): primary content top, px below the scroller's top. */
const FOLD_BUDGET_PX = 300

const ready = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

interface FoldGeometry {
  scrollHeight: number
  primaryTop: number | null
  primaries: number
  /** The cases table card (`Cases N of M`), px below the scroller's top, for the before/after report. */
  tableTop: number | null
  blocks: Record<string, [number, number] | null>
}

async function foldGeometry(page: Page): Promise<FoldGeometry> {
  return page.evaluate((selector) => {
    const main = document.querySelector(selector) as HTMLElement
    main.scrollTop = 0
    const top = main.getBoundingClientRect().top
    const span = (css: string): [number, number] | null => {
      const box = document.querySelector(css)?.getBoundingClientRect()
      return box ? [Math.round(box.top - top), Math.round(box.bottom - top)] : null
    }
    const primaries = document.querySelectorAll('[data-primary]')
    const primary = primaries[0] as HTMLElement | undefined
    const table = document.querySelector('table[role="table"]')?.closest('.rounded-xl')
    return {
      scrollHeight: main.scrollHeight,
      primaryTop: primary ? Math.round(primary.getBoundingClientRect().top - top) : null,
      primaries: primaries.length,
      tableTop: table ? Math.round(table.getBoundingClientRect().top - top) : null,
      blocks: {
        sectionTabs: span('[data-section-tabs]'),
        header: span('[data-page-header]'),
        tabs: span('[data-tabs]'),
        banner: span('[data-status-banner]'),
        primary: span('[data-primary]'),
      },
    }
  }, MAIN)
}

const tabBar = (p: Page) => p.getByRole('tablist', { name: 'Test case sections' })

test('Cases: the table starts within the fold budget at 1440 x 900', async ({ page }, testInfo) => {
  const { api, errors } = await openRollout(page, '/test-management', { handlers: TEST_CASES, ready })
  await networkQuiet(page, api)
  const geometry = await foldGeometry(page)
  console.log(`FOLD /test-management ${JSON.stringify(geometry)}`)
  // For reading the layout by eye (never compared): FOLD_SHOT=1.
  if (process.env.FOLD_SHOT) await page.screenshot({ path: testInfo.outputPath('test-cases-1440.png') })
  expect(geometry.primaries, 'one primary content element').toBe(1)
  expect(geometry.primaryTop, 'the primary content top, px below #main-content').not.toBeNull()
  expect(geometry.primaryTop as number).toBeLessThanOrEqual(FOLD_BUDGET_PX)
  const table = page.locator('[data-primary]').getByRole('table')
  await expect(table).toBeVisible()
  await expect(table.getByRole('row').nth(1)).toBeInViewport()

  // Five tabs, Cases first and selected.
  await expect(tabBar(page).getByRole('tab')).toHaveText(['Cases', 'Suites', 'Plans', 'Approvals', /^More/])
  await expect(tabBar(page).getByRole('tab', { name: 'Cases' })).toHaveAttribute('aria-selected', 'true')
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('Cases: a clicked case docks beside the list, not over it (master-detail)', async ({ page }, testInfo) => {
  const { api, errors } = await openRollout(page, '/test-management', { handlers: TEST_CASES, ready })
  await networkQuiet(page, api)
  const table = page.locator('[data-primary]').getByRole('table')
  await table.getByRole('row').nth(1).click()

  const panel = page.locator('[data-case-panel]')
  await expect(panel).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(table).toBeVisible()
  await expect(table.getByRole('row').nth(1)).toHaveAttribute('aria-current', 'true')
  const [list, side] = await Promise.all([page.locator('[data-primary]').boundingBox(), panel.boundingBox()])
  console.log(`SPLIT /test-management ${JSON.stringify({ list, side })}`)
  if (!list || !side) throw new Error('the list or the case panel has no box')
  // Side by side, from the same top: the list on the left, the case on the right.
  expect(side.x).toBeGreaterThan(list.x + list.width - 1)
  expect(Math.abs(side.y - list.y)).toBeLessThanOrEqual(1)
  expect(side.width).toBeGreaterThanOrEqual(440)
  if (process.env.FOLD_SHOT) await page.screenshot({ path: testInfo.outputPath('test-cases-split.png') })

  // Expanded, the case takes the row; the list comes back with one click.
  await panel.getByRole('button', { name: 'Expand the case to full width' }).click()
  await expect(page.locator('[data-primary]')).toBeHidden()
  if (process.env.FOLD_SHOT) await page.screenshot({ path: testInfo.outputPath('test-cases-expanded.png') })
  await panel.getByRole('button', { name: 'Show the list beside the case' }).click()
  await expect(page.locator('[data-primary]')).toBeVisible()

  await panel.getByRole('button', { name: 'Close case' }).click()
  await expect(panel).toHaveCount(0)
  await networkQuiet(page, api)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('PR draft author and sponsor stay visible as plain text after assignment', async ({ page }) => {
  const draft = {
    id: '00000000-aaaa-4000-8000-000000000000', project_id: PROJECT_ID,
    title: 'Check the receipt total', status: 'draft', version: 1,
    priority: 'medium', severity: 'major', test_type: 'functional', source: 'managed',
    ai_generated: true, is_automated: false, automation_status: 'manual', allowed_actions: [],
    owner: 'New tester', assignee_id: 'tester',
    draft_author: 'TestLookup draft tests · Sponsored by <b>QA Lead</b>',
    created_at: '2026-01-01T09:00:00Z', updated_at: '2026-01-01T09:00:00Z',
  }
  const { api, errors } = await openRollout(page, '/test-management', {
    ready,
    handlers: [
      ['/api/v1/test-management/cases', () => ({ items: [draft], total: 1, page: 1, size: 25, pages: 1 })],
      ...TEST_CASES,
    ],
  })
  const row = page.getByRole('row').filter({ hasText: draft.title })
  await expect(row).toContainText(draft.owner)
  await row.click()
  await expect(page.locator('[data-case-panel]')).toContainText(draft.draft_author)
  await networkQuiet(page, api)
  expect(errors).toEqual([])
})

test('Cases: the Insights drawer holds the former right rail', async ({ page }, testInfo) => {
  const { api, errors } = await openRollout(page, '/test-management', { handlers: TEST_CASES, ready })
  await expect(opened(page, 'Insights')).toHaveCount(0)
  await page.getByRole('button', { name: /^Insights/ }).click()
  const drawer = opened(page, 'Insights')
  await expect(drawer).toBeVisible()
  if (process.env.FOLD_SHOT) await page.screenshot({ path: testInfo.outputPath('test-cases-insights.png') })
  await expect(drawer.getByRole('heading', { name: /^Review queue/ })).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'Strategy gaps' })).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'Recent activity' })).toBeVisible()
  await expect(drawer.getByRole('heading', { name: 'Automation coverage' })).toBeVisible()
  await drawer.getByRole('button', { name: 'Close panel' }).click()
  await expect(drawer).toHaveCount(0)
  await networkQuiet(page, api)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('AI Generate offers "From documents" (the knowledge generation flow) beside a description', async ({ page }) => {
  const { api, errors } = await openRollout(page, '/test-management', {
    handlers: [
      // The knowledge flow asks its status and the project's sources; RAG off here.
      ['/api/v1/test-management/rag/status', () => ({ enabled: false })],
      ['/api/v1/knowledge-sources', () => ({ items: [], total: 0 })],
      ...TEST_CASES,
    ],
    ready,
  })
  await page.getByRole('button', { name: 'AI Generate' }).first().click()
  const dialog = opened(page, 'AI Generate Test Cases')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('tab', { name: 'From a description' })).toHaveAttribute('aria-selected', 'true')
  await dialog.getByRole('tab', { name: 'From documents' }).click()
  await expect(dialog.getByText('Knowledge RAG is not enabled')).toBeVisible()
  await networkQuiet(page, api)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('Suites: rows link to the suite page, and the old ?tab=Test+Suites link still opens it', async ({ page }) => {
  const { api, errors } = await openRollout(page, '/test-management?tab=Test+Suites', { handlers: TEST_CASES, ready })
  await expect(tabBar(page).getByRole('tab', { name: 'Suites' })).toHaveAttribute('aria-selected', 'true')
  const checkout = page.getByRole('link', { name: 'Checkout', exact: true })
  await expect(checkout).toHaveAttribute('href', `/suites/${SUITE_IDS.Checkout}`)
  await expect(page.getByRole('link', { name: 'Trend →' }).first()).toHaveAttribute('href', `/suites/${SUITE_IDS.Checkout}?tab=charts`)
  await networkQuiet(page, api)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('Approvals: ?tab=reviews is an alias, and the tab is named Approvals', async ({ page }) => {
  const { api, errors } = await openRollout(page, '/test-management?tab=reviews', { handlers: TEST_CASES, ready })
  await expect(tabBar(page).getByRole('tab', { name: 'Approvals' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByText(/test cases awaiting review/)).toBeVisible()
  await networkQuiet(page, api)
  expect(requestsTo(api, '/api/v1/test-management/cases').length).toBeGreaterThan(0)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('Pull requests opens current project history and matching test runs inside the page', async ({ page }) => {
  const path = `/api/v1/projects/${PROJECT_ID}/change-requests`
  const generate = `${path}/pr-7/generate`
  const edits: unknown[] = []
  const retry = { snapshot_id: 's1', revision: 5 }
  const attempts: unknown[] = []
  const item = {
    id: 'pr-7', provider: 'github', number: 7, repository: 'acme/demo', title: 'Receipt totals',
    authorship: 'agent', authorship_reason: 'branch', authorship_description: 'Recognized agent branch prefix',
    author_login: 'octo', url: 'https://github.com/acme/demo/pull/7',
    state: 'open', base_branch: 'main', head_sha: 'a'.repeat(40),
    snapshot_state: 'failed', reason: 'GitHub rate limit reached.', draft_count: 0,
    created_at: '2026-01-01T09:00:00Z', closed_at: null,
  }
  const { api, errors } = await openRollout(page, '/test-management', {
    handlers: [
      [path, () => ({ items: [item], total: 1 })],
      [`${path}/pr-7/authorship`, ({ route }) => {
        edits.push(route.request().postDataJSON())
        item.authorship = 'person'
        item.authorship_reason = 'manual'
        item.authorship_description = 'Corrected by a project reviewer'
        return {}
      }, 'POST'],
      [generate, ({ route }) => {
        attempts.push(route.request().postDataJSON())
        item.snapshot_state = 'received'
        item.reason = ''
        return { attempt: 2 }
      }, 'POST'],
      [`${path}/pr-7`, () => ({
        ...item,
        can_correct: true, retry: attempts.length ? null : retry,
        snapshots: [
          { id: 's1', head_sha: item.head_sha, state: item.snapshot_state, attempt: attempts.length + 1, created_at: item.created_at },
          { id: 's0', head_sha: 'b'.repeat(40), state: 'superseded', attempt: 1, created_at: item.created_at,
            duplicate_count: 1, duplicates: [{ id: 'a990f749-b0dc-445d-baaa-9cb2941c2621', title: 'Check discounted totals' }] },
        ],
        runs: [{ id: 'demo-run', build_number: '44', status: 'passed', commit_hash: item.head_sha }],
        more_runs: false, more_snapshots: false,
      })],
      ...TEST_CASES,
    ], ready,
  })
  await tabBar(page).getByRole('tab', { name: /^More/ }).click()
  await page.getByRole('menuitem', { name: 'Pull requests' }).click()
  await expect(page).toHaveURL(/[?&]tab=pull-requests\b/)
  const table = page.getByRole('table', { name: 'Project pull requests' })
  await expect(table).toContainText('GitHub rate limit reached.')
  await expect(table).toContainText('octo')
  const filtered = page.waitForRequest(req => new URL(req.url()).pathname === path && new URL(req.url()).searchParams.get('authorship') === 'agent')
  await page.getByRole('combobox', { name: 'Authorship', exact: true }).selectOption('agent')
  await filtered
  await page.getByRole('combobox', { name: 'Authorship', exact: true }).selectOption('')
  const open = table.getByRole('button', { name: '#7 Receipt totals' })
  await open.click()
  await expect(table.getByRole('link', { name: 'Build 44' })).toHaveAttribute('href', '/runs/demo-run')
  await expect(table.getByText('1 duplicate left out')).toBeVisible()
  await expect(table).toContainText('Recognized agent branch prefix')
  await table.getByLabel('Correct authorship').selectOption('person')
  await table.getByRole('button', { name: 'Save label' }).click()
  await expect(table).toContainText('Corrected by a project reviewer')
  expect(edits).toEqual([{ head: item.head_sha, previous: 'agent', previous_reason: 'branch', label: 'person' }])
  await expect(table.getByRole('link', { name: 'Check discounted totals' })).toHaveAttribute('href', '/test-management?case=a990f749-b0dc-445d-baaa-9cb2941c2621')
  await table.getByRole('button', { name: 'Generate again' }).click()
  await expect(table.getByText('Attempt 2 queued.')).toBeVisible()
  await expect(table.getByRole('button', { name: 'Generate again' })).toHaveCount(0)
  expect(attempts).toEqual([retry])
  expect(requestsTo(api, generate)).toEqual([`POST ${generate}`])
  await expect(table.getByRole('link', { name: 'Open #7 on GitHub' })).toHaveAttribute('href', item.url)
  await open.click()
  await expect(table.getByRole('link', { name: 'Build 44' })).toHaveCount(0)
  await networkQuiet(page, api)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})

test('More ▾ lists the five secondary sections and selects Strategy', async ({ page }, testInfo) => {
  const { api, errors } = await openRollout(page, '/test-management', { handlers: TEST_CASES, ready })
  await tabBar(page).getByRole('tab', { name: /^More/ }).click()
  const menu = page.getByRole('menu', { name: 'More sections' })
  await expect(menu.getByRole('menuitem')).toHaveText(['Strategy', 'Duplicates', 'Audit log', 'Knowledge', 'Pull requests'])
  if (process.env.FOLD_SHOT) await page.screenshot({ path: testInfo.outputPath('test-cases-more.png') })
  await menu.getByRole('menuitem', { name: 'Strategy' }).click()
  await expect(page).toHaveURL(/[?&]tab=strategy\b/)
  await expect(tabBar(page).getByRole('tab', { name: /^More/ })).toHaveAttribute('aria-selected', 'true')
  await expect(tabBar(page).getByRole('tab', { name: /^More/ })).toContainText('Strategy')
  await expect(page.getByText('No test strategy')).toBeVisible()
  await networkQuiet(page, api)
  expect(api.unhandled).toEqual([])
  expect(errors).toEqual([])
})
