/** TM-6 L4 — what a test case of the project takes as a file. Asks nothing while `enabled` is false. */
import useSWR from 'swr'
import { testCaseFilesService } from '@/services/testCaseFilesService'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import type { TestCaseFileRules } from '@/types/test-library'

export function useCaseFileRules(projectId: string | null | undefined, enabled: boolean) {
  return useSWR<TestCaseFileRules>(
    enabled && projectId && projectId !== ALL_PROJECTS_ID ? ['tm-case-file-rules', projectId] : null,
    ([, id]: [string, string]) => testCaseFilesService.rules(id),
    { revalidateOnFocus: false },
  )
}
