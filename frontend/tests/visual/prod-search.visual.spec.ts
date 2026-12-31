/**
 * W12 "search" baselines (`docs/deferred-scope-2026-10-13/work/W12-contract.md` §6.5, the 9 NEW regions), in
 * signal, lab and paper (`THEMES_WITH_PAPER`):
 *
 *  - `/search`, box empty, a QA lead in Checkout: `search-usage-strip` (the three tiles under the ribbon, measured),
 *    `search-rail-lists` (the left column: Suggested · Recent searches · Saved searches with the owner's actions and
 *    a member's run-only row), `search-searchable-data` (the rail card after **Re-index now**: Queued and the queued
 *    line), `search-typeahead` (the top-bar list for "check": five DISTINCT matches — the test seen in three runs is one
 *    row with · 3 runs — and the footer);
 *  - `/search` Semantic on Tests with the index down: `search-semantic-fallback` (the warning banner);
 *  - `/search` with `status:failed since:7d foo:bar checkout`: `search-syntax-chips` (the command bar with the
 *    Filters row, two chips, the muted ignored-token note and the condensed warning note for the four kinds
 *    `status:` kept out; Syntax closed);
 *  - `/runs/:run/tests/:test?tab=similar`: `test-similar-failures` (the fourth tab's five links);
 *  - `/settings/ai` (an admin, a re-embed in progress): `ai-config-embedding-card`;
 *  - `/settings/storage` (an admin, prefix `demo` in use): `storage-chroma-card`.
 *
 * W25a HYG-04 (`W25-contract.md` §6.5, NEW): `storage-suite-parity-card` — `/settings/storage` as an admin, at
 * `PINNED_TALL`'s 1280 × 4000 viewport (the card is below the fold): "Day 4 of 7 with no differences.", the diffs day (12
 * differences · 340 expected), four clean days and the two dates that never ran ("Not run", never "No differences").
 *
 * W25d HYG-04 (`W25d-contract.md` §4.3, NEW, same page and viewport): `storage-suite-parity-ready` — seven clean
 * days, legacy writes on: "Ready for the cutover: 7 clean days in a row.", "Compare now" and "Cut over now" on one
 * row, and the inline confirmation OPEN (its two lines unwrapped); `storage-suite-parity-cut-over` — cut over on
 * day 0 at 10:12 UTC by "admin": no button, "Cut over on Fri 18 Sep after 7 clean days.", the retired line, the
 * by-line and "The 7 days before the cutover (UTC)" over seven clean days. `storage-suite-parity-card` is
 * UNCHANGED (its world still sends the W25a history, with no `cutover` object).
 *
 * TM-9 (NEW, same page and viewport): `storage-data-upgrade-waiting` — four kinds of data to bring in, nothing
 * compared yet; `storage-data-upgrade-differences` — all brought in and compared, one backfill cut off, and the list
 * of what differs open.
 *
 * TM-4 A6 (NEW, `/settings/audit` as an admin): `audit-protection-turn-off` — on, with the form that asks for the
 * reason; `audit-protection-lifted` — switched off in the database for two kinds of records.
 *
 * CHANGED: none (§6.5 proves each candidate). The focus ring is not part of a baseline: the page is blurred before
 * each region, except the typeahead's (a blur closes that list by design; its region is the list, not the input).
 * Hermetic fixtures: `production/fixtures-search.ts`. PNGs are rendered by CI only (`visual-baselines.yml`, Linux);
 * nobody regenerates them locally (a local run passes `--update-snapshots=none` to prove each region is reached).
 */
