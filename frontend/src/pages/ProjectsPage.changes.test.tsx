/**
 * /projects against a server that keeps what it is sent: creating, editing,
 * archiving and restoring a project, and what a refusal leaves on the screen.
 * The real project store runs, so "the project in use" is what the top bar shows.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { projectsService } from '@/services/projectsService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { Project } from '@/types/projects'
import ProjectsPage from './ProjectsPage'

vi.mock('@/services/projectsService', () => ({
  projectsService: { list: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), listWithArchived: vi.fn(), restore: vi.fn() },
}))
vi.mock('@/services/appSettingsService', () => ({ appSettingsService: { getAIMode: async () => ({ ai_offline_mode: false }) } }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

const svc = vi.mocked(projectsService)
const project = (id: string, name: string, over: Partial<Project> = {}) => ({
  id, name, slug: name.toLowerCase(), description: `About ${name}`, is_active: true, created_at: '2026-01-07T09:00:00Z', tags: [], ...over,
}) as Project
const refusal = (status = 400) => Object.assign(new Error('refused'), { response: { status, data: { detail: null } } })

/** The projects the server holds. */
let stored: Project[]
const initialProject = useProjectStore.getState()
const initialAuth = useAuthStore.getState()

beforeEach(() => {
  vi.resetAllMocks()
  stored = [
    project('p1', 'Web', { start_date: '2026-02-01T00:00:00Z' }), project('p2', 'Mobile'),
    project('p3', 'Legacy', { is_active: false, archived_at: '2026-10-20T10:00:00Z' }),
  ]
  useProjectStore.setState({ activeProjectId: 'all', activeProject: null, projects: [] })
  useAuthStore.setState({ user: { id: 'me', role: 'ADMIN' } as never })
  svc.list.mockImplementation(async () => stored.filter(p => p.is_active))
  svc.listWithArchived.mockImplementation(async () => stored)
  svc.create.mockImplementation(async (body) => {
    const made = project('new', body.name as string, body)
    stored = [...stored, made]
    return made
  })
  // routers/projects.py applies `model_dump(exclude_none=True)`: a null means "keep what is stored".
  svc.update.mockImplementation(async (id, body) => {
    const sent = Object.fromEntries(Object.entries(body).filter(([, value]) => value !== null))
    stored = stored.map(p => (p.id === id ? { ...p, ...sent } as Project : p))
    return stored.find(p => p.id === id) as Project
  })
  svc.delete.mockImplementation(async (id) => { stored = stored.map(p => (p.id === id ? { ...p, is_active: false } : p)) })
})
afterEach(() => {
  useProjectStore.setState(initialProject)
  useAuthStore.setState(initialAuth)
})

const inUse = () => useProjectStore.getState().activeProjectId
// An active project's name is a button (issue 1000); an archived one's is text.
const card = (name: string) => screen.getByText(name, { selector: 'button, p' }).closest('.card') as HTMLElement
const click = (name: string, within_: HTMLElement = document.body) => fireEvent.click(within(within_).getByRole('button', { name }))
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

function show() {
  render(<SWRConfig value={{ provider: () => new Map(), shouldRetryOnError: false }}><ProjectsPage /></SWRConfig>)
}
async function openNew() {
  show()
  await screen.findByText('Web')
  click('New Project')
}
async function openEdit() {
  show()
  await screen.findByText('Web')
  click('Edit Web')
}

