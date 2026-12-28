/** TM-5 X4 — the files of a test plan run's result. */
import toast from 'react-hot-toast'
import { refreshPlanRuns } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlanRunFile } from '@/types/test-management'
import { FileRow } from './StoredFiles'
import { readRunFile } from './fileActions'

async function removeFrom(runId: string, file: TestPlanRunFile): Promise<boolean> {
  try {
    await testManagementService.removePlanRunFile(runId, file.id)
    toast.success(`${file.file_name} removed`)
    return true
  } catch (error) {
    toast.error(errorSentence(error, 'The file could not be removed. Try again.'))
    return false
  } finally {
    void refreshPlanRuns()
  }
}

/** `editable`: the run is open and the reader may record results in it. */
export function RunFileList({ runId, files, editable }: { runId: string; files: TestPlanRunFile[]; editable: boolean }) {
  if (files.length === 0) return null
  return (
    <ul aria-label="Files" className="m-0 list-none space-y-1 pl-0">
      {files.map((file) => (
        <FileRow
          key={file.id} file={file} read={() => readRunFile(runId, file)}
          onRemove={editable && file.can_remove ? {
            question: <>Remove <strong className="[overflow-wrap:anywhere]">{file.file_name}</strong>? It is deleted.</>,
            run: () => removeFrom(runId, file),
          } : undefined}
        />
      ))}
    </ul>
  )
}
