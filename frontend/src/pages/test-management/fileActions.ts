/** Sending files to a result (TM-5 X4) or for a test case (TM-6 L4), and getting them back. */
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { testCaseFilesService } from '@/services/testCaseFilesService'
import { refusalText } from '@/services/trendsReportService'
import type { TestCaseFile } from '@/types/test-library'
import type { TestPlanRunFile } from '@/types/test-management'
import { downloadBlob } from '@/utils/download'

type NamedFile = { id: string; file_name: string }

export interface Attached<T> {
  added: T[]
  /** One sentence for each file that was refused; the same sentence once. */
  problems: string[]
}

/** One after the other, so a refused file does not keep the others back. `onEach`: the number of the file being sent. */
async function sendEach<T>(files: readonly File[], send: (file: File) => Promise<T>, onEach: (number: number) => void): Promise<Attached<T>> {
  const added: T[] = []
  const problems = new Set<string>()
  for (const [index, file] of files.entries()) {
    onEach(index + 1)
    try {
      added.push(await send(file))
    } catch (error) {
      problems.add(errorSentence(error, `"${file.name}" could not be attached. Try again.`))
    }
  }
  return { added, problems: [...problems] }
}

export const attachFiles = (runId: string, resultId: string, files: readonly File[], onEach: (number: number) => void): Promise<Attached<TestPlanRunFile>> =>
  sendEach(files, (file) => testManagementService.attachPlanRunFile(runId, resultId, file), onEach)

/** They belong to the test case once it is saved with them. */
export const sendCaseFiles = (projectId: string, files: readonly File[], onEach: (number: number) => void): Promise<Attached<TestCaseFile>> =>
  sendEach(files, (file) => testCaseFilesService.add(projectId, file), onEach)

/** The file's bytes, or a rejection with the server's sentence. */
const readOf = (bytes: Promise<Blob>, name: string): Promise<Blob> => bytes.catch(async (error: unknown) => {
  throw new Error(await refusalText(error, `"${name}" could not be read. Try again.`))
})

export const readRunFile = (runId: string, file: NamedFile): Promise<Blob> => readOf(testManagementService.getPlanRunFile(runId, file.id), file.file_name)

export const readCaseFile = (file: NamedFile): Promise<Blob> => readOf(testCaseFilesService.read(file.id), file.file_name)

export async function downloadRunFile(runId: string, file: NamedFile): Promise<void> {
  downloadBlob(await readRunFile(runId, file), file.file_name)
}

/** The sentence of a rejection of the reads above. */
export const sentenceOf = (error: unknown): string => (error instanceof Error ? error.message : String(error))
