/** TM-5 X6: the project's environments. Everyone reads, a QA lead edits, and a refusal stays in its form. */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const granted = vi.hoisted(() => ({ list: [] as string[] }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: (name: string) => granted.list.includes(name) }) }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/testManagementService', () => ({
  testManagementService: { listTestEnvironments: vi.fn(), createTestEnvironment: vi.fn(), updateTestEnvironment: vi.fn(), deleteTestEnvironment: vi.fn() },
}))

import { testManagementService } from '@/services/testManagementService'
import { environment, refused } from '@/test/planRunMocks'
import EnvironmentsSection from './EnvironmentsSection'
import { ENVIRONMENTS_READ_ONLY, NO_ENVIRONMENTS } from './planRunsModel'

const service = vi.mocked(testManagementService)
const TAKEN = 'This project already has an environment named "staging".'

function show() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><EnvironmentsSection projectId="pr-1" onClose={vi.fn()} /></SWRConfig>,
  )
}
const row = (id: string) => document.querySelector(`[data-test-environment="${id}"]`) as HTMLElement

beforeEach(() => {
  vi.resetAllMocks()
  granted.list = ['testplan.schedule']
  service.listTestEnvironments.mockResolvedValue({ items: [environment(1, 'Chrome', { type: 'browser' }), environment(2, 'Staging', { runs: 3 })] })
})

describe('EnvironmentsSection', () => {
  it('a member without the permission reads the list and is told who edits it', async () => {
    granted.list = ['testplan.write', 'testplan.execute']
    show()
    expect(await screen.findByText(ENVIRONMENTS_READ_ONLY)).toBeInTheDocument()
    // Issue 954: the check is `testplan.schedule`, which the three manager roles hold too.
    expect(ENVIRONMENTS_READ_ONLY).toMatch(/QA lead.*release, project or product manager/)
    expect(row('env-1')).toHaveTextContent('ChromeBrowser0')
    expect(screen.queryByLabelText('Name')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
  })

  it('adds one, and a taken name stays typed with the server\'s sentence', async () => {
    service.createTestEnvironment.mockRejectedValueOnce(refused(409, TAKEN)).mockResolvedValueOnce(environment(3, 'Staging 2', { type: 'staging' }))
    show()
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: ' staging ' } })
    fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'staging' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(TAKEN)
    expect(toast.error).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Name')).toHaveValue(' staging ')
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Staging 2' } })
    expect(screen.queryByRole('alert')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Staging 2 added'))
    expect(service.createTestEnvironment.mock.calls).toEqual([
      [{ project_id: 'pr-1', name: 'staging', type: 'staging' }], [{ project_id: 'pr-1', name: 'Staging 2', type: 'staging' }],
    ])
    expect(screen.getByLabelText('Name')).toHaveValue('')
    expect(service.listTestEnvironments.mock.calls.length).toBeGreaterThan(1)
  })

  it('renames in its row, and cancel leaves it as it was', async () => {
    service.updateTestEnvironment.mockResolvedValue(environment(2, 'Staging EU'))
    show()
    await waitFor(() => expect(row('env-2')).toHaveTextContent('Staging'))
    fireEvent.click(within(row('env-2')).getByRole('button', { name: 'Edit' }))
    fireEvent.click(within(row('env-2')).getByRole('button', { name: 'Cancel' }))
    expect(row('env-2')).toHaveTextContent('Staging')
    fireEvent.click(within(row('env-2')).getByRole('button', { name: 'Edit' }))
    fireEvent.change(within(row('env-2')).getByLabelText('Name'), { target: { value: 'Staging EU' } })
    fireEvent.click(within(row('env-2')).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.updateTestEnvironment.mock.calls).toEqual([['env-2', { name: 'Staging EU', type: 'test' }]]))
    expect(toast.success).toHaveBeenCalledWith('Staging EU saved')
  })

  it('says what a delete leaves behind before it is confirmed', async () => {
    service.deleteTestEnvironment.mockResolvedValue(undefined)
    show()
    await waitFor(() => expect(row('env-2')).toHaveTextContent('Staging'))
    fireEvent.click(within(row('env-2')).getByRole('button', { name: 'Delete' }))
    expect(screen.getByTestId('environment-delete')).toHaveTextContent('Delete Staging? 3 runs keep its name.')
    fireEvent.click(within(row('env-1')).getByRole('button', { name: 'Delete' }))
    expect(screen.getByTestId('environment-delete')).toHaveTextContent('Delete Chrome? No run names it.')
    expect(service.deleteTestEnvironment).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete environment' }))
    await waitFor(() => expect(service.deleteTestEnvironment.mock.calls).toEqual([['env-1']]))
    expect(toast.success).toHaveBeenCalledWith('Chrome deleted')
  })

  it('says when there is none yet', async () => {
    service.listTestEnvironments.mockResolvedValue({ items: [] })
    show()
    expect(await screen.findByText(NO_ENVIRONMENTS)).toBeInTheDocument()
  })
})
