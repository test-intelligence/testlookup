import { getData, postData } from './http'

export interface PullRequest {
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
  retry: { snapshot_id: string; revision: number } | null
  snapshots: {
    id: string
    head_sha: string
    base_sha: string
    state: string
    reason: string | null
    attempt: number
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

const path = (projectId: string) => `/api/v1/projects/${projectId}/change-requests`

export const pageSize = 20

export const pullRequests = {
  generate: (projectId: string, id: string, retry: NonNullable<PullRequestDetail['retry']>) =>
    postData<{ attempt: number }>(`${path(projectId)}/${id}/generate`, retry),
  list: (projectId: string, q: string, state: string, snapshotState: string, page: number) =>
    getData<{ items: PullRequest[]; total: number }>(path(projectId), {
      params: {
        q: q || undefined, state: state || undefined, snapshot_state: snapshotState || undefined,
        offset: (page - 1) * pageSize, limit: pageSize,
      },
    }),
  detail: (projectId: string, id: string, snapshots: number, runs: number) =>
    getData<PullRequestDetail>(`${path(projectId)}/${id}`, {
      params: { snapshot_offset: snapshots, run_offset: runs, limit: pageSize },
    }),
}
