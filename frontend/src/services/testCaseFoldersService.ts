/**
 * TM-6 — the folder tree of a project's test cases, and cloning a case or a
 * test plan.
 *
 * A module of its own: `testManagementService` is mocked by hand in many test
 * files, where a function added to it would be `undefined`. Every write opts
 * out of the global error toast: the caller says the server's sentence where
 * its action is.
 */
import type {
  FolderSetUpReport,
  FolderSetUpSource,
  TestCaseFolder,
  TestCaseFolderDeleted,
  TestCaseFolderList,
} from '@/types/test-library'
import type { ManagedTestCase, TestPlan } from '@/types/test-management'
import { deleteData, getData, patchData, postData } from './http'

const QUIET = { suppressToast: true } as const

export const testCaseFoldersService = {
  list: (projectId: string) =>
    getData<TestCaseFolderList>('/api/v1/test-management/folders', { params: { project_id: projectId } }),

  create: (projectId: string, name: string, parentId: string | null) =>
    postData<TestCaseFolder>('/api/v1/test-management/folders', { project_id: projectId, name, parent_id: parentId }, QUIET),

  /** `parent_id` left out = the folder stays where it is; null = to the top. */
  update: (folderId: string, change: { name?: string; parent_id?: string | null }) =>
    patchData<TestCaseFolder>(`/api/v1/test-management/folders/${encodeURIComponent(folderId)}`, change, QUIET),

  remove: (folderId: string) =>
    deleteData<TestCaseFolderDeleted>(`/api/v1/test-management/folders/${encodeURIComponent(folderId)}`, QUIET),

  /** `dryRun` true = the report alone (nothing written). */
  setUp: (projectId: string, source: FolderSetUpSource, dryRun: boolean) =>
    postData<FolderSetUpReport>('/api/v1/test-management/folders/set-up', { project_id: projectId, source, dry_run: dryRun }, QUIET),

  /** A new draft with the case's content, in the same folder and suite. */
  cloneCase: (caseId: string) =>
    postData<ManagedTestCase>(`/api/v1/test-management/cases/${encodeURIComponent(caseId)}/clone`, {}, QUIET),

  /** A new draft plan with the same test cases in the same order. */
  clonePlan: (planId: string) =>
    postData<TestPlan>(`/api/v1/test-management/plans/${encodeURIComponent(planId)}/clone`, {}, QUIET),
}
