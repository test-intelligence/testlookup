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

const contentPath = (projectId: string) =>
  `/api/v1/notifications/projects/${encodeURIComponent(projectId)}/email-report-content`
const rolesPath = (projectId: string) =>
  `/api/v1/notifications/projects/${encodeURIComponent(projectId)}/email-report-roles`
const inlineFeedback = { suppressToast: true }

export const emailReportContent = {
  personal: (projectId: string) => getData<PersonalReportContent>(contentPath(projectId), inlineFeedback),
  savePersonal: (projectId: string, sections: ReportSection[] | null) =>
    putData<PersonalReportContent>(contentPath(projectId), { sections }, inlineFeedback),
  roles: (projectId: string) => getData<{ roles: ReportRole[] }>(rolesPath(projectId), inlineFeedback),
  saveRole: (projectId: string, role: string, sections: ReportSection[]) =>
    putData<{ roles: ReportRole[] }>(rolesPath(projectId), { role, allowed_sections: sections }, inlineFeedback),
}
