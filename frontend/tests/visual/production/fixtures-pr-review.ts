import type { PullRequestPreview } from '../../../src/services/pullRequests'
import type { ApiHandlers } from '../../lib/production-pages'
import { PROJECT_ID } from './fixtures'
import { TEST_CASES } from './fixtures-pages'

export const BATCH = 'be2002aa-d874-4bf2-b179-3137c0cc3734'
export const PRIOR_BATCH = '2c28db04-9414-4526-a43d-b6eea0741401'
export const REVIEW_PATH = `/test-management?tab=pull-requests&prBatch=${BATCH}`
export const PREVIEW_API = `/api/v1/test-management/batches/${BATCH}/preview`
const HEAD = 'd891c25b471e2a8b117359287612aa03afa0f75c'
const preview: PullRequestPreview = {
  can_decide: true,
  rejection_reasons: ['not relevant', 'wrong expected result', 'already covered', 'too vague', 'not testable', 'other'],
  batch_id: BATCH, project_id: PROJECT_ID, head_sha: HEAD, state: 'open', number: 7,
  title: 'Apply discounts before calculating delivery fees', repository: 'acme/checkout',
  url: 'https://github.com/acme/checkout/pull/7', older_commit: false, merge_url: null,
  generated_at: '2026-01-01T12:15:00Z', attempt: 2, previous_batch_id: PRIOR_BATCH, next_batch_id: null,
  reason: null, duplicate_count: 0, omissions: [{ path: 'web/package-lock.json', reason: 'lockfile', count: 1 }],
  omission_total: 1, manifest_available: true,
  cases: [{
    bulk_eligible: false, pr_rejection_reason: null, pr_decided_at: null, cited_lines_changed: false,
    id: '9dbbae30-29a4-41ff-813c-69f13fc2aabd', title: 'Check delivery below the free shipping threshold',
    description: 'Delivery depends on the discounted basket value.',
    objective: 'Confirm that a coupon can change delivery eligibility.',
    preconditions: 'Free delivery starts at $50.', test_data: '$55 basket, $10 coupon',
    expected_result: 'The order shows a $5 delivery fee and a $50 total.',
    steps: [
      { action: 'Add $55 of items to the basket.', expected_result: 'Delivery is free.' },
      { action: 'Apply the $10 coupon.', expected_result: 'The subtotal drops to $45.' },
    ],
    version: 1, status: 'draft', disposition: 'pending', observation: true, severity: 'major',
    feature_area: 'Checkout', tags: ['delivery'], test_type: 'functional', priority: 'high',
    confidence_note: 'Check the threshold with the product owner.', change_type: 'changed',
    similar_id: 'c602f888-7200-4803-8b74-7b665fb35f83', similar_title: 'Check delivery before discounts',
    evidence: [{
      id: 'first', scope: 'case', source: 'src/checkout/delivery.ts', kind: 'added', side: 'head',
      first_line: 36, last_line: 38, commit_sha: HEAD,
      excerpt: 'const due = subtotal - discount\nconst fee = due >= 50 ? 0 : 5\nreturn due + fee',
      url: `https://github.com/acme/checkout/blob/${HEAD}/src/checkout/delivery.ts#L36-L38`,
    }, {
      id: 'second', scope: 'behaviour', kind: 'ticket', source: 'SHOP-41', first_line: 2, last_line: 2,
      side: null, excerpt: 'Use the total after applying a coupon.', commit_sha: HEAD,
      url: `https://github.com/acme/checkout/commit/${HEAD}`,
    }, {
      id: 'third', scope: 'behaviour', kind: 'description', source: 'description', first_line: 1, last_line: 1,
      side: null, excerpt: 'Update the <strong>delivery</strong> fee.', commit_sha: HEAD,
      url: `https://github.com/acme/checkout/commit/${HEAD}`,
    }],
  }],
}

export const REVIEW: PullRequestPreview = {
  ...preview,
  cases: [...preview.cases, {
    ...preview.cases[0], title: 'Keep delivery free for a $50 subtotal', id: '8ab44be1-ee32-48f3-b6bf-1b05a68afbd1',
    disposition: 'accepted', observation: false, similar_id: null, similar_title: null, evidence: [],
  }],
}

export const PR_REVIEW_HANDLERS: ApiHandlers = [
  [PREVIEW_API, () => REVIEW],
  [`/api/v1/test-management/batches/${PRIOR_BATCH}/preview`, () => ({
    ...REVIEW, batch_id: PRIOR_BATCH, attempt: 1, older_commit: true, previous_batch_id: null,
    next_batch_id: BATCH, cases: [], reason: 'Only comments changed.',
  })],
  ...TEST_CASES,
]
