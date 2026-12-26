/**
 * OAuth sign-in for assistants: the consent page's two calls and the "Connected assistants" list.
 *
 * Every call answers 404 while `MCP_OAUTH_ENABLED` is off. The callers show their own failures, so no toast is raised.
 */
import type { AuthorizationRequest } from '@/utils/oauthRequest'
import { deleteData, getData, postData } from './http'

export type OAuthScope = 'project:read' | 'project:write' | 'ai'

export interface ConsentDetails {
  client_name: string
  /** The host the client's identity comes from; null for one an administrator registered. */
  client_host: string | null
  redirect_host: string
  redirect_is_loopback: boolean
  resource: string
  account: string
  account_name: string | null
  projects: { id: string; name: string }[]
  scopes: string[]
  access_ends_after_days: number
  mfa_required: boolean
}

/** What to show, or where to send the browser when the request itself is wrong. Exactly one is set. */
export interface AuthorizationReview {
  consent: ConsentDetails | null
  redirect_to: string | null
}

export type AuthorizationDecision =
  | { decision: 'refused' }
  | { decision: 'approved'; project_id: string; scopes: string[]; mfa_code?: string; recovery_code?: string }

export interface ConnectedAssistant {
  id: string
  client_name: string
  client_host: string | null
  project_id: string
  project_name: string
  scopes: string[]
  resource: string
  resource_host: string
  approved_at: string
  expires_at: string
  last_used_at: string | null
  client_address: string | null
  user_agent: string | null
}

const QUIET = { suppressToast: true }

export const reviewAuthorization = (request: AuthorizationRequest) =>
  postData<AuthorizationReview, AuthorizationRequest>('/api/v1/oauth/authorize/review', request, QUIET)

export const decideAuthorization = (request: AuthorizationRequest, answer: AuthorizationDecision) =>
  postData<{ redirect_to: string }, AuthorizationRequest & AuthorizationDecision>(
    '/api/v1/oauth/authorize/decision',
    { ...request, ...answer },
    QUIET,
  )

export const listConnectedAssistants = () =>
  getData<{ connections: ConnectedAssistant[] }>('/api/v1/oauth/grants', QUIET).then(({ connections }) => connections)

export const disconnectAssistant = (id: string) =>
  deleteData(`/api/v1/oauth/grants/${encodeURIComponent(id)}`, QUIET)
