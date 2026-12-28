/** TM-6 L4 — files on test cases. A file is sent first, then named in the test case that is saved. */
import type { TestCaseFile, TestCaseFileRules } from '@/types/test-library'
import { getData, postData } from './http'

/** As for a file on a result: a large one takes its time on a slow line. */
const FILE_TIMEOUT_MS = 600_000

export const testCaseFilesService = {
  rules: (projectId: string) =>
    getData<TestCaseFileRules>('/api/v1/test-management/case-files/rules', { params: { project_id: projectId } }),

  /** The server checks its size and type, and scans it when a scanner is set up. */
  add: (projectId: string, file: File): Promise<TestCaseFile> => {
    const form = new FormData()
    form.append('project_id', projectId)
    form.append('file', file)
    return postData('/api/v1/test-management/case-files', form, {
      // Unset, so the browser writes multipart/form-data with its boundary.
      headers: { 'Content-Type': undefined as unknown as string },
      timeout: FILE_TIMEOUT_MS,
      suppressToast: true,
    })
  },

  /** The download is kept in the audit log. */
  read: (fileId: string): Promise<Blob> =>
    getData(`/api/v1/test-management/case-files/${encodeURIComponent(fileId)}`, { responseType: 'blob', timeout: FILE_TIMEOUT_MS, suppressToast: true }),
}
