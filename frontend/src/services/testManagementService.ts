import type { ConfirmedRequirements } from '@/types/rag-generation'
import type {
  TestCaseTransitionAction,
  AICoverageResponse,
  AIGenerateResponse,
  AIReviewResult,
  AuditLogEntry,
  DuplicateActionResult,
  DuplicateBand,
  DuplicateCandidateList,
  DuplicateCandidateStatus,
  DuplicateDetectionRunResult,
  DuplicateMergeRequest,
  ManagedTestCase,
  ManagedTestCaseListResponse,
  MyExecutionList,
  PaginatedResponse,
  TestBaseline,
  TestBaselineChange,
  TestBaselineComparison,
  TestBaselineCreate,
  TestBaselineDetail,
  TestBaselineItem,
  TestBaselineItemState,
  TestBaselinePreview,
  TestBaselineSource,
  TestEnvironment,
  TestEnvironmentType,
  TestPlanRunDefect,
  TestPlanRunDefectDraft,
  TestPlanRunDefectInput,
  TestPlanRunDetail,
  TestPlanRunFile,
  TestPlanRunAssigned,
  TestPlanRunAssignInput,
  TestPlanRunAssignOptions,
  TestPlanRunFields,
  TestPlanRunItem,
  TestPlanRunItemDetail,
  TestPlanRunLinkableDefect,
  TestPlanRunList,
  TestPlanRunReport,
  TestPlanRunResultInput,
  TestPlanRunSignOff,
  TestPlanRunStart,
  TestPlanRunStarted,
  TestCaseComment,
  TestCaseVersionDiff,
  AllowedTestCaseTransition,
  TestCaseEvidenceGapKind,
  TestCaseEvidenceGapResponse,
  SignedKind,
  TestCaseReview,
  TestCaseTransitionRequest,
  TestCaseVersion,
  TestPlan,
  TestPlanItem,
  TestPlanItemsBulkResult,
  TestPlanPinLatestResult,
  TestPlanRestoreResult,
  TestPlanVersion,
  TestPlanVersionDetail,
  TestSignature,
  TestSignatureInput,
  TestStrategy,
  TestStrategyRestoreResult,
  TestStrategyVersion,
} from '@/types/test-management'
import { api } from './api'
import { deleteData, getData, patchData, postData, putData } from './http'
import { learnsSignatureRule } from './signatureRule'

/** A video of the most the server takes, over a slow line. */
const FILE_TIMEOUT_MS = 600_000

function extractFilename(contentDisposition?: string, fallback = 'download') {
  if (!contentDisposition) return fallback
  const utf8Match = contentDisposition.match(/filename\*=UTF-8''([^;]+)/i)
  if (utf8Match?.[1]) return decodeURIComponent(utf8Match[1])
  const quotedMatch = contentDisposition.match(/filename="([^"]+)"/i)
  if (quotedMatch?.[1]) return quotedMatch[1]
  const plainMatch = contentDisposition.match(/filename=([^;]+)/i)
  if (plainMatch?.[1]) return plainMatch[1].trim()
  return fallback
}

export type CaseExportV2Format = 'xlsx-v2' | 'csv' | 'json'
export type AuditExportFormat = 'csv' | 'json'

/** The audit trail's filters (TM-4 A1). `action` repeats on the wire; `from` is inclusive, `to` exclusive (ISO date-times). */
export interface AuditLogFilters {
  entity_type?: string
  action?: string | string[]
  actor_id?: string
  entity_id?: string
  from?: string
  to?: string
}
export interface AuditLogParams extends AuditLogFilters { page?: number; size?: number }

/** What the export said about the file it wrote; `null` where the header was absent or unreadable. */
export interface AuditExportManifest {
  rows: number | null
  sha256: string | null
  sealSeq: string | null
  sealHash: string | null
}
export interface AuditExportFile { blob: Blob; fileName: string; manifest: AuditExportManifest }

/** TM-2 E2 / E3 / E5: the formats of the history, plan-result and requirement-link exports. */
export type DataExportFormat = 'csv' | 'xlsx' | 'json'

/**
 * The cases exports' query string. A list value is one key per element
 * (`status=draft&status=review_requested`), the same shape the list read sends
 * (`paramsSerializer: { indexes: null }`); `String(array)` would export as
 * `status=draft,review_requested` (W13 TCL-01).
 */
function caseExportQuery(projectId: string | null, params?: Record<string, unknown>): URLSearchParams {
  const query = new URLSearchParams()
  if (projectId) query.set('project_id', projectId)
  const keep = (v: unknown) => v != null && v !== ''
  if (params) Object.entries(params).forEach(([k, v]) => {
    if (Array.isArray(v)) v.filter(keep).forEach((item) => query.append(k, String(item)))
    else if (keep(v)) query.set(k, String(v))
  })
  return query
}

/**
 * The `detail` of a refused DOWNLOAD (a string, a `{code, message}` object, or
 * undefined when the body cannot be read). TM-2 E4 reads its `code`: a direct
 * export answering `export_too_large` is started again in the background.
 */
export async function blobErrorDetail(error: unknown): Promise<unknown> {
  const data = (error as { response?: { data?: unknown } } | null | undefined)?.response?.data
  let body: unknown = data
  if (data instanceof Blob) {
    try {
      body = JSON.parse(await data.text())
    } catch {
      return undefined
    }
  }
  return (body as { detail?: unknown } | null | undefined)?.detail
}

