import { getData, postData, putData } from './http'

export type GitProvider = 'github' | 'gitlab' | 'bitbucket_cloud' | 'bitbucket_dc'

export interface DraftSettingsUpdate {
  git_provider?: GitProvider
  target: string | null
  enabled: boolean
  comment_enabled: boolean
  max_cases: number
  acceptance_limit: number
  excluded_paths: string[]
  agent_accounts?: string[]
  excluded_bots: string[]
}

export interface DraftSettings extends DraftSettingsUpdate {
  repository: string | null
  auth_kind: 'pat' | 'app' | null
  provider: string | null
  model: string | null
  model_warning: boolean
  webhook_path: string
  webhook_configured: boolean
  legacy_webhook?: boolean
  active_elsewhere?: boolean
  blockers: string[]
  can_edit: boolean
}

const path = (projectId: string) => `/api/v1/projects/${projectId}/change-request-settings`

export const prDraftSettingsService = {
  get: (projectId: string, host: GitProvider = 'github') => getData<DraftSettings>(
    path(projectId) + (host === 'github' ? '' : `?git_provider=${host}`),
  ),
  update: (projectId: string, body: DraftSettingsUpdate) => putData<DraftSettings>(path(projectId), body),
  rotate: (projectId: string, target: string, host: GitProvider = 'github', legacy = false) =>
    postData<{ secret: string }>(`${path(projectId)}/webhook-secret`, { target, git_provider: host, mode: legacy ? 'legacy' : 'signed' }),
  test: (projectId: string, target: string, host: GitProvider = 'github') =>
    postData<{ success: boolean; message: string }>(`${path(projectId)}/test`, { target, git_provider: host }),
}