describe('New Project', () => {
  it('sends what was typed, lists the project and makes it the one in use', async () => {
    await openNew()
    type('Project Name *', 'Pay Gateway')
    expect(screen.getByLabelText('Slug *')).toHaveValue('pay-gateway')
    type('Slug *', 'Pay Gate!')
    type('Description', 'Cards')
    click('Integrations (optional)')
    type('Jira Project Key', 'pay')
    type('OCP Namespace', 'qa-pay')
    click('Create Project')
    expect(await screen.findByText('Pay Gateway')).toBeInTheDocument()
    expect(svc.create.mock.calls).toEqual([[
      { name: 'Pay Gateway', slug: 'pay-gate', description: 'Cards', jira_project_key: 'PAY', ocp_namespace: 'qa-pay' },
    ]])
    await waitFor(() => expect(inUse()).toBe('new'))
    expect(screen.queryByRole('region', { name: 'New Project' })).toBeNull()
  })

  it('Cancel puts the form away, sends nothing, and the next one opens empty', async () => {
    await openNew()
    type('Project Name *', 'Pay')
    click('Cancel', screen.getByRole('region', { name: 'New Project' }))
    expect(screen.queryByRole('region', { name: 'New Project' })).toBeNull()
    click('New Project')
    expect(screen.getByLabelText('Project Name *')).toHaveValue('')
    expect(svc.create).not.toHaveBeenCalled()
  })

  it('a name of spaces is not sent', async () => {
    await openNew()
    type('Project Name *', '   ')
    type('Slug *', 'spaces')
    click('Create Project')
    expect(svc.create).not.toHaveBeenCalled()
    expect(screen.getByRole('region', { name: 'New Project' })).toBeInTheDocument()
  })

  it('a refusal keeps what was typed and the project in use', async () => {
    svc.create.mockRejectedValue(refusal(409))
    useProjectStore.setState({ activeProjectId: 'p2' })
    await openNew()
    type('Project Name *', 'Web')
    click('Create Project')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to create project'))
    expect(screen.getByLabelText('Project Name *')).toHaveValue('Web')
    expect(screen.getByRole('button', { name: 'Create Project' })).toBeEnabled()
    expect(inUse()).toBe('p2')
  })

  it.each([
    ['fails', async () => { throw refusal(503) }],
    ['answers the old list, then fails', vi.fn()],
  ])('is still the one in use when reading the list again %s', async (_label, read) => {
    await openNew()
    const old = stored
    if (vi.isMockFunction(read)) read.mockResolvedValueOnce(old).mockRejectedValue(refusal(503))
    svc.list.mockImplementation(read as never)
    type('Project Name *', 'Pay')
    click('Create Project')
    await waitFor(() => expect(inUse()).toBe('new'))
    expect(toast.success).toHaveBeenCalledWith('Project created')
    expect(toast.error).not.toHaveBeenCalled()
    expect(card('Web')).toBeInTheDocument()
  })
})

it('a card click puts that project in use; Edit and Archive do not', async () => {
  show()
  fireEvent.click(await screen.findByText('Mobile'))
  expect(inUse()).toBe('p2')
  click('Edit Web')
  click('Archive Web')
  expect(inUse()).toBe('p2')
})

describe('Edit Project', () => {
  it('sends only what changed, and the card shows it', async () => {
    await openEdit()
    type('Project Name *', ' Web shop ')
    type('Description', 'The shop')
    type('Start Date', '2026-03-01')
    type('End Date', '2026-04-30')
    type('Tags (comma-separated)', 'cart, , checkout ')
    type('Jira Project Key', 'shop')
    click('Save Changes')
    expect(await screen.findByText('Web shop')).toBeInTheDocument()
    expect(svc.update.mock.calls).toEqual([['p1', {
      name: 'Web shop', description: 'The shop', jira_project_key: 'SHOP', tags: ['cart', 'checkout'],
      start_date: '2026-03-01T00:00:00.000Z', end_date: '2026-04-30T00:00:00.000Z',
    }]])
    for (const text of ['The shop', 'Jira: SHOP', 'Start: 2026-03-01', 'End: 2026-04-30', 'cart', 'checkout']) {
      expect(within(card('Web shop')).getByText(text)).toBeInTheDocument()
    }
    expect(screen.queryByRole('region', { name: 'Edit Project' })).toBeNull()
  })

  it('a name of spaces is refused before anything is sent', async () => {
    await openEdit()
    type('Project Name *', '  ')
    click('Save Changes')
    expect(toast.error).toHaveBeenCalledWith('Name is required')
    expect(svc.update).not.toHaveBeenCalled()
    expect(screen.getByRole('region', { name: 'Edit Project' })).toBeInTheDocument()
  })

  it('with nothing changed sends nothing and says so', async () => {
    await openEdit()
    click('Save Changes')
    await waitFor(() => expect(toast).toHaveBeenCalledWith('No changes to save'))
    expect(svc.update).not.toHaveBeenCalled()
    expect(screen.queryByRole('region', { name: 'Edit Project' })).toBeNull()
  })

  it('Cancel drops what was typed', async () => {
    await openEdit()
    type('Description', 'half a tho')
    click('Cancel')
    expect(svc.update).not.toHaveBeenCalled()
    click('Edit Web')
    expect(screen.getByLabelText('Description')).toHaveValue('About Web')
  })

  it('a cleared Description is gone from the card', async () => {
    await openEdit()
    expect(within(card('Web')).getByText('About Web')).toBeInTheDocument()
    type('Description', '')
    click('Save Changes')
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Edit Project' })).toBeNull())
    await waitFor(() => expect(svc.list).toHaveBeenCalledTimes(2))
    expect(within(card('Web')).queryByText('About Web')).toBeNull()
  })

  it.each([['Start Date', 'start'], ['End Date', 'end']])('a cleared %s is refused at the field: the server cannot take a date away', async (label, which) => {
    stored = stored.map(p => ({ ...p, end_date: '2026-06-30T00:00:00Z' }))
    await openEdit()
    type(label, '')
    click('Save Changes')
    expect(screen.getByLabelText(label)).toHaveAccessibleDescription(`The ${which} date can be changed, not removed. Pick a date.`)
    expect(svc.update).not.toHaveBeenCalled()
    expect(toast.error).not.toHaveBeenCalled()
    type(label, '2026-07-01')
    expect(screen.queryByRole('alert')).toBeNull()
    click('Save Changes')
    await waitFor(() => expect(svc.update.mock.calls).toEqual([['p1', { [`${which}_date`]: '2026-07-01T00:00:00.000Z' }]]))
  })
})

