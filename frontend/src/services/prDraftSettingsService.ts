import { getData, postData, putData } from './http'

export interface DraftSettingsUpdate {
  target: string | null
  enabled: boolean
  comment_enabled: boolean
  max_cases: number
  acceptance_limit: number
  excluded_paths: string[]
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
  blockers: string[]
  can_edit: boolean
}

const path = (projectId: string) => `/api/v1/projects/${projectId}/change-request-settings`

export const prDraftSettingsService = {
  get: (projectId: string) => getData<DraftSettings>(path(projectId)),
  update: (projectId: string, body: DraftSettingsUpdate) => putData<DraftSettings>(path(projectId), body),
  rotate: (projectId: string, target: string) =>
    postData<{ secret: string }>(`${path(projectId)}/webhook-secret`, { target }),
  test: (projectId: string, target: string) =>
    postData<{ success: boolean; message: string }>(`${path(projectId)}/test`, { target }),
}
