import { getData, postData } from './http'

export type Verdict = 'not_checked' | 'passed' | 'failed'
export type TestReview = { action: 'accept' | 'reject' } | { action: 'edit'; content: string }
export interface GeneratedTest {
  id: string
  case_id: string
  path: string
  content: string
  language: string
  framework: string
  revision: number
  state: 'pending' | 'ready' | 'accepted' | 'rejected' | 'failed'
  can_review: boolean
  checks: {
    discovery: Verdict
    stability: Verdict
    mutation: Verdict
    added_value: Verdict
    caught: string[]
    missed: string[]
    additional: string[]
  }
  head_sha: string
}

const path = (caseId: string) => `/api/v1/test-management/cases/${encodeURIComponent(caseId)}/generated-tests`

export const generatedTests = {
  forCase: (caseId: string) => getData<GeneratedTest[]>(path(caseId), { suppressToast: true }),
  review: (file: GeneratedTest, decision: TestReview) =>
    postData<GeneratedTest>(`${path(file.case_id)}/${encodeURIComponent(file.id)}/review`,
      { ...decision, revision: file.revision }, { suppressToast: true }),
}