describe('Archive', () => {
  it('takes the card away and, for the project in use, goes back to all projects', async () => {
    useProjectStore.setState({ activeProjectId: 'p1' })
    show()
    await screen.findByText('Web')
    click('Archive Web')
    click('Archive', screen.getByRole('group', { name: /^Archive project/ }))
    await waitFor(() => expect(screen.queryByText('Web')).toBeNull())
    expect(svc.delete.mock.calls).toEqual([['p1']])
    expect(inUse()).toBe('all')
  })

  it('a refusal keeps the card', async () => {
    svc.delete.mockRejectedValue(refusal())
    show()
    await screen.findByText('Web')
    click('Archive Web')
    click('Archive', screen.getByRole('group', { name: /^Archive project/ }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to archive project'))
    expect(card('Web')).toBeInTheDocument()
    expect(toast.success).not.toHaveBeenCalled()
  })
})

describe('the archived projects', () => {
  it('a failed read says so, and is not "none"', async () => {
    svc.listWithArchived.mockRejectedValue(refusal(503))
    show()
    click('Archived')
    expect(await screen.findByText('Could not load the archived projects.')).toBeInTheDocument()
    expect(screen.queryByTestId('no-archived-projects')).toBeNull()
  })

  it('says when there are none', async () => {
    stored = stored.filter(p => p.is_active)
    show()
    click('Archived')
    expect(await screen.findByText('No archived projects.')).toBeInTheDocument()
  })

  it('a refused restore names the project and keeps the question; Cancel closes it', async () => {
    svc.restore.mockRejectedValue(refusal())
    show()
    click('Archived')
    const list = await screen.findByTestId('archived-projects')
    click('Restore', list)
    const question = screen.getByRole('group', { name: /^Restore project/ })
    click('Restore', question)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Could not restore Legacy.'))
    expect(svc.restore.mock.calls).toEqual([['p3']])
    await waitFor(() => expect(card('Legacy').querySelector('button')).toBeEnabled())
    click('Cancel', screen.getByRole('group', { name: /^Restore project/ }))
    expect(screen.queryByRole('group', { name: /^Restore project/ })).toBeNull()
    expect(card('Legacy')).toBeInTheDocument()
  })
})

it('a failed projects read is not shown as "No projects yet"', async () => {
  svc.list.mockRejectedValue(refusal(503))
  show()
  await act(async () => { await Promise.allSettled(svc.list.mock.results.map(r => r.value)) })
  expect(screen.queryByText('No projects yet')).toBeNull()
})

it('it says why, and Retry reads the projects; there are none only when the server says so', async () => {
  svc.list.mockRejectedValueOnce(refusal(503)).mockResolvedValue([])
  show()
  expect(screen.queryByText('No projects yet')).toBeNull()
  click('Retry', await screen.findByTestId('projects-unavailable'))
  expect(await screen.findByText('No projects yet')).toBeInTheDocument()
  expect(screen.queryByTestId('projects-unavailable')).toBeNull()
})

it('the first project, saved but not read back, is not "none" either', async () => {
  stored = []
  show()
  await screen.findByText('No projects yet')
  click('New Project')
  svc.list.mockRejectedValue(refusal(503))
  type('Project Name *', 'Pay')
  click('Create Project')
  expect(await screen.findByTestId('projects-unavailable')).toBeInTheDocument()
  expect(screen.queryByText('No projects yet')).toBeNull()
})

it.each([
  ['Edit', 'Edit Web', () => { type('Description', 'The shop'); click('Save Changes') }, 'Project updated'],
  ['New Project', 'New Project', () => { type('Project Name *', 'Pay'); click('Create Project') }, 'Project created'],
])('after %s a list that cannot be read again says so over the cards it had', async (_label, open, save, done) => {
  show()
  await screen.findByText('Web')
  click(open)
  svc.list.mockRejectedValue(refusal(503))
  save()
  expect(await screen.findByTestId('projects-unavailable')).toBeInTheDocument()
  expect(toast.success).toHaveBeenCalledWith(done)
  expect(card('Web')).toBeInTheDocument()
})
