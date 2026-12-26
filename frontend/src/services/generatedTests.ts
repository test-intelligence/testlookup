import { getData, postData } from './http'

export type Verdict = 'not_checked' | 'passed' | 'failed'
export type TestReview = { action: 'accept' | 'reject' | 'confirm_bug' | 'confirm_with_defect' | 'dismiss_bug' } | { action: 'edit'; content: string }
export interface GeneratedTest {
  id: string
  case_id: string
  path: string
  content: string
  language: string
  framework: string
  revision: number
  state: 'pending' | 'ready' | 'accepted' | 'rejected' | 'failed' | 'possible_bug'
  can_review: boolean
  checks: {
    bug?: {
      base_result: Verdict
      decision: 'confirmed' | 'dismissed' | null
      defect_id: string | null
    } | null
    discovery: Verdict
    stability: Verdict
    mutation: Verdict
    added_value: Verdict
    caught: string[]
    missed: string[]
    additional: string[]
  }
  head_sha: string
  base_sha: string
  intent?: { source: string; kind: string; excerpt: string; first_line: number; last_line: number } | null
}

const path = (caseId: string) => `/api/v1/test-management/cases/${encodeURIComponent(caseId)}/generated-tests`

export type TestJob = {
  state: 'disabled' | 'idle' | 'queued' | 'running' | 'ready' | 'filtered' | 'failed' | 'expired' | 'possible_bug'
  token: string | null
  fork: boolean
  can_generate: boolean
}

export type DeliveryPreview = { message: string; digest: string | null; paths: string[]; approval_id: string | null }
export const generatedTests = {
  delivery: (file: GeneratedTest, digest?: string) => {
    const url = `${path(file.case_id)}/${encodeURIComponent(file.id)}/delivery`
    return digest
      ? postData<DeliveryPreview>(url, { revision: file.revision, digest }, { suppressToast: true })
      : getData<DeliveryPreview>(url, { params: { revision: file.revision }, suppressToast: true })
  },
  job: (caseId: string) => getData<TestJob>(path(caseId) + '/job', { suppressToast: true }),
  start: (caseId: string, token: string, file?: GeneratedTest) =>
    postData<TestJob>(path(caseId) + '/job', file
      ? { action: 'recheck', token, file_id: file.id, revision: file.revision }
      : { action: 'generate', token }, { suppressToast: true }),
  patch: (file: GeneratedTest) =>
    getData<Blob>(`${path(file.case_id)}/${encodeURIComponent(file.id)}/patch`,
      { params: { revision: file.revision }, responseType: 'blob', suppressToast: true }),
  forCase: (caseId: string) => getData<GeneratedTest[]>(path(caseId), { suppressToast: true }),
  review: (file: GeneratedTest, decision: TestReview) =>
    postData<GeneratedTest>(`${path(file.case_id)}/${encodeURIComponent(file.id)}/review`,
      { ...decision, revision: file.revision }, { suppressToast: true }),
}
