/**
 * TM-2 E4, TM-4 A2 — background exports of test cases, their version history
 * and the audit trail.
 *
 * A direct export holds 10,000 cases (50,000 versions or audit entries); above that the server
 * answers 422 `export_too_large` and the same selection is exported as a job:
 * start it, read it until it settles, then download the file through a
 * 60-second, single-use ticket (a browser navigation cannot send the
 * Authorization header, and the file is too large to hold as a Blob).
 *
 * Every request path is written out in full (the SPA wire contract reads the
 * quoted literals). Each call suppresses the shared toast: the Export menu
 * says what happened in the server's own sentence.
 */
import { api } from '@/services/api'
import type { AuditLogFilters } from '@/services/testManagementService'

export type CaseExportKind = 'cases' | 'history' | 'audit'
export type CaseExportJobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'expired'

export interface CaseExportJob {
  id: string
  project_id: string
  kind: CaseExportKind
  format: string
  status: CaseExportJobStatus
  row_count: number | null
  bytes: number | null
  /** Set once the file can be downloaded; null before that and after it expired. */
  file_name: string | null
  /** An audit export's manifest, once it is ready. */
  manifest?: { row_count?: number; sha256?: string; seal?: { seq?: number; hash?: string } | null } | null
  error_code: string | null
  error: string | null
  requested_at: string | null
  finished_at: string | null
  expires_at: string | null
}

/** The case list's filters as the job's request body carries them. */
export interface CaseExportFilters {
  status?: string[]
  test_type?: string[]
  priority?: string[]
  search?: string
  owner?: string
  automation?: string
  requirement?: string
  /** TM-6 L1: a folder's id, or `none`. */
  folder?: string
  subfolders?: boolean
  /** TM-6 L3: `<field key>:<value>` each. */
  custom_field?: string[]
  suite_name?: string
  /** The AI drafts view sends true; false keeps the cases a person wrote. */
  ai_generated?: boolean
}

export const CASE_EXPORT_TICKET_UNAVAILABLE = 'A download link cannot be issued right now. Try again in a moment.'

/**
 * The ticket's link only when it is THIS job's same-origin ticket route, else
 * null. The link is the server's, but it becomes an href, so nothing else
 * (another origin, another path, another job) is ever navigated to.
 */
export function caseExportTicketLink(url: unknown, jobId: string): string | null {
  const prefix = `/api/v1/test-management-downloads/${jobId}?ticket=`
  if (typeof url !== 'string' || !url.startsWith(prefix)) return null
  return /^[\w\-.~%]+$/.test(url.slice(prefix.length)) ? url : null
}

/** Navigate a hidden same-origin link: the response is an attachment, so the page stays where it is. */
function followDownloadLink(href: string): void {
  const link = document.createElement('a')
  link.href = href
  link.rel = 'noopener'
  link.style.display = 'none'
  document.body.appendChild(link)
  try {
    link.click()
  } finally {
    link.remove()
  }
}

const QUIET = { suppressToast: true } as const

export const caseExportJobService = {
  /** Start an export of the cases (any member), their version history or the audit entries (QA lead) that `filters` select. */
  start: async (projectId: string, kind: CaseExportKind, format: string, filters: CaseExportFilters | AuditLogFilters): Promise<CaseExportJob> => {
    const body = { format, ...filters }
    const config = { ...QUIET, params: { project_id: projectId } }
    if (kind === 'audit') return (await api.post<CaseExportJob>('/api/v1/test-management/case-exports/audit', body, config)).data
    const response = kind === 'history'
      ? await api.post<CaseExportJob>('/api/v1/test-management/case-exports/history', body, config)
      : await api.post<CaseExportJob>('/api/v1/test-management/case-exports/cases', body, config)
    return response.data
  },

  get: async (jobId: string): Promise<CaseExportJob> =>
    (await api.get<CaseExportJob>(`/api/v1/test-management/case-exports/${jobId}`, QUIET)).data,

  /** This account's exports of the project, newest first. */
  list: async (projectId: string): Promise<CaseExportJob[]> => {
    const response = await api.get<{ items?: CaseExportJob[] }>('/api/v1/test-management/case-exports', {
      ...QUIET,
      params: { project_id: projectId },
    })
    return Array.isArray(response.data?.items) ? response.data.items : []
  },

  /** One ticket, then a navigation to its link: the browser saves the file straight to disk. */
  download: async (jobId: string): Promise<string> => {
    const response = await api.post<{ url?: unknown }>(`/api/v1/test-management/case-exports/${jobId}/download-ticket`, undefined, QUIET)
    const href = caseExportTicketLink(response.data?.url, jobId)
    if (!href) throw new Error(CASE_EXPORT_TICKET_UNAVAILABLE)
    followDownloadLink(href)
    return href
  },
}
