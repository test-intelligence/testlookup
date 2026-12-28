/**
 * The files of a test plan run's result (TM-5 X4) and of a test case (TM-6
 * L4): what may be attached, and the words around it (no React, no request).
 */
import type { TestCaseFileRules } from '@/types/test-library'
import type { TestPlanRunFileRules } from '@/types/test-management'

export const NOT_SCANNED = 'Not scanned'
export const NOT_SCANNED_TEXT = 'No malware scanner is set up, so this file was not checked.'
export const DROP_TEXT = 'Drop the files to attach them'
export const PASTE_TEXT = 'You can also drop files here or paste a screenshot.'

/** What a result, or a test case, takes. */
export interface FileLimits {
  extensions: readonly string[]
  max_bytes: number
  most: number
  of: 'result' | 'test case'
}

export const resultLimits = (rules: TestPlanRunFileRules): FileLimits => ({ ...rules, most: rules.per_result, of: 'result' })
export const caseLimits = (rules: TestCaseFileRules): FileLimits => ({ ...rules, most: rules.per_case, of: 'test case' })

/** "25 MB", "1.5 MB", "120 KB": the server's own words. */
export function sizeText(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

/** What the page can show itself; everything else is a download. */
export const isPicture = (file: { media_type: string }): boolean => file.media_type.startsWith('image/')

/** For the file chooser. */
export const acceptedTypes = (limits: FileLimits): string => limits.extensions.map((one) => `.${one}`).join(',')

/** On the button: what it takes. */
export const rulesText = (limits: FileLimits): string =>
  `Images, videos, PDF, ZIP or text files, up to ${sizeText(limits.max_bytes)} each and ${limits.most} for a ${limits.of}.`

const extensionOf = (name: string): string => (name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : '')

/** Why a file cannot be attached, before it is sent; null: the server decides. */
export function fileProblem(file: Pick<File, 'name' | 'size'>, limits: FileLimits): string | null {
  if (!limits.extensions.includes(extensionOf(file.name))) {
    return `"${file.name}" cannot be attached. Attach an image, a video, a PDF, a ZIP or a text file: ${limits.extensions.join(', ')}.`
  }
  if (file.size === 0) return `"${file.name}" is empty.`
  if (file.size > limits.max_bytes) return `"${file.name}" is larger than ${sizeText(limits.max_bytes)}, the limit for one file.`
  return null
}

export interface Chosen {
  accepted: File[]
  problems: string[]
}

/** The files that can be added to the `held` it already has, and why the others cannot. */
export function chooseFiles(files: readonly File[], held: number, limits: FileLimits): Chosen {
  const accepted: File[] = []
  const problems: string[] = []
  for (const file of files) {
    const problem = fileProblem(file, limits)
    if (problem) problems.push(problem)
    else accepted.push(file)
  }
  const room = Math.max(0, limits.most - held)
  if (accepted.length > room) {
    accepted.length = room
    problems.push(`A ${limits.of} can have ${limits.most} files.`)
  }
  return { accepted, problems }
}

/** After an attach, for the toast. */
export const attachedText = (names: readonly string[]): string =>
  names.length === 1 ? `${names[0]} attached` : `${names.length} files attached`
