/** TM-6 L1 — the folder tree of one project (`GET /test-management/folders`). */
import useSWR from 'swr'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import type { TestCaseFolderList } from '@/types/test-library'
import { appMutate } from '@/utils/swrCacheMutate'

/** Asks nothing for All Projects (folders are per project) and while `enabled` is false (the project has them off). */
export function useTestCaseFolders(projectId: string | null | undefined, enabled: boolean) {
  const project = projectId && projectId !== ALL_PROJECTS_ID ? projectId : null
  return useSWR<TestCaseFolderList>(
    enabled && project ? ['tm-case-folders', project] : null,
    ([, id]: [string, string]) => testCaseFoldersService.list(id),
    { revalidateOnFocus: false, refreshInterval: REFRESH_INTERVALS.BACKGROUND },
  )
}

/** Read every folder tree on the page again (a case was moved, added or retired). */
export function refreshTestCaseFolders() {
  return appMutate((key) => Array.isArray(key) && key[0] === 'tm-case-folders')
}
