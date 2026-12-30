/**
 * TM-1 I3, I7 — large imports of test cases, the project's list of imports and
 * undoing one.
 *
 * The direct import (`testLibraryService.importCases`) takes 5 MB and 2,000
 * rows; above that the server answers `import_too_large` and the same file is
 * imported here by a worker, in the same two steps: a check that writes no
 * case, then the import.
 *
 * Every request path is written out in full (the SPA wire contract reads the
 * quoted literals). Each call suppresses the shared toast: the Import section
 * says what happened in the server's own sentence.
 */
import { api } from '@/services/api'
import type { CaseImport, CaseImportList, CaseImportRows, ImportMapping, ImportMode } from '@/types/test-library'

const QUIET = { suppressToast: true } as const

export const caseImportService = {
  /** Store the file and start its check; the answer is the check. */
  start: async (projectId: string, file: File, mode: ImportMode, applyStatus: boolean, mapping?: ImportMapping): Promise<CaseImport> => {
    const form = new FormData()
    form.append('file', file)
    if (mapping) form.append('mapping', JSON.stringify(mapping))
    const response = await api.post<CaseImport>('/api/v1/test-management/case-imports', form, {
      ...QUIET,
      params: { project_id: projectId, mode, ...(applyStatus ? { apply_status: true } : {}) },
      // Unset, so that the browser writes multipart/form-data with its boundary (as in testLibraryService).
      headers: { 'Content-Type': undefined as unknown as string },
      timeout: 0,                                          // 50 MB on a slow line takes its time
    })
    return response.data
  },

  /** The project's imports, newest first, and the caller's own check. */
  list: async (projectId: string, limit: number, offset = 0): Promise<CaseImportList> =>
    (await api.get<CaseImportList>('/api/v1/test-management/case-imports', {
      ...QUIET, params: { project_id: projectId, limit, offset },
    })).data,

  get: async (importId: string): Promise<CaseImport> =>
    (await api.get<CaseImport>(`/api/v1/test-management/case-imports/${importId}`, QUIET)).data,

  /** What became of the rows after row `after` of the file, one outcome or all. */
  rows: async (importId: string, limit: number, after = 0, outcome?: string): Promise<CaseImportRows> =>
    (await api.get<CaseImportRows>(`/api/v1/test-management/case-imports/${importId}/rows`, {
      ...QUIET, params: { limit, after, ...(outcome ? { outcome } : {}) },
    })).data,

  report: async (importId: string): Promise<Blob> =>
    (await api.get<Blob>(`/api/v1/test-management/case-imports/${importId}/report`, { ...QUIET, responseType: 'blob' })).data,

  apply: async (importId: string): Promise<CaseImport> =>
    (await api.post<CaseImport>(`/api/v1/test-management/case-imports/${importId}/apply`, undefined, QUIET)).data,

  cancel: async (importId: string): Promise<CaseImport> =>
    (await api.post<CaseImport>(`/api/v1/test-management/case-imports/${importId}/cancel`, undefined, QUIET)).data,

  undo: async (importId: string): Promise<CaseImport> =>
    (await api.post<CaseImport>(`/api/v1/test-management/case-imports/${importId}/undo`, undefined, QUIET)).data,
}
