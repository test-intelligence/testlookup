/**
 * What a project keeps for its QA leads or QA engineers is asked for only with that role IN the project: the server
 * refuses it to anyone else, and the axios interceptor would toast the refusal on every visit. The account below is a
 * QA lead on the instance; only its role in `p1` changes.
 */
import type { ReactNode } from 'react'
import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'

const roles = vi.hoisted(() => ({ answer: vi.fn() }))
vi.mock('@/services/permissionsService', () => ({ permissionsService: { getMine: (id: string) => roles.answer(id) } }))

const api = vi.hoisted(() => ({
  metadata: vi.fn(), listAgentActions: vi.fn(), listPendingDefects: vi.fn(), getAnalysis: vi.fn(), exportAuditLog: vi.fn(),
  listExports: vi.fn(),
}))
vi.mock('@/services/defectJiraService', () => ({ defectJiraService: { metadata: api.metadata }, clusterEpicService: {} }))
vi.mock('@/services/agentActionService', () => ({ agentActionService: { listAgentActions: api.listAgentActions } }))
vi.mock('@/services/defectPromotionService', () => ({ defectPromotionService: { listPendingDefects: api.listPendingDefects } }))
vi.mock('@/services/caseExportJobService', () => ({ caseExportJobService: { list: api.listExports } }))
vi.mock('@/services/runsService', () => ({ runsService: { get: async (id: string) => ({ id, project_id: 'p1' }) } }))
vi.mock('@/services/aiService', () => ({ aiService: { getAnalysis: api.getAnalysis } }))
vi.mock('@/hooks/useAIConfig', () => ({ useAIConfig: () => ({ data: undefined }) }))
vi.mock('@/hooks/useRuns', () => ({ useRun: () => ({ data: { id: 'run-1', project_id: 'p1' } }) }))
vi.mock('@/hooks/useReviews', () => ({ useProjectReviews: () => ({ reviews: [], isLoading: false, isError: false }) }))
vi.mock('@/hooks/useFlakyQuarantine', () => ({ useQuarantineList: () => ({ requests: [], isLoading: false, isError: false }) }))
vi.mock('@/hooks/useTestManagement', () => ({
  useTestCases: () => ({ data: { items: [] }, isLoading: false }),
  useAuditLog: () => ({ data: { items: [], total: 0, page: 1, pages: 1, size: 25 }, isLoading: false }),
}))
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
// The other queues of the Approvals tab have their own tests.
vi.mock('@/pages/ReviewsPage', () => ({ ReviewsBody: () => <p>run reports</p> }))
vi.mock('@/pages/QuarantinePage', () => ({ QuarantineBody: () => null }))
vi.mock('@/pages/inbox/CaseApprovals', () => ({ default: () => null }))

import AIAnalysisPanel from '@/components/ai/AIAnalysisPanel'
import AgentActionApprovals from '@/pages/inbox/AgentActionApprovals'
import ApprovalsTab from '@/pages/inbox/ApprovalsTab'
import DefectApprovals from '@/pages/inbox/DefectApprovals'
import AuditTab from '@/pages/test-management/AuditTab'
import { useRunAgentActions } from './useAgentActions'
import { useJiraDefectMetadata } from './useJiraDefects'

function page(entry = '/') {
  return ({ children }: { children: ReactNode }) => (
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[entry]}>{children}</MemoryRouter>
    </SWRConfig>
  )
}
const roleHere = (project_role: string) => roles.answer.mockResolvedValue({ project_id: 'p1', project_role })
/** The role has been read, and what follows from it has rendered. */
const settled = async () => {
  await waitFor(() => expect(roles.answer).toHaveBeenCalled())
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
}

beforeEach(() => {
  roles.answer.mockReset()
  for (const fn of Object.values(api)) fn.mockReset()
  api.metadata.mockResolvedValue({ available: true })
  api.listAgentActions.mockResolvedValue({ items: [], count: 4, total: 4 })
  api.listPendingDefects.mockResolvedValue({ items: [], total: 2, page: 1, page_size: 100 })
  api.getAnalysis.mockResolvedValue(null)
  useAuthStore.setState({ user: { id: 'u1', role: 'QA_LEAD' } as never })
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: { id: 'p1', name: 'P' } as never })
})

