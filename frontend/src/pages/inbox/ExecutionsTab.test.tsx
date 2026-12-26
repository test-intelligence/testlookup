/** TM-5 X5: Inbox › My executions. What a row says, what is asked for, and where a row leads. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/testManagementService', () => ({ testManagementService: { listMyExecutions: vi.fn() } }))

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { refreshPlanRuns } from '@/hooks/useTestManagement'
import { testManagementService } from '@/services/testManagementService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { RUN_ID, listOf, myExecution, refused } from '@/test/planRunMocks'
import ExecutionsTab from './ExecutionsTab'
import { NOTHING_ASSIGNED, NOTHING_TO_RUN } from './executionsTabModel'

const service = vi.mocked(testManagementService)
const answer = (items: ReturnType<typeof myExecution>[], over = {}) => ({ ...listOf(items), enabled: true, to_do: items.length, ...over })
const PROJECTS = [{ id: 'pr-1', name: 'Shop' }, { id: 'pr-2', name: 'Search' }]

function Landed() {
  const { pathname, search, state } = useLocation()
  return <output data-testid="landed">{JSON.stringify([pathname + search, state])}</output>
}
function show() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={['/my-failures?tab=executions']}>
        <Routes><Route path="/my-failures" element={<ExecutionsTab />} /><Route path="*" element={<Landed />} /></Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  useProjectStore.setState({ activeProjectId: 'pr-1', activeProject: PROJECTS[0] as never, projects: PROJECTS as never })
  service.listMyExecutions.mockResolvedValue(answer([myExecution(1, 'Pay by card')]))
})

describe('ExecutionsTab', () => {
  it('says what is to be run, where, and who assigned it', async () => {
    show()
    const row = (await screen.findByRole('button', { name: 'Pay by card' })).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('Checkout')
    expect(row).toHaveTextContent('Release regressionRun 2 · 2.4 GA · 2.4.0-rc1')
    expect(row).toHaveTextContent('Staging')
    expect(row).toHaveTextContent('Not run')
    expect(row).toHaveTextContent('by Lea Lead')
    expect(row).not.toHaveTextContent('Shop')
  })

  it('opens the run at that test case', async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Pay by card' }))
    expect(JSON.parse(screen.getByTestId('landed').textContent as string)).toEqual([
      `/test-management?tab=plans&planRun=${RUN_ID}`, { runItem: { run: RUN_ID, item: myExecution(1, '').run_item_id } },
    ])
    expect(useProjectStore.getState().activeProjectId).toBe('pr-1')
  })

  it('in All Projects names the project, and opening a run chooses it', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    service.listMyExecutions.mockResolvedValue(answer([myExecution(1, 'Search by name', { project_id: 'pr-2', project_name: 'Search' })]))
    show()
    const link = await screen.findByRole('button', { name: 'Search by name' })
    expect(link.closest('tr')).toHaveTextContent('Run 2 · 2.4 GA · 2.4.0-rc1 · Search')
    expect(service.listMyExecutions).toHaveBeenCalledWith({ to_do: true, page: 1, size: 25 })
    fireEvent.click(link)
    expect(useProjectStore.getState().activeProjectId).toBe('pr-2')
  })

  it('lists the ones with a result too when asked, from the first page', async () => {
    show()
    await screen.findByRole('button', { name: 'Pay by card' })
    fireEvent.click(screen.getByRole('radio', { name: 'All in open runs' }))
    await waitFor(() => expect(service.listMyExecutions).toHaveBeenLastCalledWith({ project_id: 'pr-1', to_do: false, page: 1, size: 25 }))
  })

  it.each([['To run', NOTHING_TO_RUN], ['All in open runs', NOTHING_ASSIGNED]])('%s, with nothing there: %s', async (name, text) => {
    service.listMyExecutions.mockResolvedValue(answer([], { pages: 0 }))
    show()
    fireEvent.click(await screen.findByRole('radio', { name }))
    expect(await screen.findByText(text)).toBeInTheDocument()
  })

  it('a page that emptied goes to the last one there is', async () => {
    service.listMyExecutions.mockImplementation(async ({ page = 1 }) => (
      page === 2 ? answer([myExecution(2, 'Refund an order')], { total: 26, pages: 2, page: 2 }) : answer([myExecution(1, 'Pay by card')], { total: 26, pages: 2 })
    ))
    show()
    fireEvent.click(await screen.findByRole('button', { name: /next/i }))
    expect(await screen.findByRole('button', { name: 'Refund an order' })).toBeInTheDocument()
    // Recording the last result of page 2 (another tab, or the run's page) leaves one page.
    service.listMyExecutions.mockImplementation(async ({ page = 1 }) => answer(page === 1 ? [myExecution(1, 'Pay by card')] : [], { total: 25, pages: 1, page }))
    await act(async () => { await refreshPlanRuns() })
    expect(await screen.findByRole('button', { name: 'Pay by card' })).toBeInTheDocument()
  })

  it('a list that cannot be read says so', async () => {
    service.listMyExecutions.mockRejectedValue(refused(503, 'busy'))
    show()
    expect(await screen.findByRole('button', { name: /try again|retry/i })).toBeInTheDocument()
  })
})
