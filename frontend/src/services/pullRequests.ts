import { getData, postData, putData } from './http'
import { learnsSignatureRule } from './signatureRule'
import type { ManagedTestCaseUpdateBody, TestSignatureInput } from '@/types/test-management'

export type Authorship = 'agent' | 'person' | 'unknown'

export interface PullRequest {
  authorship?: Authorship
  authorship_reason?: string
  authorship_description?: string
  id: string
  provider: string
  repository: string
  number: number
  title: string
  author_login: string | null
  url: string
  state: 'open' | 'closed' | 'draft' | 'merged'
  head_sha: string
  base_branch: string
  created_at: string
  closed_at: string | null
  snapshot_state: string
  reason: string | null
  draft_count: number
}

export interface PullRequestCaseLink {
  id: string
  title: string
}

export interface PullRequestDetail extends PullRequest {
  can_correct?: boolean
  retry: { snapshot_id: string; revision: number } | null
  snapshots: {
    id: string
    head_sha: string
    base_sha: string
    state: string
    reason: string | null
    attempt: number
    latest_batch_id?: string | null
    latest_batch_attempt?: number | null
    is_fork: boolean
    duplicate_count?: number
    duplicates?: PullRequestCaseLink[]
    similar_cases?: { draft: PullRequestCaseLink; existing: PullRequestCaseLink }[]
    created_at: string
  }[]
  runs: {
    id: string
    build_number: string
    commit_hash: string | null
    status: string
    created_at: string
  }[]
  more_snapshots: boolean
  more_runs: boolean
}

export interface ChangeEvidence {
  id: string
  scope: 'case' | 'behaviour'
  kind: string
  source: string
  first_line: number
  last_line: number
  side: 'base' | 'head' | null
  commit_sha: string
  excerpt: string
  url: string | null
}

export interface ReviewedDraft {
  id: string
  title: string
  description: string | null
  objective: string | null
  preconditions: string | null
  test_data: string | null
  steps: { action: string; expected_result: string | null }[] | null
  expected_result: string | null
  feature_area: string | null
  test_type: string
  priority: string
  severity: string
  tags: string[] | null
  version: number
  status: string
  disposition: 'pending' | 'accepted' | 'rejected' | 'retired' | 'in_lifecycle'
  cited_lines_changed: boolean
  observation: boolean
  hidden_from_agents?: boolean
  pr_delivery_started?: boolean
  bulk_eligible: boolean
  pr_rejection_reason: string | null
  pr_decided_at: string | null
  confidence_note: string | null
  change_type: string | null
  similar_id: string | null
  similar_title: string | null
  evidence: ChangeEvidence[]
}

export interface PullRequestPreview {
  provider?: string
  batch_id: string
  can_decide: boolean
  can_manage_visibility?: boolean
  rejection_reasons: string[]
  project_id: string
  number: number
  repository: string
  title: string
  state: string
  url: string | null
  head_sha: string
  older_commit: boolean
  merge_url: string | null
  attempt: number
  generated_at: string
  previous_batch_id: string | null
  next_batch_id: string | null
  cases: ReviewedDraft[]
  reason: string | null
  duplicate_count: number
  omissions: { path: string | null; reason: string; count: number }[]
  omission_total: number
  manifest_available: boolean
}

const path = (projectId: string) => `/api/v1/projects/${projectId}/change-requests`

export const pageSize = 20

export interface TrustRate {
  count: number
  total: number
  samples: number
  minimum: number
  percent: number | null
}

export interface TrustGroup {
  authorship: Authorship
  accepted: TrustRate
  caught_faults: TrustRate
  confirmed: TrustRate
  removed: TrustRate
  rejected_later: TrustRate
  post_merge: TrustRate
  linked_defects: number
}

export interface DraftMeasures {
  trust?: TrustGroup[]
  days: number
  authorship_counts?: Partial<Record<Authorship, number>>
  accepted: number
  rejected: number
  acceptance_percent: number | null
  acceptance_limit: number
  below_limit: boolean
  rejection_reasons: Record<string, number>
  median_review_seconds: number | null
  unreviewed_prs: number | null
  confirmed_bugs?: number
  dismissed_bugs?: number
  cost_usd: number | null
  cost_basis: 'reported' | 'estimated' | 'unknown' | null
}

const batchPath = (id: string) => `/api/v1/test-management/batches/${encodeURIComponent(id)}`
const draftPath = (id: string, draft: ReviewedDraft) => `${batchPath(id)}/cases/${encodeURIComponent(draft.id)}`

export const pullRequests = {
  setHidden: (projectId: string, draft: ReviewedDraft, hidden: boolean) =>
    putData<void>(`/api/v1/projects/${projectId}/pr-draft-cases/${encodeURIComponent(draft.id)}/visibility`, {
      case_version: draft.version, previous: !!draft.hidden_from_agents, hidden,
    }, { suppressToast: true }),
  measures: (projectId: string, days: number) =>
    getData<DraftMeasures>(`${path(projectId)}/measures`, { params: { days }, suppressToast: true }),
  acceptDraft: (batchId: string, draft: ReviewedDraft, edit?: ManagedTestCaseUpdateBody) =>
    postData(`${draftPath(batchId, draft)}/accept`, {
      expected_version: draft.version, case_edit: edit,
    }, { suppressToast: true }),
  rejectDraft: (batchId: string, draft: ReviewedDraft, reason: string, comment: string, signature?: TestSignatureInput) =>
    learnsSignatureRule(postData(`${draftPath(batchId, draft)}/reject`, {
      expected_version: draft.version, reason, comment: comment.trim() || undefined, signature,
    }, { suppressToast: true })),
  acceptDrafts: (batchId: string, drafts: ReviewedDraft[]) =>
    postData<{ id: string }[]>(`${batchPath(batchId)}/accept`, {
      case_ids: drafts.map(c => c.id), expected_versions: Object.fromEntries(drafts.map(c => [c.id, c.version])),
    }, { suppressToast: true }),
  preview: (projectId: string, batchId: string, offset: number) =>
    getData<PullRequestPreview>(`${batchPath(batchId)}/preview`, {
      params: { project_id: projectId, omitted_offset: offset },
      suppressToast: true,
    }),
  generate: (projectId: string, id: string, retry: NonNullable<PullRequestDetail['retry']>) =>
    postData<{ attempt: number }>(`${path(projectId)}/${id}/generate`, retry),
  correct: (projectId: string, id: string, payload: {
    head: string; previous: Authorship; previous_reason: string; label: Authorship
  }) => postData<void>(`${path(projectId)}/${id}/authorship`, payload, { suppressToast: true }),
  list: (projectId: string, q: string, state: string, snapshotState: string, page: number, authorship = '') =>
    getData<{ items: PullRequest[]; total: number; git_provider?: string }>(path(projectId), {
      params: {
        authorship: authorship || undefined, q: q || undefined, state: state || undefined, snapshot_state: snapshotState || undefined,
        offset: (page - 1) * pageSize, limit: pageSize,
      },
    }),
  detail: (projectId: string, id: string, snapshots: number, runs: number) =>
    getData<PullRequestDetail>(`${path(projectId)}/${id}`, {
      params: { snapshot_offset: snapshots, run_offset: runs, limit: pageSize },
    }),
}
