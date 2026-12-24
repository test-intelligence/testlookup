/** The Test Cases audit log: what a row says, its filter and its paging. */
import { fireEvent, render, screen } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import AuditTab from './AuditTab'

vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: { getAuditLog: vi.fn() },
}))
const getAuditLog = vi.mocked(testManagementService.getAuditLog)

const entry = (over: object) => ({
  id: 'e1', entity_type: 'test_case', entity_id: 'c1', action: 'status_changed', created_at: '2026-09-18T16:50:00Z', ...over,
})
const page = (items: object[], over: object = {}) => ({ items, total: items.length, page: 1, size: 25, pages: 1, ...over }) as never

const show = () => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
    <AuditTab projectId="project-1" />
  </SWRConfig>,
)
const lastCall = () => getAuditLog.mock.calls.slice(-1)[0]

const initialProject = useProjectStore.getState().activeProjectId
beforeEach(() => {
  vi.clearAllMocks()
  useProjectStore.setState({ activeProjectId: 'project-1' })
})
afterEach(() => useProjectStore.setState({ activeProjectId: initialProject }))

describe('AuditTab', () => {
  it('names who did what, falling back from the name to a short id to System', async () => {
    getAuditLog.mockResolvedValue(page([
      entry({ id: 'e1', actor_name: 'Alice', details: 'draft to active' }),
      entry({ id: 'e2', actor_id: '12345678-aaaa', action: 'deleted' }),
      entry({ id: 'e3', action: 'purged' }),
    ]))
    show()
    const alice = (await screen.findByText('Alice')).closest('tr') as HTMLElement
    expect(alice).toHaveTextContent('status changed')
    expect(alice).toHaveTextContent('test case')
    expect(alice).toHaveTextContent('draft to active')
    expect(screen.getByText('12345678')).toBeInTheDocument()
    expect(screen.getByText('System').closest('tr')).toHaveTextContent('—')
  })

  it('an empty log says so', async () => {
    getAuditLog.mockResolvedValue(page([]))
    show()
    expect(await screen.findByText('No audit log entries')).toBeInTheDocument()
  })

  it('choosing an entity type asks for it and goes back to page 1', async () => {
    getAuditLog.mockImplementation(async (_p, params) => page([entry({ actor_name: `page ${params?.page}` })], { page: params?.page, pages: 3, total: 60 }))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }))
    expect(await screen.findByText('Page 2 of 3')).toBeInTheDocument()
    expect(lastCall()).toEqual(['project-1', { page: 2, size: 25, entity_type: undefined }])

    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'test_plan' } })
    expect(await screen.findByText('Page 1 of 3')).toBeInTheDocument()
    expect(lastCall()).toEqual(['project-1', { page: 1, size: 25, entity_type: 'test_plan' }])
  })

  it('All projects reads the log without a project, never the sentinel id', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    getAuditLog.mockResolvedValue(page([]))
    show()
    await screen.findByText('No audit log entries')
    expect(lastCall()?.[0]).toBeNull()
  })

  it('a failed read is not reported as an empty log', async () => {
    getAuditLog.mockRejectedValue(new Error('503'))
    show()
    await vi.waitFor(() => expect(document.querySelector('.animate-spin')).toBeNull())
    expect(screen.queryByText('No audit log entries')).toBeNull()
    getAuditLog.mockResolvedValue(page([entry({ actor_name: 'Alice' })]))
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Alice')).toBeInTheDocument()
  })
})
