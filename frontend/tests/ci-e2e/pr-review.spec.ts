import { expect, test } from '@playwright/test'
import { respond } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { BATCH, PREVIEW_API, PR_REVIEW_HANDLERS, REVIEW, REVIEW_PATH } from '../visual/production/fixtures-pr-review'

test('Review a GitLab merge request with a committed source link', async ({ page }) => {
  const url = 'https://git.example.test/acme/checkout/-/merge_requests/7'
  const blob = 'https://git.example.test/acme/checkout/-/blob/' + REVIEW.head_sha + '/src/checkout/delivery.ts#L36-38'
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({
        ...REVIEW, url, provider: 'gitlab',
        cases: [{ ...REVIEW.cases[0], evidence: [{ ...REVIEW.cases[0].evidence[0], url: blob }] }],
      })],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('region', { name: 'Merge request review' }),
  })
  await expect(page.getByRole('link', { name: 'Open merge request' })).toHaveAttribute('href', url)
  await expect(page.getByRole('link', { name: /View .+ on GitLab/ })).toHaveAttribute('href', blob)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a build report without treating it as a verified host change', async ({ page }) => {
  const path = `/api/v1/projects/${PROJECT_ID}/change-requests`
  const item = {
    id: 'build7', provider: 'ci', number: 7, repository: REVIEW.repository, title: 'Check totals',
    author_login: null, url: '', state: 'open', base_branch: 'main', head_sha: REVIEW.head_sha,
    snapshot_state: 'ready', reason: null, draft_count: 0, created_at: REVIEW.generated_at, closed_at: null,
  }
  const { api, errors } = await openRollout(page, '/test-management?tab=pull-requests', {
    handlers: [
      [path, () => ({ items: [item], total: 1 })],
      [`${path}/build7`, () => ({
        ...item, retry: null, runs: [], more_runs: false, more_snapshots: false,
        snapshots: [{ id: 's1', state: 'ready', head_sha: item.head_sha, attempt: 1, created_at: item.created_at,
          is_fork: true }],
      })],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('table', { name: 'Project pull requests' }),
  })
  await expect(page.getByText('Build report · Unverified')).toBeVisible()
  await page.getByRole('button', { name: /#7 Check totals/ }).click()
  const panel = page.getByRole('region', { name: 'Details for pull request #7' })
  await expect(panel.getByText(/Reported by the build/)).toBeVisible()
  await expect(panel.getByRole('link')).toHaveCount(0)
  await expect(panel.getByText(/Fork/)).toHaveCount(0)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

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
  await expect(page.getByRole('link', { name: 'Open #7 on GitHub' })).toHaveAttribute(
    'href', 'https://github.com/acme/checkout/pull/7',
  )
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

test('Review PR measures by period without showing invented results', async ({ page }) => {
  const small = { count: 1, total: 4, samples: 4, minimum: 10, percent: null }
  const trust = ['agent', 'person', 'unknown'].map(authorship => ({
    authorship, accepted: small, caught_faults: small, confirmed: small,
    removed: small, rejected_later: small, post_merge: small, linked_defects: 1,
  }))
  const path = `/api/v1/projects/${PROJECT_ID}/change-requests`
  const { api, errors } = await openRollout(page, '/test-management?tab=pull-requests', {
    handlers: [
      [path, () => ({ items: [], total: 0 })],
      [`${path}/measures`, ({ route }) => new URL(route.request().url()).searchParams.get('days') === '7'
        ? { days: 7, acceptance_percent: null, rejection_reasons: {}, cost_usd: null, unreviewed_prs: null }
        : { days: 30, acceptance_percent: 25, accepted: 1, rejected: 3, acceptance_limit: 55,
          trust, below_limit: true, rejection_reasons: { 'not relevant': 3 }, median_review_seconds: 240,
          cost_usd: 0.014, cost_basis: 'estimated', unreviewed_prs: 2 }],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('button', { name: 'Review measures' }),
  })
  await page.getByRole('button', { name: 'Review measures' }).click()
  const panel = page.getByRole('region', { name: 'Draft review measures' })
  await expect(panel.getByRole('alert')).toContainText('55%')
  await expect(panel.getByText('4 min')).toBeVisible()
  await expect(panel.getByText('$0.014')).toBeVisible()
  await panel.getByText('Trust report by PR author').click()
  const table = panel.getByRole('table', { name: 'Trust report by PR author' })
  await expect(table).toContainText('Too few samples')
  await expect(table).not.toContainText('%')
  await panel.getByLabel('Period').selectOption('7')
  await expect(panel.getByText('No data')).toHaveCount(5)
  await expect(panel.getByRole('alert')).toHaveCount(0)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a saved PR from a project-specific GitHub draft comment link', async ({ page }) => {
  const { api, errors } = await openRollout(page,
    `/test-management?tab=pull-requests&project=${PROJECT_ID}&prBatch=${BATCH}`, {
      handlers: PR_REVIEW_HANDLERS,
      ready: p => p.getByRole('region', { name: 'Pull request review' }),
    })
  await expect(page.getByText('Awaiting decision', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(url => url.pathname + url.search === REVIEW_PATH)
  await networkQuiet(page, api)
  expect(requestsTo(api, PREVIEW_API)).toHaveLength(1)
  assertHermetic(api, errors)
})

test('Review a saved PR after merge with retained work and changed citations', async ({ page }) => {
  const merge = 'https://github.com/acme/checkout/commit/' + 'c'.repeat(40)
  const [pending, accepted] = REVIEW.cases
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({
        ...REVIEW, older_commit: true, state: 'merged', merge_url: merge,
        cases: [pending, { ...accepted, cited_lines_changed: true, status: 'needs_update' }],
      })],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('link', { name: 'Merge commit' }),
  })
  const panel = page.getByRole('region', { name: 'Pull request review' })
  await expect(panel.getByRole('link', { name: 'Merge commit' })).toHaveAttribute('href', merge)
  await expect(panel.getByText('Based on an older commit')).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Accept', exact: true })).toBeVisible()
  await panel.getByLabel('Drafts (2)').selectOption({ index: 1 })
  await expect(panel.getByText('Based on an older commit')).toHaveCount(0)
  await expect(panel.getByText('Needs update')).toBeVisible()
  await expect(panel.getByText(/Cited lines changed/)).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a saved PR, accept selected intent drafts and reject an observation with a reason', async ({ page }) => {
  const root = PREVIEW_API.replace(/\/preview$/, '')
  const [observed, second] = REVIEW.cases
  const intent = { ...second, disposition: 'pending', evidence: observed.evidence, bulk_eligible: true }
  const writes: unknown[] = []
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({ ...REVIEW, cases: [
        writes.length > 1 ? { ...observed, disposition: 'rejected', pr_rejection_reason: 'already covered' } : observed,
        writes.length ? second : intent,
      ] })],
      [`${root}/accept`, ({ route }) => {
        writes.push(route.request().postDataJSON())
        return [{ id: intent.id }]
      }, 'POST'],
      [`${root}/cases/${observed.id}/reject`, ({ route }) => {
        writes.push(route.request().postDataJSON())
        return respond(204)
      }, 'POST'],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('button', { name: 'Select drafts' }),
  })
  const review = page.getByRole('region', { name: 'Pull request review' })
  await review.getByRole('button', { name: 'Select drafts' }).click()
  await expect(review.getByRole('checkbox')).toHaveCount(1)
  await review.getByRole('checkbox', { name: intent.title }).check()
  await review.getByRole('button', { name: 'Accept selected (1)' }).click()
  await expect(review.getByRole('option', { name: /· Accepted$/ })).toHaveCount(1)
  await review.getByRole('button', { name: 'Reject' }).click()
  await expect(review.getByRole('button', { name: 'Confirm rejection' })).toBeDisabled()
  await review.getByLabel('Rejection reason').selectOption('already covered')
  await review.getByLabel('Comment (optional)').fill('See the checkout suite.')
  await review.getByRole('button', { name: 'Confirm rejection' }).click()
  await expect(review.getByText('· already covered')).toBeVisible()
  const saved = page.waitForResponse(response => new URL(response.url()).pathname === PREVIEW_API && response.ok())
  await page.reload()
  await saved
  await expect(review.getByText('· already covered')).toBeVisible()
  expect(writes).toEqual([
    { case_ids: [intent.id], expected_versions: { [intent.id]: 1 } },
    { expected_version: 1, reason: 'already covered', comment: 'See the checkout suite.' },
  ])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a saved PR test file and require fresh results after an edit', async ({ page }) => {
  const tc = REVIEW.cases[1]
  const path = `/api/v1/test-management/cases/${tc.id}/generated-tests`
  const file = {
    id: 'one', case_id: tc.id, path: 'tests/test_shipping.py', content: 'def test_shipping():\n    assert fee(50) == 0',
    language: 'python', framework: 'pytest', revision: 2, head_sha: REVIEW.head_sha, state: 'ready', can_review: true,
    checks: { discovery: 'passed', stability: 'passed', mutation: 'passed', added_value: 'passed',
      caught: ['M1', 'M2'], missed: ['M3'], additional: ['M2'] },
  }
  const content = file.content.replace('50', '51')
  const writes: unknown[] = []
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({ ...REVIEW, cases: [tc] })],
      [path, () => [file]],
      [path + '/job', () => ({ state: 'idle', token: 'review', can_generate: true, fork: true })],
      [path + '/job', ({ route }) => {
        writes.push(route.request().postDataJSON())
        return { state: 'queued', token: null }
      }, 'POST'],
      [path + '/one/review', ({ route }) => {
        writes.push(route.request().postDataJSON())
        return { ...file, content, state: 'pending', revision: 3, checks: {
          discovery: 'not_checked', stability: 'not_checked', mutation: 'not_checked', added_value: 'not_checked',
          caught: [], missed: [], additional: [],
        } }
      }, 'POST'],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('region', { name: 'Pull request review' }),
  })
  await page.getByRole('button', { name: 'Show generated tests' }).click()
  const panel = page.getByRole('region', { name: 'Generated test files' })
  await expect(panel.getByText('Test files for ' + tc.title)).toBeVisible()
  await expect(panel.getByText('Passed')).toHaveCount(4)
  await panel.getByRole('button', { name: 'Edit file' }).click()
  await panel.getByRole('textbox').fill(content)
  await panel.getByRole('button', { name: 'Save edit' }).click()
  await expect(panel.getByText('Not checked')).toHaveCount(4)
  await expect(panel.getByText(/assert fee\(51\)/)).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Accept file' })).toBeDisabled()
  await panel.getByRole('button', { name: 'Recheck saved file' }).click()
  await expect(panel.getByText(/Queued for isolated checks/)).toBeVisible()
  expect(writes).toEqual([{ revision: 2, action: 'edit', content },
    { action: 'recheck', file_id: 'one', revision: 3, token: 'review' }])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a saved PR possible bug against its intent and dismiss it without filing a defect', async ({ page }) => {
  const tc = REVIEW.cases[1]
  const path = `/api/v1/test-management/cases/${tc.id}/generated-tests`
  const file = {
    id: 'possible', case_id: tc.id, path: 'tests/test_shipping.py', content: 'def test_shipping():\n    assert fee(50) == 0',
    language: 'python', framework: 'pytest', revision: 2, head_sha: REVIEW.head_sha, base_sha: '0123456789abcdef',
    state: 'possible_bug', can_review: true,
    intent: { kind: 'ticket', source: 'QA-1', first_line: 1, last_line: 1, excerpt: 'Shipping is free at 50.' },
    checks: { discovery: 'passed', stability: 'failed', mutation: 'not_checked', added_value: 'not_checked',
      caught: [], missed: [], additional: [], bug: { base_result: 'passed', decision: null, defect_id: null } },
  }
  const writes: unknown[] = []
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({ ...REVIEW, cases: [tc] })],
      [path, () => [file]],
      [path + '/job', () => ({ state: 'possible_bug', token: null })],
      [path + '/possible/review', ({ route }) => {
        writes.push(route.request().postDataJSON())
        return { ...file, can_review: false, revision: 3, checks: {
          ...file.checks, bug: { ...file.checks.bug, decision: 'dismissed' },
        } }
      }, 'POST'],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('region', { name: 'Pull request review' }),
  })
  await page.getByRole('button', { name: 'Show generated tests' }).click()
  const panel = page.getByRole('region', { name: 'Generated test files' })
  await expect(panel.getByText('Possible bug found')).toBeVisible()
  await expect(panel.getByText(file.intent.excerpt)).toBeVisible()
  await expect(panel.getByText(/Base commit 0123456789 · Passed/)).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Accept file' })).toHaveCount(0)
  await panel.getByRole('button', { name: 'Dismiss bug' }).click()
  expect(writes).toEqual([])
  await panel.getByRole('button', { name: 'Dismiss report' }).click()
  await expect(panel.getByText('Dismissed by a reviewer')).toBeVisible()
  expect(writes).toEqual([{ revision: 2, action: 'dismiss_bug' }])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a saved PR and hide an accepted case from agent keys', async ({ page }) => {
  const tc = REVIEW.cases[1]
  const writes: unknown[] = []
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({ ...REVIEW, can_manage_visibility: true, cases: [{ ...tc, hidden_from_agents: writes.length === 1 }] })],
      [`/api/v1/projects/${PROJECT_ID}/pr-draft-cases/${tc.id}/visibility`, ({ route }) => {
        writes.push(route.request().postDataJSON())
        return {}
      }, 'PUT'],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('region', { name: 'Pull request review' }),
  })
  await page.getByRole('button', { name: 'Hide from coding agents' }).click()
  await expect(page.getByText(/Agent keys across this project/)).toBeVisible()
  expect(writes).toEqual([])
  await page.getByRole('button', { name: 'Hide case' }).click()
  await expect(page.getByText(/Sandbox only/)).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: 'Show to coding agents' }).click()
  await page.getByRole('button', { name: 'Make visible' }).click()
  await expect(page.getByRole('button', { name: 'Hide from coding agents' })).toBeVisible()
  expect(writes).toEqual([
    { case_version: tc.version, previous: false, hidden: true },
    { case_version: tc.version, previous: true, hidden: false },
  ])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Review a saved PR delivery approval for the listed files only', async ({ page }) => {
  const tc = REVIEW.cases[1]
  const path = `/api/v1/test-management/cases/${tc.id}/generated-tests`
  const file = {
    id: 'one', case_id: tc.id, path: 'tests/test_shipping.py', content: 'def test_shipping():\n    assert fee(50) == 0',
    language: 'python', framework: 'pytest', revision: 3, head_sha: REVIEW.head_sha, state: 'accepted', can_review: false,
    checks: { discovery: 'passed', stability: 'passed', mutation: 'passed', added_value: 'passed',
      caught: ['M1'], missed: [], additional: ['M1'] },
  }
  const writes: unknown[] = []
  const { api, errors } = await openRollout(page, REVIEW_PATH, {
    handlers: [
      [PREVIEW_API, () => ({ ...REVIEW, cases: [tc] })],
      [path, () => [file]],
      [path + '/job', () => ({ state: 'disabled' })],
      [path + '/one/delivery', () => ({
        digest: 'approved-set', paths: [file.path, 'tests/test_cost.py'], message: 'Authorize the two test files?',
      })],
      [path + '/one/delivery', ({ route }) => {
        writes.push(route.request().postDataJSON())
        return { message: 'Send this approval ID to your delivery operator.', approval_id: 'approval-1' }
      }, 'POST'],
      ...PR_REVIEW_HANDLERS,
    ],
    ready: p => p.getByRole('region', { name: 'Pull request review' }),
  })
  await page.getByRole('button', { name: 'Show generated tests' }).click()
  const panel = page.getByRole('region', { name: 'Generated test files' })
  await expect(panel.getByRole('button', { name: 'Download patch' })).toBeVisible()
  await panel.getByRole('button', { name: 'Review draft PR delivery' }).click()
  await expect(panel.getByText('tests/test_cost.py')).toBeVisible()
  expect(writes).toEqual([])
  await panel.getByRole('button', { name: 'Authorize delivery' }).click()
  await expect(panel.getByText('approval-1')).toBeVisible()
  expect(writes).toEqual([{ revision: 3, digest: 'approved-set' }])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})
