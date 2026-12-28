/**
 * TM-6 L2 — a project's shared steps.
 *
 * A module of its own, as the fields' is: `testManagementService` is mocked by
 * hand in many test files. Every write opts out of the global error toast: the
 * form says the server's sentence where it is.
 */
import type { SharedStepsDeleted, SharedStepsDetail, SharedStepsList, SharedStepsVersion, SharedStepsWrite } from '@/types/test-library'
import { deleteData, getData, patchData, postData } from './http'

const QUIET = { suppressToast: true } as const
const one = (id: string) => `/api/v1/test-management/shared-steps/${encodeURIComponent(id)}`

export const sharedStepsService = {
  list: (projectId: string) =>
    getData<SharedStepsList>('/api/v1/test-management/shared-steps', { params: { project_id: projectId } }),

  /** With the steps and the test cases that use them. */
  get: (id: string) => getData<SharedStepsDetail>(one(id), QUIET),

  versions: (id: string) => getData<SharedStepsVersion[]>(`${one(id)}/versions`, QUIET),

  create: (projectId: string, body: SharedStepsWrite) =>
    postData<SharedStepsDetail>('/api/v1/test-management/shared-steps', { project_id: projectId, ...body }, QUIET),

  update: (id: string, expectedVersion: number, body: Partial<SharedStepsWrite>) =>
    patchData<SharedStepsDetail>(one(id), { expected_version: expectedVersion, ...body }, QUIET),

  remove: (id: string) => deleteData<SharedStepsDeleted>(one(id), QUIET),
}