/**
 * The server's sentence of a refused DOWNLOAD. A `responseType: 'blob'`
 * request gets its error body as a Blob too, so the usual `detail` readers see
 * nothing: read the text, parse it, take a string `detail` (or its `message`).
 */
export async function blobErrorSentence(error: unknown, fallback: string): Promise<string> {
  const detail = await blobErrorDetail(error)
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  const message = (detail as { message?: unknown } | null | undefined)?.message
  if (typeof message === 'string' && message.trim()) return message.trim()
  return fallback
}

async function downloadFile(url: string, fallbackFilename: string) {
  const response = await api.get<Blob>(url, { responseType: 'blob' })
  const blobUrl = window.URL.createObjectURL(response.data)
  const link = document.createElement('a')
  link.href = blobUrl
  link.download = extractFilename(response.headers['content-disposition'], fallbackFilename)
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.URL.revokeObjectURL(blobUrl)
}

/** D-63: what a done transition says in its toast (past tense), never the API name. Here, in the
 *  service both the Inbox and Test management already load, so it adds no shared chunk to the eager
 *  bundle's preload map. */
export const ACTION_DONE_LABELS: Record<TestCaseTransitionAction, string> = {
  request_review: 'Review requested',
  claim_review: 'Review claimed',
  withdraw_review: 'Review withdrawn',
  unclaim: 'Review unclaimed',
  approve: 'Test case approved',
  reject: 'Test case rejected',
  request_changes: 'Changes requested',
  activate: 'Test case activated',
  flag_stale: 'Test case flagged as stale',
  revise: 'Test case reopened for revision',
  deprecate: 'Test case deprecated',
  reinstate: 'Test case reinstated',
  archive: 'Test case archived',
}

/** Written out, so that each address can be checked against the server's routes. */
const SIGNATURE_PATHS: Record<SignedKind, (id: string) => string> = {
  cases: (id) => `/api/v1/test-management/cases/${id}/signatures`,
  strategies: (id) => `/api/v1/test-management/strategies/${id}/signatures`,
  baselines: (id) => `/api/v1/test-management/baselines/${id}/signatures`,
  'plan-runs': (id) => `/api/v1/test-management/plan-runs/${id}/signatures`,
}

