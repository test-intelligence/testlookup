/**
 * TM-9: "Data from earlier versions" on `/settings/storage`, hermetic. An administrator brings in what an upgrade left,
 * kind by kind, and compares old and new; what cannot be started says why in the card; a QA lead sees no card and the
 * page asks nothing for one.
 *
 * Harness: `tests/lib/production-pages.ts` (fail closed, pinned clock). Fixtures: `fixtures-search.ts`
 * (`embeddingWorld`) and `src/test/dataUpgradeMocks.ts`.
 */
import { expect, test, type Page } from '@playwright/test'
import { watchNativeDialogs } from '../lib/inPage'
import { assertHermetic, openProductionPage, respond, type ApiHandlers } from '../lib/production-pages'
import { expectNoHorizontalOverflow, networkQuiet, requestsTo } from '../lib/rollout'
import { upgradeDone, upgradeWaiting } from '../../src/test/dataUpgradeMocks'
import { NOW, PROJECT_ID } from '../visual/production/fixtures'
import { ADMIN, DATA_UPGRADES_API, embeddingWorld, INDEX_MINILM_IN_SYNC, QA_LEAD } from '../visual/production/fixtures-search'

test.use({ viewport: { width: 1280, height: 1000 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const MAINTENANCE = '/api/v1/admin/maintenance'
const QUEUED = { queued: true, task_id: 'task-1', task_name: 'x' }

/** A server whose worker finishes at once: the next read after a POST shows the result. */
async function open(page: Page, { user = ADMIN, queueDown = false }: { user?: typeof ADMIN; queueDown?: boolean } = {}) {
  watchNativeDialogs(page)
  const at = NOW.toISOString()
  const posts: string[] = []
  let kinds = upgradeWaiting()
  const done = upgradeDone(at)
  const post = (path: string, apply: () => void): ApiHandlers[number] => [
    `${MAINTENANCE}/${path}`,
    (request) => {
      posts.push(`${path}${new URL(request.url, 'http://x').search}`)
      if (queueDown) return respond(503, { detail: 'The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.' })
      apply()
      return QUEUED
    },
    'POST',
  ]
  const bringIn = (name: string) => () => {
    kinds = kinds.map((kind, i) => (kind.name === name ? { ...kind, waiting: 0, last_copy: done[i].last_copy } : kind))
  }
  const handlers: ApiHandlers = [
    [DATA_UPGRADES_API, () => kinds],
    post('backfill-test-plan-runs', bringIn('test_plan_runs')),
    post('backfill-test-plan-baselines', bringIn('test_plan_history')),
    post('backfill-test-strategy-baselines', bringIn('test_strategy_history')),
    post('backfill-requirements', bringIn('requirements')),
    post('data-upgrades/check', () => { kinds = kinds.map((kind, i) => ({ ...kind, last_check: done[i].last_check })) }),
    ...embeddingWorld({ index: INDEX_MINILM_IN_SYNC }).handlers,
  ]
  const opened = await openProductionPage(page, '/settings/storage', {
    theme: 'signal', now: NOW, me: user, user, projectId: PROJECT_ID, handlers,
    ready: (p) => p.getByRole('heading', { level: 1, name: 'Data & Storage' }),
  })
  return { ...opened, posts, card: page.locator('[data-upgrade-data]') }
}

test('an administrator brings everything in and compares, without leaving the page', async ({ page }) => {
  const { api, errors, posts, card } = await open(page)
  for (const [title, status] of [
    ['Test plan results', '24 of 30 plans to bring in.'],
    ['Test plan history', '30 of 30 plans to bring in.'],
    ['Test strategy history', '6 of 6 strategies to bring in.'],
    ['Requirements', '226 of 226 links to bring in.'],
  ]) {
    const row = card.getByRole('listitem').filter({ hasText: `${title}.` })
    await expect(row).toContainText(status)
    await row.getByRole('button', { name: `Bring in: ${title}` }).click()
    await expect(row).toContainText('Nothing left to bring in.')
    await expect(row.getByRole('button')).toHaveCount(0)
  }
  expect(posts).toEqual([
    'backfill-test-plan-runs?dry_run=false', 'backfill-test-plan-baselines?dry_run=false',
    'backfill-test-strategy-baselines?dry_run=false', 'backfill-requirements?dry_run=false',
  ])
  await expect(card).toContainText('1,044 results, for 80 only the latest result is known.')

  await expect(card.getByText('Not compared yet.')).toHaveCount(4)
  await card.getByRole('button', { name: 'Compare now' }).click()
  await expect(card.getByText('no differences in')).toHaveCount(4)
  await expect(card.getByRole('button', { name: 'Compare now' })).toBeEnabled()
  expect(posts.at(-1)).toBe('data-upgrades/check')

  await expectNoHorizontalOverflow(page)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('a start that the server refuses says why, in the card', async ({ page }) => {
  const { api, card } = await open(page, { queueDown: true })
  const button = card.getByRole('button', { name: 'Bring in: Requirements' })
  await button.click()
  await expect(card.locator('[data-upgrade-problem]')).toHaveText(
    'The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.',
  )
  await expect(button).toBeEnabled()
  await expect(page.getByText(/status code/)).toHaveCount(0)
  await networkQuiet(page, api)
})

test('a QA lead sees no card, and the page asks nothing for it', async ({ page }) => {
  const { api, errors, card } = await open(page, { user: QA_LEAD })
  await networkQuiet(page, api)
  await expect(card).toHaveCount(0)
  expect(requestsTo(api, DATA_UPGRADES_API)).toEqual([])
  assertHermetic(api, errors)
})
