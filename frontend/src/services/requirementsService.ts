/**
 * TM-7 requirement records, the coverage matrix and the look-up. Every read
 * goes through a hook in `hooks/useRequirements.ts`; components call the
 * writes. Writes pass `suppressToast`: the forms show the server's sentence.
 */
import type {
  Requirement,
  RequirementCreateBody,
  RequirementList,
  RequirementLookup,
  RequirementMatrix,
  RequirementMatrixParams,
  RequirementTrackerName,
  RequirementUpdateBody,
} from '@/types/requirements'
import { deleteData, getData, patchData, postData, putData } from './http'

const QUIET = { suppressToast: true } as const

// Every path is written out in full: the backend's SPA wire-contract guard
// (tests/regression/test_spa_wire_contract.py) checks each quoted API path.

export const requirementsService = {
  matrix: (projectId: string, params: RequirementMatrixParams = {}) =>
    getData<RequirementMatrix>('/api/v1/test-management/traceability/matrix', { params: { project_id: projectId, ...params } }),

  list: (projectId: string, params: { status?: 'active' | 'retired'; q?: string; page?: number; size?: number } = {}) =>
    getData<RequirementList>('/api/v1/test-management/requirements', { params: { project_id: projectId, ...params } }),

  get: (id: string) => getData<Requirement>(`/api/v1/test-management/requirements/${encodeURIComponent(id)}`),

  create: (body: RequirementCreateBody) => postData<Requirement>('/api/v1/test-management/requirements', body, QUIET),

  update: (id: string, body: RequirementUpdateBody) =>
    patchData<Requirement>(`/api/v1/test-management/requirements/${encodeURIComponent(id)}`, body, QUIET),

  remove: (id: string) => deleteData<void>(`/api/v1/test-management/requirements/${encodeURIComponent(id)}`, QUIET),

  lookup: (projectId: string) =>
    getData<RequirementLookup>('/api/v1/test-management/traceability/look-up', { params: { project_id: projectId } }),

  setLookup: (projectId: string, tracker: RequirementTrackerName | null) =>
    putData<RequirementLookup>('/api/v1/test-management/traceability/look-up', { project_id: projectId, tracker }, QUIET),

  lookUpNow: (projectId: string) =>
    postData<{ queued: boolean }>('/api/v1/test-management/traceability/look-up', { project_id: projectId }, QUIET),
}
