import { api } from './api'

export type McpWriteApprovalReview = {
  approval_id: string
  project_id: string
  action: string
  action_title: string
  argument_digest: string
  status: 'pending' | 'approved' | 'rejected' | 'expired' | 'consumed' | 'executed' | 'failed'
  expires_at: string
  arguments: Record<string, unknown>
  /** What the action is about, by its name. The server reads it; it is never a name the assistant sent. */
  target?: string | null
  /** What kind of thing the target is: "Test", "Release", "Run"… */
  target_kind?: string | null
  /** The stored values an edit replaces, as raw data: only for actions that name their target by id. */
  current?: Record<string, unknown> | null
  /** The request as one sentence, with names in place of ids. */
  summary?: string | null
  project_name?: string | null
  /** The rows of the before and after table. `null` means there is no value. */
  changes?: McpWriteApprovalChange[] | null
  requested_by?: McpWriteApprovalRequester | null
  requested_at?: string | null
  /** Seconds until `expires_at`, measured on the server: the browser's clock is not trusted for the countdown. */
  seconds_left?: number | null
  /** How long a person has to approve, and how long the assistant then has to carry the change out. */
  approve_window_seconds?: number | null
  carry_out_window_seconds?: number | null
}

export type McpWriteApprovalChange = { field: string; before: string | null; after: string | null }

export type McpWriteApprovalRequester = {
  name: string
  username?: string | null
  /** In words: "the API key “Claude Desktop”", "the connected assistant “ChatGPT”". */
  via?: string | null
  client_name?: string | null
  credential_kind?: string | null
}

export async function getMcpWriteApproval(id: string): Promise<McpWriteApprovalReview> {
  const response = await api.get<McpWriteApprovalReview>(
    `/api/v1/mcp/write-approvals/${encodeURIComponent(id)}/review`,
    { suppressToast: true },
  )
  return response.data
}

export async function decideMcpWriteApproval(
  id: string,
  decision: 'approved' | 'rejected',
  code?: string,
): Promise<McpWriteApprovalReview> {
  const response = await api.post<McpWriteApprovalReview>(
    `/api/v1/mcp/write-approvals/${encodeURIComponent(id)}/decision`,
    decision === 'approved' ? { decision, code } : { decision },
    { suppressToast: true },
  )
  return response.data
}
