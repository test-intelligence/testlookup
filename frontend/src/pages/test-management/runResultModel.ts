/**
 * TM-5 X4, X7 — the files and the defects of a test plan run's result: what
 * may be attached, the words around both, and the body a new defect posts
 * (no React, no request).
 */
import type {
  TestPlanRunDefect,
  TestPlanRunDefectDraft,
  TestPlanRunDefectInput,
  TestPlanRunFile,
  TestPlanRunFileRules,
} from '@/types/test-management'

export const NOT_SCANNED = 'Not scanned'
export const NOT_SCANNED_TEXT = 'No malware scanner is set up, so this file was not checked.'
export const DROP_TEXT = 'Drop the files to attach them'
export const PASTE_TEXT = 'You can also drop files here or paste a screenshot.'
export const TITLE_MIN = 3
export const TITLE_MAX = 255
export const DESCRIPTION_MAX = 10_000
export const COMPONENT_MAX = 255

// ── files ───────────────────────────────────────────────────────────────────

/** "25 MB", "1.5 MB", "120 KB": the server's own words. */
export function sizeText(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

/** What the page can show itself; everything else is a download. */
export const isPicture = (file: Pick<TestPlanRunFile, 'media_type'>): boolean => file.media_type.startsWith('image/')

/** For the file chooser. */
export const acceptedTypes = (rules: TestPlanRunFileRules): string => rules.extensions.map((one) => `.${one}`).join(',')

/** Under the button: what a result takes. */
export const rulesText = (rules: TestPlanRunFileRules): string =>
  `Images, videos, PDF, ZIP or text files, up to ${sizeText(rules.max_bytes)} each and ${rules.per_result} for a result.`

const extensionOf = (name: string): string => (name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : '')

/** Why a file cannot be attached, before it is sent; null: the server decides. */
export function fileProblem(file: Pick<File, 'name' | 'size'>, rules: TestPlanRunFileRules): string | null {
  if (!rules.extensions.includes(extensionOf(file.name))) {
    return `"${file.name}" cannot be attached. Attach an image, a video, a PDF, a ZIP or a text file: ${rules.extensions.join(', ')}.`
  }
  if (file.size === 0) return `"${file.name}" is empty.`
  if (file.size > rules.max_bytes) return `"${file.name}" is larger than ${sizeText(rules.max_bytes)}, the limit for one file.`
  return null
}

export interface Chosen {
  accepted: File[]
  problems: string[]
}

/** The files that can go to a result that already has `held`, and why the others cannot. */
export function chooseFiles(files: readonly File[], held: number, rules: TestPlanRunFileRules): Chosen {
  const accepted: File[] = []
  const problems: string[] = []
  for (const file of files) {
    const problem = fileProblem(file, rules)
    if (problem) problems.push(problem)
    else accepted.push(file)
  }
  const room = Math.max(0, rules.per_result - held)
  if (accepted.length > room) {
    accepted.length = room
    problems.push(`A result can have ${rules.per_result} files.`)
  }
  return { accepted, problems }
}

/** After an attach, for the toast. */
export const attachedText = (names: readonly string[]): string =>
  names.length === 1 ? `${names[0]} attached` : `${names.length} files attached`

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
