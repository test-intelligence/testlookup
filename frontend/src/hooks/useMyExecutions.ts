/**
 * TM-5 X5: the test cases of open test plan runs that are assigned to the
 * reader, in one project or over all of theirs. In its own module: the Inbox
 * asks on every visit, and reads nothing else of test management.
 */
import useSWR from 'swr'
import { REFRESH_INTERVALS } from '@/config/refreshIntervals'
import { testManagementService } from '@/services/testManagementService'

export const MY_EXECUTIONS_PAGE = 25

export function useMyExecutions({ projectId, toDo = true, page = 1 }: { projectId: string | null; toDo?: boolean; page?: number }) {
  return useSWR(
    // `tm-plan…`: recording a result or assigning cases reads it again (`refreshPlanRuns`).
    ['tm-plan-my-executions', projectId, toDo, page],
    () => testManagementService.listMyExecutions({
      ...(projectId ? { project_id: projectId } : {}), to_do: toDo, page, size: MY_EXECUTIONS_PAGE,
    }),
    { refreshInterval: REFRESH_INTERVALS.BACKGROUND, keepPreviousData: true, shouldRetryOnError: false },
  )
}