describe('a read a project keeps for a role', () => {
  it.each([['QA_ENGINEER', 1], ['TESTER', 0]] as const)('the Jira picker, for a %s of the project', async (role, asked) => {
    roleHere(role)
    renderHook(() => useJiraDefectMetadata('p1'), { wrapper: page() })
    expect(api.metadata).not.toHaveBeenCalled() // not before the role is known
    await settled()
    expect(api.metadata).toHaveBeenCalledTimes(asked)
  })

  it.each([['QA_LEAD', 1], ['QA_ENGINEER', 0]] as const)("a run's agent actions, for a %s of its project", async (role, asked) => {
    roleHere(role)
    renderHook(() => useRunAgentActions('run-1'), { wrapper: page() })
    expect(api.listAgentActions).not.toHaveBeenCalled()
    await settled()
    expect(roles.answer).toHaveBeenCalledWith('p1')
    expect(api.listAgentActions).toHaveBeenCalledTimes(asked)
  })

  it('Approvals gives a lead of the project its defects and agent actions, counted', async () => {
    roleHere('QA_LEAD')
    render(<ApprovalsTab />, { wrapper: page('/?source=defects') })
    // The picked source is kept while the role is read: "All" (and its queues) never opens for a moment.
    expect(screen.queryByText('run reports')).toBeNull()
    expect(await screen.findByRole('radio', { name: /Agent actions/ })).toHaveTextContent('4')
    expect(screen.getByRole('radio', { name: /Defects/ })).toHaveTextContent('2')
    expect(screen.getByRole('radio', { name: /^All/ })).toHaveTextContent('6')
    expect(screen.queryByText('run reports')).toBeNull()
  })

  it('Approvals leaves both out, unasked, for a lead elsewhere who is an engineer here', async () => {
    roleHere('QA_ENGINEER')
    render(<ApprovalsTab />, { wrapper: page('/?source=defects') })
    await settled()
    expect(screen.queryByRole('radio', { name: /Defects|Agent actions/ })).toBeNull()
    expect(screen.getByRole('radio', { name: /^All/ })).toHaveTextContent('0')
    expect(screen.getByText('run reports')).toBeInTheDocument() // `?source=defects` reads as "All"
    expect(api.listPendingDefects).not.toHaveBeenCalled()
    expect(api.listAgentActions).not.toHaveBeenCalled()
  })

  it.each([['agent actions', AgentActionApprovals], ['defects', DefectApprovals]])(
    'the list of %s shows and asks nothing by itself either',
    async (_, List) => {
      roleHere('QA_ENGINEER')
      const { container } = render(<List projectId="p1" />, { wrapper: page() })
      await settled()
      expect(container).toBeEmptyDOMElement()
      expect(api.listPendingDefects).not.toHaveBeenCalled()
      expect(api.listAgentActions).not.toHaveBeenCalled()
    },
  )

  it("a stored analysis is read for a QA engineer of the run's project, with All Projects picked", async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
    roleHere('QA_ENGINEER')
    render(<AIAnalysisPanel testCaseId="tc-1" testName="t" runId="run-1" />, { wrapper: page() })
    expect(screen.getByText('Loading analysis…')).toBeInTheDocument()
    await waitFor(() => expect(api.getAnalysis).toHaveBeenCalledExactlyOnceWith('tc-1'))
    expect(document.querySelector('[data-ai-panel-restricted]')).toBeNull()
  })

  it('a stored analysis is not asked for below that, and the panel says whom it is for', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
    roleHere('VIEWER')
    render(<AIAnalysisPanel testCaseId="tc-1" testName="t" runId="run-1" />, { wrapper: page() })
    await screen.findByText(/QA engineers and above of this project\. Your role in this project is lower\./)
    expect(api.getAnalysis).not.toHaveBeenCalled()
  })

  it.each([['QA_LEAD', true], ['TESTER', false]] as const)('the audit log export, for a %s of the project', async (role, offered) => {
    roleHere(role)
    api.listExports.mockResolvedValue([])
    render(<AuditTab projectId="p1" />, { wrapper: page() })
    expect(document.querySelector('[data-audit-export]')).toBeNull()
    await settled()
    expect(document.querySelector('[data-audit-export]') !== null).toBe(offered)
    // Nor are the earlier exports read for a role that has none.
    expect(api.listExports.mock.calls).toEqual(offered ? [['p1']] : [])
  })
})
