/** Inbox › My executions (TM-5 X5): its words and its link. Pure. */
import type { MyExecution } from '@/types/test-management'

export const NOTHING_TO_RUN = 'No test cases are waiting for you to run.'
export const NOTHING_ASSIGNED = 'No test cases of an open run are assigned to you.'

export const runPath = (runId: string): string => `/test-management?tab=plans&planRun=${runId}`

/** Under the plan's name: the run, its release and build, and its project in All Projects. */
export const whereText = (row: MyExecution, namesProject: boolean): string =>
  [row.run_name, row.release_name, row.build, namesProject ? row.project_name : null].filter(Boolean).join(' · ')

export const executionsSubtitle = (scope: string): string =>
  `Test cases of open test plan runs assigned to you across ${scope}.`
