/** What a test case of the project can hold besides its own text (TM-6 L2, L4): the page reads the two flags once. */
import { createContext, useContext } from 'react'

export interface CaseContent {
  /** The `test_case_shared_steps` flag. */
  sharedSteps: boolean
  /** The `test_case_files` flag. */
  files: boolean
}

export const CaseContentContext = createContext<CaseContent>({ sharedSteps: false, files: false })

export const useCaseContent = (): CaseContent => useContext(CaseContentContext)
