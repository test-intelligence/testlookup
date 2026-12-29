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
  /** What the action is about, in words, and the values it replaces: only for actions that name their target by id. */
  target?: string | null
  current?: Record<string, unknown> | null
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
