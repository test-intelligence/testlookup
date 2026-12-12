import { getData, putData } from './http'

export const reportSectionLabels = {
  project: 'Project details',
  run: 'Run and build details',
  results: 'Test result totals',
  suites: 'Suite breakdown',
  failures: 'Failing tests and diagnostics',
  release: 'Release and quality gate',
  ai: 'AI analysis',
  trends: 'Trends and comparisons',
} as const

export type ReportSection = keyof typeof reportSectionLabels

export interface PersonalReportContent {
  roles: string[]
  available_sections: ReportSection[]
  selected_sections: ReportSection[]
  using_defaults: boolean
  can_manage_roles: boolean
}

export interface ReportRole {
  role: string
  allowed_sections: ReportSection[]
  supported_sections: ReportSection[]
}

const path = (projectId: string, name: 'content' | 'roles') =>
  `/api/v1/notifications/projects/${encodeURIComponent(projectId)}/email-report-${name}`
const inlineFeedback = { suppressToast: true }

export const emailReportContent = {
  personal: (projectId: string) => getData<PersonalReportContent>(path(projectId, 'content'), inlineFeedback),
  savePersonal: (projectId: string, sections: ReportSection[] | null) =>
    putData<PersonalReportContent>(path(projectId, 'content'), { sections }, inlineFeedback),
  roles: (projectId: string) => getData<{ roles: ReportRole[] }>(path(projectId, 'roles'), inlineFeedback),
  saveRole: (projectId: string, role: string, sections: ReportSection[]) =>
    putData<{ roles: ReportRole[] }>(path(projectId, 'roles'), { role, allowed_sections: sections }, inlineFeedback),
}