import { expect, test, type Locator, type Page } from '@playwright/test'
import { assertHermetic, cardAround, openProductionPage, PINNED, PINNED_TALL, THEMES_WITH_PAPER, visualRegion, type ApiHandlers, type Theme } from '../lib/production-pages'
import { cutOffTexts } from '../lib/inPageGeometry'
import { networkQuiet } from '../lib/rollout'
import { AUDIT_PROTECTION_API, protectionLifted, protectionOn } from '../../src/test/auditProtectionMocks'
import { upgradeWithDifferences } from '../../src/test/dataUpgradeMocks'
import { NOW, PROJECT_ID } from './production/fixtures'
import { TEST_CASE_NAME, TEST_CASE_PATH } from './production/fixtures-pages'
import { AUDIT_PAGE } from './production/fixtures-runs-failures'
import {
  ADMIN,
  embeddingWorld,
  INDEX_BUILDING,
  INDEX_MINILM_IN_SYNC,
  INDEX_NOT_CONFIGURED,
  INDEX_READY,
  RECENTS,
  SAVED_SEARCHES,
  SEARCH_TEXT,
  searchWorld,
  semanticAnswer,
  similarWorld,
  SUGGESTIONS,
  SYNTAX_REGION_QUERY,
  syntaxGlobal,
  typeaheadAnswer,
  USAGE_MEASURED,
} from './production/fixtures-search'

test.use(PINNED)

const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
const h1 = (name: string) => (p: Page) => p.getByRole('heading', { level: 1, name, exact: true })
const settingsCard = (page: Page, name: string) =>
  page.locator('[data-settings-form-grid] > *').filter({ has: page.getByRole('heading', { name, exact: true }) })

async function open(page: Page, path: string, theme: Theme, handlers: ApiHandlers, user: Record<string, unknown>, ready: (p: Page) => Locator) {
  return openProductionPage(page, path, { theme, now: NOW, me: user, user, projectId: PROJECT_ID, handlers, ready })
}

