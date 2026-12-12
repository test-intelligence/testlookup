import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SWRConfig, useSWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ConsolidatedEmailCard from './ConsolidatedEmailCard'
import { emailReportContent } from '@/services/emailReportContent'
import * as service from '@/services/consolidatedEmailService'
import { projectsService } from '@/services/projectsService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore, type User } from '@/store/authStore'
import type { Project } from '@/types/projects'

const projects = Array.from({ length: 11 }, (_, n) => ({ id: String(n), name: 'Project ' + n } as Project))

async function openForm() {
  render(<SWRConfig value={{ provider: () => new Map() }}><ConsolidatedEmailCard /></SWRConfig>)
  fireEvent.click(screen.getByRole('button', { name: 'Consolidated email report' }))
  return screen.findByRole('combobox', { name: 'Add project' })
}

function select(field: HTMLElement, value: string) {
  fireEvent.change(field, { target: { value } })
}

beforeEach(() => {
  useAuthStore.setState({ user: { id: 'human', role: 'TESTER', email: 'tester@example.test' } as User })
  vi.spyOn(projectsService, 'list').mockResolvedValue(projects)
  vi.spyOn(emailReportContent, 'personal').mockImplementation(async id => ({
    roles: ['TESTER'], can_manage_roles: false, using_defaults: false, available_sections: ['suites'],
    selected_sections: id === '0' ? ['suites'] : [],
  }))
  vi.spyOn(testManagementService, 'listSuites').mockResolvedValue([])
})
afterEach(() => vi.restoreAllMocks())

describe('consolidated email report', () => {
  it('limits the selection to accessible projects and removes their suite filters when removed', async () => {
    const picker = await openForm()
    const submit = screen.getByRole('button', { name: 'Send consolidated report' })
    select(picker, '0')
    expect(submit).toBeDisabled()
    const first = within(screen.getByRole('group', { name: 'Project 0' }))
    await waitFor(() => expect(first.getByRole('option', { name: 'Selected suites' })).toBeEnabled())
    select(first.getByLabelText('Suite scope'), 'selected')
    fireEvent.change(first.getByLabelText('Suite name 1'), { target: { value: 'Login' } })
    fireEvent.click(first.getByRole('button', { name: 'Add suite' }))
    fireEvent.change(first.getByLabelText('Suite name 2'), { target: { value: ' login ' } })
    select(picker, '1')
    expect(first.getByRole('alert')).toHaveTextContent('unique')
    expect(submit).toBeDisabled()
    expect(within(screen.getByRole('group', { name: 'Project 1' })).getByRole('option', { name: 'Selected suites' })).toBeDisabled()
    expect(testManagementService.listSuites).toHaveBeenCalledWith('0', { suppressToast: true })
    expect(testManagementService.listSuites).not.toHaveBeenCalledWith('1', expect.anything())
    fireEvent.click(first.getByRole('button', { name: 'Remove project Project 0' }))
    select(picker, '0')
    expect(within(screen.getByRole('group', { name: 'Project 0' })).getByLabelText('Suite scope')).toHaveValue('all')
    for (let n = 2; n < 10; n++) select(picker, String(n))
    expect(picker).toBeDisabled()
    expect(submit).toBeEnabled()
  })

  it('preserves choices after an error and prevents another submission while the message is being sent', async () => {
    let accept!: () => void
    const send = vi.spyOn(service, 'emailConsolidatedReport').mockRejectedValueOnce({
      response: { data: { detail: 'Email delivery is unavailable.' } },
    }).mockImplementationOnce(() => new Promise(resolve => {
      accept = () => resolve({ status: 'sent', sent_to: 1, window_days: 14 })
    }))
    const picker = await openForm()
    select(picker, '0')
    select(picker, '1')
    select(screen.getByLabelText('Report window'), '14')
    const submit = screen.getByRole('button', { name: 'Send consolidated report' })
    fireEvent.click(submit)
    expect(await screen.findByRole('alert')).toHaveTextContent('Email delivery is unavailable.')
    fireEvent.click(submit)
    expect(screen.getByRole('button', { name: 'Sending…' })).toBeDisabled()
    const toggle = screen.getByRole('button', { name: 'Consolidated email report' })
    fireEvent.click(toggle)
    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: 'Sending…' })).toBeDisabled()
    await act(async () => accept())
    expect(await screen.findByRole('status')).toHaveTextContent('Report sent to tester@example.test.')
    expect(send).toHaveBeenLastCalledWith([{ project_id: '0', suites: [] }, { project_id: '1', suites: [] }], 14)
  })

  it('keeps a previously selected scope from widening silently when role access changes', async () => {
    function Revalidate() {
      const { mutate } = useSWRConfig()
      return <button onClick={() => void mutate(['email-report-content', '0', 'human'])}>Refresh policy</button>
    }
    const send = vi.spyOn(service, 'emailConsolidatedReport').mockResolvedValue({ status: 'sent', sent_to: 1, window_days: 7 })
    render(<SWRConfig value={{ provider: () => new Map() }}><Revalidate /><ConsolidatedEmailCard /></SWRConfig>)
    fireEvent.click(screen.getByRole('button', { name: 'Consolidated email report' }))
    const picker = await screen.findByLabelText('Add project')
    select(picker, '0')
    select(picker, '1')
    const first = within(screen.getByRole('group', { name: 'Project 0' }))
    await waitFor(() => expect(first.getByRole('option', { name: 'Selected suites' })).toBeEnabled())
    select(first.getByLabelText('Suite scope'), 'selected')
    fireEvent.change(first.getByLabelText('Suite name 1'), { target: { value: 'Login' } })
    vi.mocked(emailReportContent.personal).mockResolvedValue({
      available_sections: ['results'], selected_sections: ['results'], roles: ['VIEWER'], using_defaults: true, can_manage_roles: false,
    })
    fireEvent.click(screen.getByText('Refresh policy'))
    await first.findByText('Suite breakdown is unavailable for this project.')
    expect(first.getByLabelText('Suite name 1')).toHaveValue('Login')
    const submit = screen.getByRole('button', { name: 'Send consolidated report' })
    fireEvent.click(submit)
    expect(send).not.toHaveBeenCalled()
    select(first.getByLabelText('Suite scope'), 'all')
    fireEvent.click(submit)
    expect(await screen.findByRole('status')).toHaveTextContent('Report sent')
  })

  it('does not expose the form or fetch projects for a machine identity', () => {
    useAuthStore.setState({ user: { id: 'agent', role: 'AGENT' } as User })
    render(<ConsolidatedEmailCard />)
    expect(screen.queryByRole('button', { name: /consolidated/i })).toBeNull()
    expect(projectsService.list).not.toHaveBeenCalled()
  })
})
