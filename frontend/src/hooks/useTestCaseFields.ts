/** TM-6 L3 / L5 — one project's own test case fields and its test case templates. */
import useSWR from 'swr'
import { testCaseFieldsService } from '@/services/testCaseFieldsService'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import type { CaseFieldList, CaseTemplateList } from '@/types/test-library'
import { appMutate } from '@/utils/swrCacheMutate'

const FIELDS = 'tm-case-fields'
const TEMPLATES = 'tm-case-templates'
const OPTIONS = { revalidateOnFocus: false } as const

function oneProject(projectId: string | null | undefined, enabled: boolean): string | null {
  return enabled && projectId && projectId !== ALL_PROJECTS_ID ? projectId : null
}

/** Asks nothing for All Projects (fields are per project) and while `enabled` is false (the project has them off). */
export function useTestCaseFields(projectId: string | null | undefined, enabled: boolean, usage = false) {
  const project = oneProject(projectId, enabled)
  return useSWR<CaseFieldList>(
    project ? [FIELDS, project, usage] : null,
    ([, id]: [string, string, boolean]) => testCaseFieldsService.list(id, usage),
    OPTIONS,
  )
}

export function useTestCaseTemplates(projectId: string | null | undefined, enabled: boolean) {
  const project = oneProject(projectId, enabled)
  return useSWR<CaseTemplateList>(
    project ? [TEMPLATES, project] : null,
    ([, id]: [string, string]) => testCaseFieldsService.listTemplates(id),
    OPTIONS,
  )
}

/** Read the fields and the templates on the page again: a removed field takes its values out of the templates. */
export function refreshTestCaseFields() {
  return appMutate((key) => Array.isArray(key) && (key[0] === FIELDS || key[0] === TEMPLATES))
}
