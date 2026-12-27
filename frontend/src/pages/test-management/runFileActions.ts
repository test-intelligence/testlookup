/** TM-5 X4 — sending files to a result and getting them back. */
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { refusalText } from '@/services/trendsReportService'
import { downloadBlob } from '@/utils/download'

export interface Attached {
  names: string[]
  /** One sentence for each file that was refused; the same sentence once. */
  problems: string[]
}

/** One after the other, so a refused file does not keep the others back. `onEach`: the number of the file being sent. */
export async function attachFiles(
  runId: string, resultId: string, files: readonly File[], onEach: (number: number) => void,
): Promise<Attached> {
  const names: string[] = []
  const problems = new Set<string>()
  for (const [index, file] of files.entries()) {
    onEach(index + 1)
    try {
      names.push((await testManagementService.attachPlanRunFile(runId, resultId, file)).file_name)
    } catch (error) {
      problems.add(errorSentence(error, `"${file.name}" could not be attached. Try again.`))
    }
  }
  return { names, problems: [...problems] }
}

/** The file's bytes, or a rejection with the server's sentence. */
export const readRunFile = (runId: string, file: { id: string; file_name: string }): Promise<Blob> =>
  testManagementService.getPlanRunFile(runId, file.id).catch(async (error: unknown) => {
    throw new Error(await refusalText(error, `"${file.file_name}" could not be read. Try again.`))
  })

export async function downloadRunFile(runId: string, file: { id: string; file_name: string }): Promise<void> {
  downloadBlob(await readRunFile(runId, file), file.file_name)
}

/** The sentence of a rejection of the two above. */
export const sentenceOf = (error: unknown): string => (error instanceof Error ? error.message : String(error))
