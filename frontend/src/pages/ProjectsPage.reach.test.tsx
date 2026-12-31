/**
 * Edit Project and New Project: what a QA lead may not change is not offered,
 * and the training opt-out has a control.
 *
 * The server lets only an administrator change a project's Splunk index and
 * OpenShift namespace (they decide where the project may read logs and pods
 * from). The form still let a QA lead type in both. Saving then failed as a
 * whole, with a toast, and took the lead's other edits with it; on New Project
 * a lead who filled in the namespace could not create the project at all. The
 * two inputs are now disabled for a non-administrator and say why, as the Jira
 * project key already did.
 *
 * `exclude_from_model_training` could only be set through the API. Edit
 * Project now has a checkbox for it.
 */
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/projectsService', () => ({
  projectsService: {
    list: vi.fn(async () => []),
    getAll: vi.fn(async () => []),
    create: vi.fn(async () => ({})),
    update: vi.fn(async () => ({})),
    remove: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
}))

const storeState = {
  setActiveProject: vi.fn(),
  refreshProjects: vi.fn(async () => []),
  activeProjectId: null,
  activeProject: null,
  projects: [],
}
vi.mock('@/store/projectStore', () => ({
  useProjectStore: (selector?: (s: typeof storeState) => unknown) =>
    (selector ? selector(storeState) : storeState),
  ALL_PROJECTS_ID: 'all',
}))

const permissions = vi.hoisted(() => ({ isAdmin: false, isQaLead: true, canEdit: true, canManageProjects: true }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => permissions }))

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}))

vi.mock('@/hooks/useAIConfig', () => ({ useAIConfig: () => ({ data: { ai_offline_mode: false } }) }))

import ProjectsPage from './ProjectsPage'
import { projectsService } from '@/services/projectsService'

const PROJECT = {
  id: 'p-1', name: 'Payments', slug: 'payments', description: '', is_active: true,
  splunk_index: 'payments-logs', ocp_namespace: 'payments-qa', jira_project_key: 'PAY',
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
}
const WHY = /Only an administrator can change this/

async function openEdit(project: Record<string, unknown> = PROJECT) {
  storeState.refreshProjects.mockImplementation(async () => [project] as never[])
  render(<ProjectsPage />)
  await screen.findByText(String(project.name))
  const card = screen.getByText(String(project.name), { selector: 'button' }).closest('.card') as HTMLElement
  fireEvent.click(within(card).getByTitle('Edit'))
  return screen.getByRole('region', { name: 'Edit Project' })
}

async function openCreate() {
  storeState.refreshProjects.mockImplementation(async () => [])
  render(<ProjectsPage />)
  fireEvent.click(await screen.findByRole('button', { name: /new project/i }))
  return screen.getByRole('region', { name: 'New Project' })
}

beforeEach(() => { permissions.isAdmin = false })
afterEach(() => {
  storeState.refreshProjects.mockImplementation(async () => [])
  vi.mocked(projectsService.update).mockClear()
})

describe('integration reach fields for a QA lead', () => {
  it('Edit Project shows the Splunk index and OCP namespace but does not let a lead change them', async () => {
    const section = await openEdit()
    for (const label of ['Splunk Index', 'OCP Namespace']) {
      const input = within(section).getByLabelText(label) as HTMLInputElement
      expect(input).toBeDisabled()
      expect(input.title).toMatch(WHY)
    }
    expect((within(section).getByLabelText('Splunk Index') as HTMLInputElement).value).toBe('payments-logs')
  })

  it('a lead can still save the fields that are theirs to change', async () => {
    const section = await openEdit()
    fireEvent.change(within(section).getByLabelText('Description'), { target: { value: 'Checkout and refunds' } })
    fireEvent.click(within(section).getByRole('button', { name: 'Save Changes' }))
    await waitFor(() => expect(projectsService.update).toHaveBeenCalledTimes(1))
    expect(projectsService.update).toHaveBeenCalledWith(PROJECT.id, { description: 'Checkout and refunds' })
  })

  it('New Project does not let a lead fill in the OCP namespace', async () => {
    const section = await openCreate()
    const input = within(section).getByLabelText(/ocp namespace/i) as HTMLInputElement
    expect(input).toBeDisabled()
    expect(input.title).toMatch(WHY)
  })

  it('an administrator can change both', async () => {
    permissions.isAdmin = true
    const section = await openEdit()
    for (const label of ['Splunk Index', 'OCP Namespace']) {
      const input = within(section).getByLabelText(label) as HTMLInputElement
      expect(input).not.toBeDisabled()
      expect(input.title).toBe('')
    }
  })
})

describe("Edit Project's training opt-out", () => {
  const LABEL = 'Keep this project out of model training'

  it('reads unticked for a project without the field, and ticking it sends exactly that field', async () => {
    const section = await openEdit()
    const box = within(section).getByLabelText(LABEL)
    expect(box).not.toBeChecked()
    expect(box).toHaveAccessibleDescription(expect.stringContaining('reads none of this project'))
    fireEvent.click(box)
    fireEvent.click(within(section).getByRole('button', { name: 'Save Changes' }))
    await waitFor(() => expect(projectsService.update).toHaveBeenCalledTimes(1))
    expect(projectsService.update).toHaveBeenCalledWith(PROJECT.id, { exclude_from_model_training: true })
  })

  it('reads the saved choice and leaves it out of a save that did not touch it', async () => {
    const section = await openEdit({ ...PROJECT, exclude_from_model_training: true })
    expect(within(section).getByLabelText(LABEL)).toBeChecked()
    fireEvent.change(within(section).getByLabelText('Description'), { target: { value: 'Payments' } })
    fireEvent.click(within(section).getByRole('button', { name: 'Save Changes' }))
    await waitFor(() => expect(projectsService.update).toHaveBeenCalledTimes(1))
    expect(projectsService.update).toHaveBeenCalledWith(PROJECT.id, { description: 'Payments' })
  })
})
