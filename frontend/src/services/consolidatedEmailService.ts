import { postData } from './http'

export interface ConsolidatedScope {
  project_id: string
  suites: string[]
}

export function emailConsolidatedReport(projects: ConsolidatedScope[], days: number) {
  return postData<{ status: 'sent'; sent_to: number; window_days: number }>(
    '/api/v1/reports/email-consolidated', { projects, days }, { suppressToast: true },
  )
}