export const testManagementService = {
  // Test Cases
  listCases: (projectId: string | null, params?: Record<string, unknown>): Promise<ManagedTestCaseListResponse> =>
    getData('/api/v1/test-management/cases', { params: { ...(projectId ? { project_id: projectId } : {}), ...params } }),

  /** The form shows the server's sentence itself. */
  createCase: (data: Partial<ManagedTestCase>): Promise<ManagedTestCase> =>
    postData('/api/v1/test-management/cases', data, { suppressToast: true }),

  getCase: (id: string): Promise<ManagedTestCase> =>
    getData(`/api/v1/test-management/cases/${id}`),

  deleteCase: (id: string, reason?: string): Promise<void> =>
    deleteData<void, { reason: string } | undefined>(
      `/api/v1/test-management/cases/${id}`,
      undefined,
      reason ? { reason } : undefined,
    ),

  /** No toast of its own: whoever asks shows the server's sentence. */
  transitionCase: (id: string, data: TestCaseTransitionRequest): Promise<ManagedTestCase> =>
    learnsSignatureRule(postData(`/api/v1/test-management/cases/${id}/transition`, data, { suppressToast: true })),

  /** TM-4 A5: the electronic signatures on one item, newest first. */
  listSignatures: (kind: SignedKind, id: string): Promise<TestSignature[]> =>
    getData(SIGNATURE_PATHS[kind](id), { suppressToast: true }),

  getAllowedTransitions: (id: string): Promise<AllowedTestCaseTransition[]> =>
    getData(`/api/v1/test-management/cases/${id}/allowed-transitions`),

  getEvidenceGaps: (
    projectId: string | null,
    kind: TestCaseEvidenceGapKind,
  ): Promise<TestCaseEvidenceGapResponse> =>
    getData('/api/v1/test-management/cases/evidence-gaps', {
      params: { ...(projectId ? { project_id: projectId } : {}), kind },
    }),

  getCaseHistory: (id: string): Promise<TestCaseVersion[]> =>
    getData(`/api/v1/test-management/cases/${id}/history`),

  getCaseReviews: (id: string): Promise<TestCaseReview[]> =>
    getData(`/api/v1/test-management/cases/${id}/reviews`),

  getCaseComments: (id: string): Promise<TestCaseComment[]> =>
    getData(`/api/v1/test-management/cases/${id}/comments`),

  addComment: (id: string, data: { content: string; comment_type: string; step_number?: number }): Promise<TestCaseComment> =>
    postData(`/api/v1/test-management/cases/${id}/comments`, data),

  requestReview: (id: string): Promise<TestCaseReview> =>
    postData(`/api/v1/test-management/cases/${id}/request-review`),

  reviewAction: (
    id: string, action: string, notes?: string, signed?: { expected_version: number; signature: TestSignatureInput },
  ): Promise<ManagedTestCase> =>
    learnsSignatureRule(postData(
      `/api/v1/test-management/cases/${id}/review-action`, { action, notes, ...signed }, { suppressToast: true },
    )),

  // AI operations
  aiGenerate: (data: { project_id: string; requirements: string; persist: boolean }): Promise<AIGenerateResponse> =>
    postData('/api/v1/test-management/cases/ai-generate', data),

  aiRequirementsAsync: (data: { project_id: string; requirements: string }): Promise<{ task_id: string; status: string }> =>
    postData('/api/v1/test-management/cases/ai-requirements/async', data),

  aiMissingAsync: (data: { project_id: string; batch_id: string }): Promise<{ task_id: string; status: string }> =>
    postData('/api/v1/test-management/cases/ai-missing/async', data),

  aiGenerateAsync: (data: { project_id: string; requirements: string; persist: boolean; confirmed?: ConfirmedRequirements }): Promise<{ task_id: string; status: string }> =>
    postData('/api/v1/test-management/cases/ai-generate/async', data),

  aiTaskStatus: <T = AIGenerateResponse>(taskId: string): Promise<{ task_id: string; status: string; result?: T | null; error?: string | null }> =>
    getData(`/api/v1/test-management/cases/ai-task/${taskId}`),

  aiReview: (id: string): Promise<AIReviewResult> =>
    postData(`/api/v1/test-management/cases/${id}/ai-review`),

  aiCoverage: (data: { project_id: string; requirements: string }): Promise<AICoverageResponse> =>
    postData('/api/v1/test-management/cases/ai-coverage', data),

  // Test Plans
  listPlans: (projectId: string | null, params?: Record<string, unknown>): Promise<PaginatedResponse<TestPlan>> =>
    getData('/api/v1/test-management/plans', { params: { ...(projectId ? { project_id: projectId } : {}), ...params } }),

  createPlan: (data: Partial<TestPlan>): Promise<TestPlan> =>
    postData('/api/v1/test-management/plans', data),

  getPlan: (id: string): Promise<TestPlan> =>
    getData(`/api/v1/test-management/plans/${id}`),

  // TM-3 V1: `expected_version` (the plan version the edit was made on) makes a
  // stale edit a 409; without it the edit is applied as before.
  updatePlan: (
    id: string, data: Partial<TestPlan> & { expected_version?: number; change_summary?: string },
  ): Promise<TestPlan> =>
    patchData(`/api/v1/test-management/plans/${id}`, data),

  /** Only a plan nothing was recorded in. */
  deletePlan: (id: string): Promise<void> =>
    deleteData(`/api/v1/test-management/plans/${id}`, { suppressToast: true }),

  archivePlan: (id: string): Promise<TestPlan> =>
    patchData(`/api/v1/test-management/plans/${id}`, { status: 'archived' }, { suppressToast: true }),

  getPlanItems: (id: string): Promise<TestPlanItem[]> =>
    getData(`/api/v1/test-management/plans/${id}/items`),

  addPlanItem: (planId: string, data: { test_case_id: string; order_index?: number }): Promise<TestPlanItem> =>
    postData(`/api/v1/test-management/plans/${planId}/items`, data),

  removePlanItem: (planId: string, itemId: string): Promise<void> =>
    deleteData(`/api/v1/test-management/plans/${planId}/items/${itemId}`, { suppressToast: true }),

  // TM-3 V1: up to 500 cases in one request, which is one plan version.
  addPlanItems: (planId: string, testCaseIds: string[]): Promise<TestPlanItemsBulkResult> =>
    postData(`/api/v1/test-management/plans/${planId}/items/bulk`, { test_case_ids: testCaseIds }),

  // TM-3 V4: pin the named items (or, with no list, every item) to their case's current version.
  pinPlanItemsToLatest: (planId: string, itemIds?: string[]): Promise<TestPlanPinLatestResult> =>
    postData(`/api/v1/test-management/plans/${planId}/items/pin-latest`, itemIds ? { item_ids: itemIds } : {}),

  getPlanHistory: (planId: string): Promise<TestPlanVersion[]> =>
    getData(`/api/v1/test-management/plans/${planId}/history`),

  getPlanVersion: (planId: string, version: number): Promise<TestPlanVersionDetail> =>
    getData(`/api/v1/test-management/plans/${planId}/history/${version}`),

  restorePlan: (
    planId: string, data: { version: number; expected_version: number; change_summary?: string },
  ): Promise<TestPlanRestoreResult> =>
    postData(`/api/v1/test-management/plans/${planId}/restore`, data),

  // The backend registers only PATCH on this path
  // (test_management_plans.record_execution); a POST here was a 405 on every
  // "Record result" choice (Passed, Failed, Blocked or Skipped). backend/tests/regression/
  // test_plan_item_execute_verb.py pins the server half of the contract.
  executeItem: (planId: string, itemId: string, data: { execution_status: string; execution_notes?: string; actual_duration_minutes?: number }): Promise<TestPlanItem> =>
    patchData(`/api/v1/test-management/plans/${planId}/items/${itemId}/execute`, data, { suppressToast: true }),

  aiCreatePlan: (data: { project_id: string; plan_name?: string; constraints?: string }): Promise<TestPlan> =>
    postData('/api/v1/test-management/plans/ai-create', data),

  aiCreatePlanAsync: (data: { project_id: string; plan_name?: string; constraints?: string }): Promise<{ task_id: string; status: string }> =>
    postData('/api/v1/test-management/plans/ai-create/async', data),

  // Strategies
  listStrategies: (projectId: string | null): Promise<TestStrategy[]> =>
    getData('/api/v1/test-management/strategies', { params: projectId ? { project_id: projectId } : {} }),

  getStrategy: (id: string): Promise<TestStrategy> =>
    getData(`/api/v1/test-management/strategies/${id}`),

  // TM-3 V2: `expected_version` refuses (409) a change made on a strategy that has moved on.
  updateStrategy: (
    id: string,
    data: Partial<TestStrategy> & { expected_version?: number; change_summary?: string; signature?: TestSignatureInput },
  ): Promise<TestStrategy> =>
    learnsSignatureRule(putData(`/api/v1/test-management/strategies/${id}`, data, { suppressToast: true })),

  getStrategyHistory: (id: string): Promise<TestStrategyVersion[]> =>
    getData(`/api/v1/test-management/strategies/${id}/history`),

  restoreStrategy: (
    id: string, data: { version: number; expected_version: number; change_summary?: string },
  ): Promise<TestStrategyRestoreResult> =>
    postData(`/api/v1/test-management/strategies/${id}/restore`, data),

  aiGenerateStrategy: (data: { project_id: string; project_context: string; strategy_name?: string }): Promise<TestStrategy> =>
    postData('/api/v1/test-management/strategies/ai-generate', data),

  aiGenerateStrategyAsync: (data: { project_id: string; project_context: string; strategy_name?: string }): Promise<{ task_id: string; status: string }> =>
    postData('/api/v1/test-management/strategies/ai-generate/async', data),

  // Audit Log
  getAuditLog: (projectId: string | null, params?: AuditLogParams): Promise<PaginatedResponse<AuditLogEntry>> =>
    getData('/api/v1/test-management/audit', { params: { ...(projectId ? { project_id: projectId } : {}), ...params } }),

  /**
   * TM-4 A2: the filtered audit trail of ONE project as a file (QA lead or
   * higher). The count, the SHA-256 digest and the newest signed checkpoint
   * ride `X-Audit-Export-*` response headers for either format; a header the
   * browser cannot read comes back as `null`, never as a guess. The caller
   * renders a refusal itself (`suppressToast`; the body of a refused blob
   * request is a Blob, read it with `blobErrorSentence`).
   */
  exportAuditLog: async (projectId: string, format: AuditExportFormat, filters?: AuditLogFilters): Promise<AuditExportFile> => {
    const response = await api.get<Blob>('/api/v1/test-management/audit/export', {
      params: { project_id: projectId, format, ...filters },
      responseType: 'blob',
      suppressToast: true,
    })
    const header = (name: string): string | null => {
      const value = response.headers?.[name]
      return typeof value === 'string' && value.trim() ? value.trim() : null
    }
    const rows = Number(header('x-audit-export-rows'))
    return {
      blob: response.data,
      fileName: extractFilename(response.headers?.['content-disposition'], `test-management-audit.${format}`),
      manifest: {
        rows: header('x-audit-export-rows') !== null && Number.isFinite(rows) ? rows : null,
        sha256: header('x-audit-export-sha256'),
        sealSeq: header('x-audit-export-seal-seq'),
        sealHash: header('x-audit-export-seal-hash'),
      },
    }
  },

  // Export
  exportCasesExcelUrl: (projectId: string | null, params?: Record<string, unknown>): string =>
    `/api/v1/test-management/cases/export/excel?${caseExportQuery(projectId, params).toString()}`,

  /** TM-2 E1: the lossless export (`xlsx-v2` | `csv` | `json`), under the same filters as the Excel export. */
  exportCasesV2Url: (projectId: string | null, format: CaseExportV2Format, params?: Record<string, unknown>): string => {
    const query = caseExportQuery(projectId, params)
    query.set('format', format)
    return `/api/v1/test-management/cases/export/v2?${query.toString()}`
  },

  /** TM-2 E2: every saved version of ONE case (`csv` | `xlsx` | `json`). Any member of the case's project. */
  exportCaseHistoryUrl: (caseId: string, format: DataExportFormat): string =>
    `/api/v1/test-management/cases/${caseId}/history/export?format=${format}`,

  /** TM-2 E2: every saved version of the cases the list's filters show. QA lead; one project. */
  exportCasesHistoryUrl: (projectId: string | null, format: DataExportFormat, params?: Record<string, unknown>): string => {
    const query = caseExportQuery(projectId, params)
    query.set('format', format)
    return `/api/v1/test-management/cases/history/export?${query.toString()}`
  },

  /** TM-2 E3: a plan's results as data, one row per item (`xlsx` | `csv`); of one test plan run with `runId` (TM-5). */
  exportPlanResultsUrl: (planId: string, format: 'xlsx' | 'csv', runId?: string): string => {
    // Two whole paths, not `/export/${format}`: the wire-contract guard reads each route as written.
    const path = format === 'csv'
      ? `/api/v1/test-management/plans/${planId}/export/csv`
      : `/api/v1/test-management/plans/${planId}/export/xlsx`
    return runId ? `${path}?run_id=${encodeURIComponent(runId)}` : path
  },

  /** TM-2 E5: the project's requirement links with each requirement's state and results, for a release or a baseline when one is named (404 while traceability is off). */
  exportTraceabilityUrl: (projectId: string, format: DataExportFormat, scope: { releaseId?: string; baselineId?: string } = {}): string =>
    `/api/v1/test-management/traceability/export?project_id=${encodeURIComponent(projectId)}&format=${format}`
    + (scope.releaseId ? `&release_id=${encodeURIComponent(scope.releaseId)}` : '')
    + (scope.baselineId ? `&baseline_id=${encodeURIComponent(scope.baselineId)}` : ''),

  /**
   * One data export as a file. The caller renders a refusal itself
   * (`suppressToast`; the body of a refused blob request is a Blob, read it
   * with `blobErrorSentence`). The name is the server's; `fallbackName` when
   * the browser cannot read the header.
   */
  downloadDataExport: async (url: string, fallbackName: string): Promise<{ blob: Blob; fileName: string }> => {
    const response = await api.get<Blob>(url, { responseType: 'blob', suppressToast: true })
    return { blob: response.data, fileName: extractFilename(response.headers?.['content-disposition'], fallbackName) }
  },

  exportPlanWordUrl: (planId: string): string =>
    `/api/v1/test-management/plans/${planId}/export/word`,

  exportPlanPdfUrl: (planId: string): string =>
    `/api/v1/test-management/plans/${planId}/export/pdf`,

  downloadPlanWord: (planId: string): Promise<void> =>
    downloadFile(
      `/api/v1/test-management/plans/${planId}/export/word`,
      `test-plan-${planId}.docx`,
    ),

  downloadPlanPdf: (planId: string): Promise<void> =>
    downloadFile(
      `/api/v1/test-management/plans/${planId}/export/pdf`,
      `test-plan-${planId}.pdf`,
    ),

  exportStrategyWordUrl: (strategyId: string): string =>
    `/api/v1/test-management/strategies/${strategyId}/export/word`,

  exportStrategyPdfUrl: (strategyId: string): string =>
    `/api/v1/test-management/strategies/${strategyId}/export/pdf`,

  downloadStrategyWord: (strategyId: string): Promise<void> =>
    downloadFile(
      `/api/v1/test-management/strategies/${strategyId}/export/word`,
      `test-strategy-${strategyId}.docx`,
    ),

  downloadStrategyPdf: (strategyId: string): Promise<void> =>
    downloadFile(
      `/api/v1/test-management/strategies/${strategyId}/export/pdf`,
      `test-strategy-${strategyId}.pdf`,
    ),

  // Baselines (TM-3 V3). Every refusal is shown where it happened, in the server's sentence: no toast.
  listBaselines: (projectId: string, params?: { page?: number; size?: number }): Promise<PaginatedResponse<TestBaseline>> =>
    getData('/api/v1/test-management/baselines', { params: { project_id: projectId, ...params }, suppressToast: true }),

  previewBaseline: (projectId: string, source: TestBaselineSource): Promise<TestBaselinePreview> =>
    postData('/api/v1/test-management/baselines/preview', { project_id: projectId, source }, { suppressToast: true }),

  createBaseline: (data: TestBaselineCreate): Promise<TestBaselineDetail> =>
    learnsSignatureRule(postData('/api/v1/test-management/baselines', data, { suppressToast: true })),

  getBaseline: (id: string): Promise<TestBaselineDetail> =>
    getData(`/api/v1/test-management/baselines/${id}`, { suppressToast: true }),

  listBaselineItems: (
    id: string, params?: { page?: number; size?: number; search?: string; state?: TestBaselineItemState },
  ): Promise<PaginatedResponse<TestBaselineItem>> =>
    getData(`/api/v1/test-management/baselines/${id}/items`, { params, suppressToast: true }),

  compareBaselines: (
    from: string, to: string, params?: { page?: number; size?: number; change?: TestBaselineChange },
  ): Promise<TestBaselineComparison> =>
    getData('/api/v1/test-management/baselines/compare', { params: { from, to, ...params }, suppressToast: true }),

  /** The reason is kept in the audit trail. QA lead. */
  deleteBaseline: (id: string, reason: string): Promise<void> =>
    deleteData<void, { reason: string }>(`/api/v1/test-management/baselines/${id}`, { suppressToast: true }, { reason }),

  exportBaselineUrl: (id: string, format: DataExportFormat): string =>
    `/api/v1/test-management/baselines/${id}/export?format=${format}`,

  // Test plan runs (TM-5). As with baselines, a refusal is shown where it happened, in the server's sentence: no toast.
  listPlanRuns: (planId: string, params?: { page?: number; size?: number }): Promise<TestPlanRunList> =>
    getData(`/api/v1/test-management/plans/${planId}/runs`, { params, suppressToast: true }),

  /** Every test case of the plan, each at its pinned version; one run per environment. The plan then shows the last one. */
  startPlanRun: (planId: string, data: TestPlanRunStart): Promise<TestPlanRunStarted> =>
    postData(`/api/v1/test-management/plans/${planId}/runs`, data, { suppressToast: true }),

  getPlanRun: (runId: string): Promise<TestPlanRunDetail> =>
    getData(`/api/v1/test-management/plan-runs/${runId}`, { suppressToast: true }),

  updatePlanRun: (runId: string, data: TestPlanRunFields): Promise<TestPlanRunDetail> =>
    patchData(`/api/v1/test-management/plan-runs/${runId}`, data, { suppressToast: true }),

  /** Only a run nothing was recorded in. */
  deletePlanRun: (runId: string): Promise<void> =>
    deleteData(`/api/v1/test-management/plan-runs/${runId}`, { suppressToast: true }),

  closePlanRun: (
    runId: string, signed: { expected_digest?: string; signature?: TestSignatureInput } = {},
  ): Promise<TestPlanRunDetail> =>
    learnsSignatureRule(postData(`/api/v1/test-management/plan-runs/${runId}/close`, signed, { suppressToast: true })),

  getPlanRunSignOff: (runId: string): Promise<TestPlanRunSignOff> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/sign-off`, { suppressToast: true }),

  /** The reason is kept in the audit trail. */
  reopenPlanRun: (runId: string, reason: string): Promise<TestPlanRunDetail> =>
    postData(`/api/v1/test-management/plan-runs/${runId}/reopen`, { reason }, { suppressToast: true }),

  /** The test cases the plan gained since the run was started. */
  addNewCasesToPlanRun: (runId: string): Promise<{ added: number }> =>
    postData(`/api/v1/test-management/plan-runs/${runId}/add-new-cases`, {}, { suppressToast: true }),

  listPlanRunItems: (
    runId: string, params?: { page?: number; size?: number; status?: string; search?: string; assigned_to?: string },
  ): Promise<PaginatedResponse<TestPlanRunItem>> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/items`, { params, suppressToast: true }),

  getPlanRunItem: (runId: string, itemId: string): Promise<TestPlanRunItemDetail> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/items/${itemId}`, { suppressToast: true }),

  /** Appends a result; the earlier ones are kept. */
  recordPlanRunResult: (runId: string, itemId: string, data: TestPlanRunResultInput): Promise<TestPlanRunItemDetail> =>
    postData(`/api/v1/test-management/plan-runs/${runId}/items/${itemId}/results`, data, { suppressToast: true }),

  /** Attaches one file to a result. The server checks its size and type, and scans it when a scanner is set up. */
  attachPlanRunFile: (runId: string, resultId: string, file: File): Promise<TestPlanRunFile> => {
    const form = new FormData()
    form.append('file', file)
    return postData(`/api/v1/test-management/plan-runs/${runId}/results/${resultId}/files`, form, {
      // Unset, so the browser writes multipart/form-data with its boundary (as importCases does).
      headers: { 'Content-Type': undefined as unknown as string },
      timeout: FILE_TIMEOUT_MS,
      suppressToast: true,
    })
  },

  /** The download is kept in the audit log. */
  getPlanRunFile: (runId: string, fileId: string): Promise<Blob> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/files/${fileId}`, { responseType: 'blob', timeout: FILE_TIMEOUT_MS, suppressToast: true }),

  removePlanRunFile: (runId: string, fileId: string): Promise<void> =>
    deleteData(`/api/v1/test-management/plan-runs/${runId}/files/${fileId}`, { suppressToast: true }),

  /** What the defect form starts with. */
  getPlanRunDefectDraft: (runId: string, resultId: string): Promise<TestPlanRunDefectDraft> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/results/${resultId}/defect-draft`, { suppressToast: true }),

  /** Open defects that can be linked to the result: this test case's first. */
  listLinkableDefects: (runId: string, resultId: string, search: string): Promise<{ items: TestPlanRunLinkableDefect[] }> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/results/${resultId}/linkable-defects`, {
      params: search ? { search } : {}, suppressToast: true,
    }),

  createPlanRunDefect: (runId: string, resultId: string, data: TestPlanRunDefectInput): Promise<TestPlanRunDefect> =>
    postData(`/api/v1/test-management/plan-runs/${runId}/results/${resultId}/defects`, data, { suppressToast: true }),

  linkPlanRunDefect: (runId: string, resultId: string, defectId: string): Promise<TestPlanRunDefect> =>
    postData(`/api/v1/test-management/plan-runs/${runId}/results/${resultId}/defects/link`, { defect_id: defectId }, { suppressToast: true }),

  /** Takes the defect off the result; the defect stays. */
  unlinkPlanRunDefect: (runId: string, resultId: string, defectId: string): Promise<void> =>
    deleteData(`/api/v1/test-management/plan-runs/${runId}/results/${resultId}/defects/${defectId}`, { suppressToast: true }),

  /** Who the test cases can be assigned to, and the run's suites. QA lead. */
  getPlanRunAssignOptions: (runId: string): Promise<TestPlanRunAssignOptions> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/assign-options`, { suppressToast: true }),

  /** QA lead. The person gets one notification in the bell. */
  assignPlanRunCases: (runId: string, data: TestPlanRunAssignInput): Promise<TestPlanRunAssigned> =>
    postData(`/api/v1/test-management/plan-runs/${runId}/assign`, data, { suppressToast: true }),

  /** The test cases of open runs that are assigned to me; without a project, over all of mine. */
  listMyExecutions: (
    params: { project_id?: string; to_do?: boolean; page?: number; size?: number },
  ): Promise<MyExecutionList> =>
    getData('/api/v1/test-management/my-executions', { params, suppressToast: true }),

  getPlanRunReport: (runId: string): Promise<TestPlanRunReport> =>
    getData(`/api/v1/test-management/plan-runs/${runId}/report`, { suppressToast: true }),

  // The project's test environments (TM-5 X6). A QA lead edits them; every member reads them.
  listTestEnvironments: (projectId: string): Promise<{ items: TestEnvironment[] }> =>
    getData('/api/v1/test-management/environments', { params: { project_id: projectId }, suppressToast: true }),

  createTestEnvironment: (data: { project_id: string; name: string; type: TestEnvironmentType }): Promise<TestEnvironment> =>
    postData('/api/v1/test-management/environments', data, { suppressToast: true }),

  /** Its runs, closed ones too, show the new name. */
  updateTestEnvironment: (id: string, data: { name?: string; type?: TestEnvironmentType }): Promise<TestEnvironment> =>
    patchData(`/api/v1/test-management/environments/${id}`, data, { suppressToast: true }),

  /** The runs that named it keep the name. */
  deleteTestEnvironment: (id: string): Promise<void> =>
    deleteData(`/api/v1/test-management/environments/${id}`, { suppressToast: true }),

  /** TM-3 V6: what changed in a case from one saved version to another. */
  getCaseVersionDiff: (caseId: string, from: number, to: number): Promise<TestCaseVersionDiff> =>
    getData(`/api/v1/test-management/cases/${caseId}/diff`, { params: { from, to }, suppressToast: true }),

  // Test Suites
  listSuites: (projectId: string | null, options?: { suppressToast?: boolean }): Promise<Array<{
    suite_name: string
    /** Tests that ran (each counted once, by its latest result): the pass-rate denominator. */
    test_count: number
    /** D-59: authored (managed) cases, not Deprecated / Archived. Never part of the run
     *  statistics. Optional: an older server answers without it. */
    authored_count?: number
    passed_count: number
    failed_count: number
    last_run_at: string | null
    last_run_id: string | null
    pass_rate: number | null
    // Cumulative aggregates (lifetime, all runs) — additive to the
    // snapshot fields above. Powers the new "# Runs / Pass / Fail /
    // Skip" columns on the Test Suites table.
    run_count?: number
    total_executions?: number
    total_passed?: number
    total_failed?: number
    total_skipped?: number
    total_broken?: number
    owner_user_id?: string | null
    owner_email?: string | null
    owner_full_name?: string | null
    owner_is_fallback?: boolean
    // W13 TCL-07: a first-class suite no result reports yet (one project, no
    // release filter). Absent on an aggregated row (= false).
    empty?: boolean
    suite_id?: string | null
  }>> =>
    getData('/api/v1/test-management/suites', { params: projectId ? { project_id: projectId } : {},
      ...(options?.suppressToast ? { suppressToast: true } : {}) }),

  /**
   * Per-day trend for one suite over ``days`` days. Used by the
   * /coverage/suite chart and the sparkline on /test-management.
   * Empty days are zero-filled so the chart x-axis is continuous.
   */
  getSuiteTrend: (
    suiteName: string,
    projectId: string | null,
    days: number = 30,
  ): Promise<{
    suite_name: string
    days: number
    points: Array<{
      date: string
      run_count: number
      total_tests: number
      passed_count: number
      failed_count: number
      skipped_count: number
      broken_count: number
    }>
  }> =>
    getData(`/api/v1/test-management/suites/${encodeURIComponent(suiteName)}/trend`, {
      params: { ...(projectId ? { project_id: projectId } : {}), days },
    }),

  /**
   * Paginated list of test cases in a suite. Response shape is
   * ``{ items, total, page, pages, size }``. Default ``size=25``;
   * for callers that need every case (e.g. bulk-link), pass
   * ``size=500`` (the server cap). Match semantics: per-row
   * ``tc.suite_name`` OR run-level ``tr.primary_suite_name``.
   */
  getSuiteCases: (
    suiteName: string,
    projectId: string | null,
    opts: { page?: number; size?: number } = {},
  ): Promise<{
    items: Array<{
      id: string
      test_name: string
      suite_name: string
      status: string
      duration_ms: number | null
      class_name: string | null
      package_name: string | null
      /** TestRun.id of the latest execution. Present on automation rows
       *  so the UI can deep-link to ``/runs/<run_id>/tests/<id>``. Null
       *  for manual managed cases (which aren't run-scoped). */
      test_run_id?: string | null
      created_at: string | null
      execution_count?: number
      last_execution_at?: string | null
      source?: 'automation' | 'manual'
      /** W28: a manual row's authored lifecycle state (automation rows carry none). Link Suite links
       *  RUNNABLE_STATES by default; a row without it counts as not Active. */
      lifecycle_status?: string | null
    }>
    total: number
    page: number
    pages: number
    size: number
  }> =>
    getData(`/api/v1/test-management/suites/${encodeURIComponent(suiteName)}/cases`, {
      params: {
        ...(projectId ? { project_id: projectId } : {}),
        ...(opts.page != null ? { page: opts.page } : {}),
        ...(opts.size != null ? { size: opts.size } : {}),
      },
    }),

  // Suite Traceability (TS-5)
  getSuiteMembership: (suiteName: string, projectId: string | null, status?: string): Promise<SuiteMembershipItem[]> =>
    getData(`/api/v1/test-management/suites/${encodeURIComponent(suiteName)}/membership`, { params: { ...(projectId ? { project_id: projectId } : {}), ...(status ? { status } : {}) } }),

  getSuiteChanges: (suiteName: string, projectId: string | null, runId?: string): Promise<SuiteMembershipEventItem[]> =>
    getData(`/api/v1/test-management/suites/${encodeURIComponent(suiteName)}/changes`, { params: { ...(projectId ? { project_id: projectId } : {}), ...(runId ? { run_id: runId } : {}) } }),

  getSuiteDeleted: (suiteName: string, projectId: string | null): Promise<SuiteDeletedItem[]> =>
    getData(`/api/v1/test-management/suites/${encodeURIComponent(suiteName)}/deleted`, { params: projectId ? { project_id: projectId } : {} }),

  // Suite owners (HITL) — migration 0076
  listSuiteOwners: (projectId: string): Promise<SuiteOwnerItem[]> =>
    getData('/api/v1/test-management/suite-owners', { params: { project_id: projectId } }),

  resolveSuiteOwner: (suiteName: string, projectId: string): Promise<SuiteOwnerItem[]> =>
    getData('/api/v1/test-management/suite-owners', { params: { project_id: projectId, suite_name: suiteName } }),

  setSuiteOwner: (suiteName: string, projectId: string, ownerUserId: string | null): Promise<SuiteOwnerItem> =>
    putData(
      `/api/v1/test-management/suite-owners/${encodeURIComponent(suiteName)}`,
      { owner_user_id: ownerUserId },
      { params: { project_id: projectId } },
    ),

  // Suite reviews (HITL on AI analysis) — migration 0076
  listReviewsForRun: (testRunId: string): Promise<SuiteReviewItem[]> =>
    getData(`/api/v1/test-management/suite-reviews/by-run/${testRunId}`),

  listSuiteReviews: (projectId: string, params?: { suite_name?: string; state?: SuiteReviewState }): Promise<SuiteReviewItem[]> =>
    getData('/api/v1/test-management/suite-reviews', { params: { project_id: projectId, ...params } }),

  upsertSuiteReview: (testRunId: string, suiteName: string, state: SuiteReviewState, note?: string): Promise<SuiteReviewItem> =>
    putData(
      `/api/v1/test-management/suite-reviews/by-run/${testRunId}/${encodeURIComponent(suiteName)}`,
      { state, note },
    ),

  // ── Duplicate Detection (Phase 4) ─────────────────────────────────────
  // Project-scoped routes under /api/v1/projects/{project_id}/...

  getDuplicateCandidates: (
    projectId: string,
    params?: { band?: DuplicateBand; status?: DuplicateCandidateStatus; page?: number; size?: number },
  ): Promise<DuplicateCandidateList> =>
    getData(`/api/v1/projects/${projectId}/duplicate-candidates`, { params }),

  runDuplicateDetection: (
    projectId: string,
    opts?: { enable_semantic?: boolean },
  ): Promise<DuplicateDetectionRunResult> =>
    postData(
      `/api/v1/projects/${projectId}/duplicate-candidates/detect`,
      undefined,
      { params: opts?.enable_semantic != null ? { enable_semantic: opts.enable_semantic } : {} },
    ),

  dismissDuplicate: (projectId: string, candidateId: string): Promise<DuplicateActionResult> =>
    postData(`/api/v1/projects/${projectId}/duplicate-candidates/${candidateId}/dismiss`),

  mergeDuplicate: (
    projectId: string,
    candidateId: string,
    body: DuplicateMergeRequest,
  ): Promise<DuplicateActionResult> =>
    postData(`/api/v1/projects/${projectId}/duplicate-candidates/${candidateId}/merge`, body),
}

export type SuiteReviewState = 'pending' | 'confirmed' | 'acknowledged' | 'review_later'

export interface SuiteOwnerItem {
  project_id: string
  suite_name: string
  owner_user_id: string | null
  owner_email: string | null
  owner_full_name: string | null
  is_fallback: boolean
}

export interface SuiteReviewItem {
  id: string
  project_id: string
  suite_name: string
  test_run_id: string
  state: SuiteReviewState
  note: string | null
  reviewer_user_id: string | null
  reviewer_email: string | null
  reviewed_at: string | null
  created_at: string
  updated_at: string
}

export interface SuiteMembershipItem {
  id: string
  suite_name: string
  test_fingerprint: string
  test_name: string
  class_name: string | null
  source: string
  status: string
  review_tag: string | null
  last_seen_run_id: string | null
  first_seen_run_id: string | null
  managed_test_case_id: string | null
  created_at: string | null
}

export interface SuiteMembershipEventItem {
  id: string
  suite_name: string
  test_fingerprint: string
  test_name: string
  event_type: 'added' | 'deleted' | 'modified' | 'restored'
  run_id: string | null
  old_values: Record<string, unknown> | null
  new_values: Record<string, unknown> | null
  details: string | null
  created_at: string | null
}

export interface SuiteDeletedItem {
  id: string
  original_suite: string
  test_fingerprint: string
  test_name: string
  class_name: string | null
  status: string
  review_tag: string | null
  deleted_at_run_id: string | null
  last_seen_run_id: string | null
  created_at: string | null
}
export interface UserSummary {
  id: string
  username: string
  full_name?: string
  email: string
}

export const usersService = {
  listUsers: (): Promise<UserSummary[]> =>
    getData('/api/v1/auth/users'),
}

export type {
  AICoverageResponse,
  AIGenerateResponse,
  AIReviewResult,
  AuditLogEntry,
  ManagedTestCase,
  PaginatedResponse,
  TestCaseComment,
  TestCaseReview,
  TestCaseVersion,
  TestPlan,
  TestPlanItem,
  TestStep,
  TestStrategy,
  TestStrategyRestoreResult,
  TestStrategyVersion,
} from '@/types/test-management'
