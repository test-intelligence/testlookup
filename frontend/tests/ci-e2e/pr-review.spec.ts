import { expect, test } from '@playwright/test'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { BATCH, PREVIEW_API, PR_REVIEW_HANDLERS, REVIEW, REVIEW_PATH } from '../visual/production/fixtures-pr-review'

test('Review a saved PR from its history, inspect pinned lines and revisit decisions', async ({ page }) => {
  const path = `/api/v1/projects/${PROJECT_ID}/change-requests`
  const item = {
    id: 'pr7', provider: 'github', number: REVIEW.number, repository: REVIEW.repository, title: REVIEW.title,
    author_login: 'octo', url: REVIEW.url, state: 'open', base_branch: 'main', head_sha: REVIEW.head_sha,
    snapshot_state: 'drafted', reason: null, draft_count: 1, created_at: REVIEW.generated_at, closed_at: null,
  }
  const { api, errors } = await openRollout(page, '/test-management?tab=pull-requests', {
    handlers: [
      [path, () => ({ items: [item], total: 1 })],
      [`${path}/pr7`, () => ({
        ...item, retry: null, runs: [], more_runs: false, more_snapshots: false,
        snapshots: [{ id: 's1', state: 'drafted', head_sha: item.head_sha, attempt: 2, created_at: item.created_at,
          latest_batch_id: BATCH, latest_batch_attempt: 2 }],
      })],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('table', { name: 'Project pull requests' }),
  })
  await page.getByRole('button', { name: /#7 Apply discounts/ }).click()
  await page.getByRole('link', { name: 'Review attempt 2' }).click()
  await expect(page).toHaveURL(url => url.pathname + url.search === REVIEW_PATH)
  const panel = page.getByRole('region', { name: 'Pull request review' })
  await expect(panel.getByText('Describes current behaviour')).toBeVisible()
  await expect(panel.getByText('Similar case exists', { exact: false })).toBeVisible()
  await expect(panel.getByText('return due + fee')).toBeVisible()
  await expect(panel.getByRole('link', { name: /View .* on GitHub/ })).toHaveAttribute('href', /delivery\.ts#L36-L38$/)
  await panel.getByRole('button', { name: /Ticket/ }).click()
  await expect(panel.getByText('Use the total after applying a coupon.')).toBeVisible()
  await panel.getByRole('button', { name: /PR description/ }).click()
  await expect(panel.getByText('Update the <strong>delivery</strong> fee.')).toBeVisible()
  await panel.getByText(/Files and excerpts left out/).click()
  await expect(panel.getByText('web/package-lock.json')).toBeVisible()
  expect(requestsTo(api, PREVIEW_API)).toHaveLength(1)
  await panel.getByRole('link', { name: 'Earlier attempt' }).click()
  await expect(panel.getByText('Only comments changed.')).toBeVisible()
  await panel.getByRole('link', { name: 'Later attempt' }).click()
  await expect(panel.getByText('Awaiting decision', { exact: true })).toBeVisible()
  await page.reload()
  await panel.getByLabel(/Drafts \(2\)/).selectOption({ index: 1 })
  await expect(panel.getByText('Accepted', { exact: true })).toBeVisible()
  await expect(panel.getByText('No verified excerpts remain for this draft.')).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