for (const theme of THEMES_WITH_PAPER) {
  test(`/search, box empty: the usage strip, the rail lists, Searchable data after Re-index now, the typeahead — ${theme}`, async ({ page }) => {
    // The re-index's later polls answer the same status, so the queued line holds still while it is shot.
    // The typeahead's candidates: one test in three runs among them (`typeaheadAnswer`), so the region shows a count.
    const world = searchWorld({ recents: RECENTS, saved: SAVED_SEARCHES, suggested: SUGGESTIONS, usage: USAGE_MEASURED, indexStatus: INDEX_READY, indexAfterReindex: INDEX_READY, global: typeaheadAnswer() })
    const { api, errors } = await open(page, '/search', theme, world.handlers, world.user, (p) => p.getByTestId('searchable-data-summary'))
    await expect(page.locator('[data-usage-tile="zeroRate"]')).toContainText('33 %')
    await expect(page.getByTestId('saved-searches').getByText('Release blockers', { exact: true })).toBeVisible()
    await expect(page.getByTestId('suggested-searches')).toBeVisible()
    await networkQuiet(page, api)

    await blur(page)
    await visualRegion(page, 'search-usage-strip', theme, page.locator('[data-search-usage]'))

    await blur(page)
    await visualRegion(page, 'search-rail-lists', theme, page.getByTestId('recent-searches').locator('xpath=..'))

    const line = page.getByTestId('semantic-index-line')
    await line.getByRole('button', { name: 'Re-index now' }).click()
    await expect(line).toContainText('Re-index queued at 12:00 UTC — this line updates when it finishes.')
    await expect(page.getByText(SEARCH_TEXT.reindexQueuedToast, { exact: true }), 'the toast is gone before the shot').toHaveCount(0, { timeout: 15_000 })
    await blur(page)
    await visualRegion(page, 'search-searchable-data', theme, cardAround(page.getByTestId('searchable-data-summary')))

    const top = page.getByPlaceholder('Search tests, runs, defects… (Enter)')
    await top.fill('check')
    const list = page.locator('[data-search-typeahead]')
    await expect(list.getByRole('listbox', { name: 'Matches' }).getByRole('option')).toHaveCount(6)
    await expect(list.locator('[data-typeahead-count]')).toHaveText('· 3 runs')
    await networkQuiet(page, api)
    // The list is as wide as the box, and the box keeps its width at 1280: with the top bar's Project and Release
    // labels shown at this width it lost ~100 px and a second line lost its end ("Checkout total skips tax · Op…").
    expect(await cutOffTexts(list), 'no match is cut off at the pinned width').toEqual([])
    expect((await list.boundingBox())?.width ?? 0, 'the list, and the box above it, is 400 px wide at least').toBeGreaterThanOrEqual(400)
    // No blur here: a blur closes the list (150 ms later) by design.
    await visualRegion(page, 'search-typeahead', theme, list)
    assertHermetic(api, errors)
  })

  test(`/search Semantic on Tests, the index down: the fallback banner — ${theme}`, async ({ page }) => {
    const world = searchWorld({ indexStatus: INDEX_NOT_CONFIGURED, semantic: semanticAnswer('semantic_unavailable') })
    const { api, errors } = await open(page, `/search?q=${encodeURIComponent('payment timeout')}&mode=semantic&scope=tests`, theme, world.handlers, world.user, h1('Search'))
    const banner = page.locator('[data-search-fallback="semantic_unavailable"]')
    await expect(banner).toHaveText(SEARCH_TEXT.fallback.semantic_unavailable)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'search-semantic-fallback', theme, banner)
    assertHermetic(api, errors)
  })

  test(`/search with filters, an ignored token and unsupported kinds: the command bar's chips and notes — ${theme}`, async ({ page }) => {
    const world = searchWorld({ global: syntaxGlobal() })
    const { api, errors } = await open(page, `/search?q=${encodeURIComponent(SYNTAX_REGION_QUERY)}&scope=all`, theme, world.handlers, world.user, h1('Search'))
    await expect(page.locator('[data-search-notes] li')).toHaveCount(2)
    await expect(page.locator('[data-search-chip]')).toHaveCount(2)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'search-syntax-chips', theme, page.locator('section[aria-label="Search"]'))
    assertHermetic(api, errors)
  })

  test(`a failed result's Similar failures tab — ${theme}`, async ({ page }) => {
    const world = similarWorld()
    const { api, errors } = await open(page, `${TEST_CASE_PATH}?tab=similar`, theme, world.handlers, searchWorld().user, h1(TEST_CASE_NAME))
    const panel = page.locator('[data-test-case-tab="similar"]')
    await expect(panel.getByRole('link')).toHaveCount(5)
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'test-similar-failures', theme, panel)
    assertHermetic(api, errors)
  })

  test(`Settings › AI: the Embedding card while a re-embed runs — ${theme}`, async ({ page }) => {
    const world = embeddingWorld({ index: INDEX_BUILDING, pollsUntilDone: 1_000 })
    const { api, errors } = await open(page, '/settings/ai', theme, world.handlers, ADMIN, h1('AI configuration'))
    const card = settingsCard(page, 'Embedding')
    await expect(card.locator('[data-embedding-index]')).toContainText('Test results 1,200 / 2,290')
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'ai-config-embedding-card', theme, card)
    assertHermetic(api, errors)
  })

  test(`Settings › Data & storage: the ChromaDB card with the prefix demo in use — ${theme}`, async ({ page }) => {
    const demo = { ...INDEX_MINILM_IN_SYNC, active: { ...INDEX_MINILM_IN_SYNC.active, prefix: 'demo' }, configured: { ...INDEX_MINILM_IN_SYNC.configured, prefix: 'demo' } }
    const world = embeddingWorld({ index: demo, storedPrefix: 'demo' })
    const { api, errors } = await open(page, '/settings/storage', theme, world.handlers, ADMIN, h1('Data & storage'))
    const card = settingsCard(page, 'ChromaDB (Vector Store)')
    await expect(card).toContainText('In use: collections start with “demo_”.')
    await networkQuiet(page, api)
    await blur(page)
    await visualRegion(page, 'storage-chroma-card', theme, card)
    assertHermetic(api, errors)
  })

  test.describe(`Settings › Data & storage: the suite membership cutover card — ${theme}`, () => {
    // W25a HYG-04: the card is near the page's end (below the fold at 800 px), so the tall viewport keeps it on
    // screen with nothing scrolled, as `visualRegion` requires. Only the viewport changes here (the file's PINNED
    // launch options cannot be re-used in a group).
    test.use({ viewport: PINNED_TALL.viewport })

    test(`day 4 of 7 after a deploy: a diffs day, four clean days, two dates never run — ${theme}`, async ({ page }) => {
      const world = embeddingWorld({ index: INDEX_MINILM_IN_SYNC })
      const { api, errors } = await open(page, '/settings/storage', theme, world.handlers, ADMIN, h1('Data & storage'))
      const card = page.locator('[data-suite-parity]')
      await expect(card.locator('[data-parity-status-line]')).toHaveText('Day 4 of 7 with no differences.')
      await expect(card.locator('[data-parity-day]')).toHaveCount(7)
      await expect(card.locator('[data-day-kind="not_run"]')).toHaveText(['Sun 13 SepNot run', 'Sat 12 SepNot run'])
      await expect(card.locator('[data-day-kind="diffs"]')).toContainText('12 differences · 340 expected')
      await networkQuiet(page, api)
      // Nothing in the card is cut at 1280 (every result cell truncates rather than wraps).
      const cut = await card.locator('.truncate').evaluateAll((els) => els.filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent))
      expect(cut, 'truncated text in the cutover card').toEqual([])
      await blur(page)
      await visualRegion(page, 'storage-suite-parity-card', theme, card)
      assertHermetic(api, errors)
    })

    test(`W25d: ready for the cutover, the inline confirmation open — ${theme}`, async ({ page }) => {
      const world = embeddingWorld({ index: INDEX_MINILM_IN_SYNC, parity: 'ready' })
      const { api, errors } = await open(page, '/settings/storage', theme, world.handlers, ADMIN, h1('Data & storage'))
      const card = page.locator('[data-suite-parity]')
      await expect(card.locator('[data-parity-status-line]')).toHaveText('Ready for the cutover: 7 clean days in a row.')
      await expect(card.locator('[data-day-kind="clean"]')).toHaveCount(7)
      const compare = card.getByRole('button', { name: 'Compare now', exact: true })
      const cutOverNow = card.getByRole('button', { name: 'Cut over now', exact: true })
      await cutOverNow.click()
      const confirm = card.locator('[data-parity-confirm]')
      await expect(confirm.locator('p')).toHaveText([
        'Stop writing the old suite-membership tables and read the test catalog from now on?',
        'Reversible until the old tables are dropped in the next release.',
      ])
      await expect(confirm.getByRole('button')).toHaveText(['Cut over', 'Cancel'])
      await networkQuiet(page, api)
      // Both header buttons on ONE row at 1280; the confirmation's lines on one line each; nothing cut.
      const [a, b] = await Promise.all([compare.boundingBox(), cutOverNow.boundingBox()])
      expect(a && b && Math.abs(a.y + a.height / 2 - (b.y + b.height / 2)) < 1, 'Compare now and Cut over now share a row').toBe(true)
      const wrapped = await confirm.locator('p').evaluateAll((els) =>
        els.filter((el) => { const range = document.createRange(); range.selectNodeContents(el); return range.getClientRects().length > 1 }).map((el) => el.textContent))
      expect(wrapped, 'wrapped confirmation lines').toEqual([])
      const cut = await card.locator('.truncate').evaluateAll((els) => els.filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent))
      expect(cut, 'truncated text in the cutover card').toEqual([])
      await blur(page)
      await visualRegion(page, 'storage-suite-parity-ready', theme, card)
      assertHermetic(api, errors)
    })

    test(`W25d: cut over on day 0 after 7 clean days — no button, the 7 days before the cutover — ${theme}`, async ({ page }) => {
      const world = embeddingWorld({ index: INDEX_MINILM_IN_SYNC, parity: 'cut_over' })
      const { api, errors } = await open(page, '/settings/storage', theme, world.handlers, ADMIN, h1('Data & storage'))
      const card = page.locator('[data-suite-parity]')
      await expect(card.locator('[data-parity-status-line] p')).toHaveText([
        'Cut over on Fri 18 Sep after 7 clean days.',
        'The old tables are no longer written; Test Management reads the test catalog. The comparison is retired.',
        'Cut over by admin.',
      ])
      await expect(card.getByRole('button')).toHaveCount(0)
      await expect(card.locator('[data-parity-days-heading]')).toHaveText('The 7 days before the cutover (UTC)')
      await expect(card.locator('[data-day-kind="clean"]')).toHaveCount(7)
      await expect(card.locator('[data-parity-day]').first()).toContainText('Fri 18 Sep')
      await networkQuiet(page, api)
      const wrapped = await card.locator('[data-parity-status-line] p').evaluateAll((els) =>
        els.filter((el) => { const range = document.createRange(); range.selectNodeContents(el); return range.getClientRects().length > 1 }).map((el) => el.textContent))
      expect(wrapped, 'wrapped status lines').toEqual([])
      const cut = await card.locator('.truncate').evaluateAll((els) => els.filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent))
      expect(cut, 'truncated text in the cutover card').toEqual([])
      await blur(page)
      await visualRegion(page, 'storage-suite-parity-cut-over', theme, card)
      assertHermetic(api, errors)
    })
  })

  test.describe(`Settings › Data & storage: the data of earlier versions — ${theme}`, () => {
    // TM-9: the page's last block, below the cutover card, so the viewport holds the whole page.
    test.use({ viewport: PINNED_TALL.viewport })

    test(`right after an upgrade: everything waits — ${theme}`, async ({ page }) => {
      const world = embeddingWorld({ index: INDEX_MINILM_IN_SYNC })
      const { api, errors } = await open(page, '/settings/storage', theme, world.handlers, ADMIN, h1('Data & storage'))
      const card = page.locator('[data-upgrade-data]')
      await expect(card.getByRole('button', { name: /^Bring in: / })).toHaveCount(4)
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, 'storage-data-upgrade-waiting', theme, card)
      assertHermetic(api, errors)
    })

    test(`brought in, with differences, one list open and one backfill cut off — ${theme}`, async ({ page }) => {
      const world = embeddingWorld({ index: INDEX_MINILM_IN_SYNC, upgrades: upgradeWithDifferences('2026-09-18T04:40:00Z') })
      const { api, errors } = await open(page, '/settings/storage', theme, world.handlers, ADMIN, h1('Data & storage'))
      const card = page.locator('[data-upgrade-data]')
      await card.locator('[data-upgrade-kind="test_plan_runs"]').getByRole('button', { name: 'Show differences' }).click()
      await expect(card.locator('[data-upgrade-differences] li')).toHaveCount(3)
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, 'storage-data-upgrade-differences', theme, card)
      assertHermetic(api, errors)
    })
  })

  test.describe(`Settings › Audit: the protection in the database — ${theme}`, () => {
    test(`on, and the form that turns it off — ${theme}`, async ({ page }) => {
      const handlers: ApiHandlers = [[AUDIT_PROTECTION_API, () => protectionOn('2026-09-16T09:05:00Z')], ...AUDIT_PAGE]
      const { api, errors } = await open(page, '/settings/audit', theme, handlers, ADMIN, h1('Audit dashboard'))
      const card = page.locator('[data-audit-protection]')
      await card.getByRole('button', { name: 'Turn off' }).click()
      await card.getByRole('textbox').fill('Repair of a wrong import')
      await networkQuiet(page, api)
      await blur(page)
      await visualRegion(page, 'audit-protection-turn-off', theme, card)
      assertHermetic(api, errors)
    })

    test(`switched off in the database for two kinds of records — ${theme}`, async ({ page }) => {
      const handlers: ApiHandlers = [[AUDIT_PROTECTION_API, () => protectionLifted('2026-09-16T09:05:00Z')], ...AUDIT_PAGE]
      const { api, errors } = await open(page, '/settings/audit', theme, handlers, ADMIN, h1('Audit dashboard'))
      const card = page.locator('[data-audit-protection]')
      await expect(card.locator('[data-protection-state="incomplete"]')).toBeVisible()
      await networkQuiet(page, api)
      await visualRegion(page, 'audit-protection-lifted', theme, card)
      assertHermetic(api, errors)
    })
  })
}
