/**
 * TM-5 X7 — the defects of a test plan run's result: the words around them,
 * and the body a new defect posts (no React, no request).
 */
import type {
  TestPlanRunDefect,
  TestPlanRunDefectDraft,
  TestPlanRunDefectInput,
} from '@/types/test-management'

export const TITLE_MIN = 3
export const TITLE_MAX = 255
export const DESCRIPTION_MAX = 10_000
export const COMPONENT_MAX = 255

// ── defects ─────────────────────────────────────────────────────────────────

export interface DefectForm {
  title: string
  description: string
  severity: TestPlanRunDefectInput['severity']
  component: string
  fileInJira: boolean
}

export const formOf = (draft: TestPlanRunDefectDraft): DefectForm => ({
  title: draft.title, description: draft.description, severity: draft.severity, component: draft.component ?? '', fileInJira: false,
})

/** Null while the title is too short. */
export function defectBody(form: DefectForm): TestPlanRunDefectInput | null {
  const title = form.title.trim()
  if (title.length < TITLE_MIN) return null
  const description = form.description.trim()
  const component = form.component.trim()
  return {
    title, severity: form.severity, file_in_jira: form.fileInJira,
    ...(description ? { description } : {}), ...(component ? { component } : {}),
  }
}

/** What happens after Create: whose approval it needs, and when Jira gets it. */
export function approvalText(form: Pick<DefectForm, 'severity' | 'fileInJira'>, draft: Pick<TestPlanRunDefectDraft, 'always_reviewed'>): string {
  const severe = form.severity === 'P0' || form.severity === 'P1'
  if (form.fileInJira) return 'A QA lead approves it in Inbox › Approvals first. The Jira issue is filed then.'
  if (draft.always_reviewed) return 'A QA lead approves it in Inbox › Approvals first.'
  if (severe) return 'P0 and P1 defects are approved by a QA lead in Inbox › Approvals first.'
  return 'It is added to the Defects page.'
}

/** After Create, for the toast. */
export const createdText = (defect: Pick<TestPlanRunDefect, 'waits_for_review'>): string =>
  defect.waits_for_review ? 'Defect created. It waits for a QA lead to approve it.' : 'Defect created'
