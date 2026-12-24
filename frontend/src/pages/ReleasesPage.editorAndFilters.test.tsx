/**
 * The /releases list: creating and editing a release, a refused delete, the
 * status and search filters, and a form with typed text asking before
 * something else takes its place. Real release hooks over a mocked service.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { RouterProvider, createMemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { releasesService } from '@/services/releasesService'
import { userManagementService } from '@/services/userManagementService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import type { Release, ReleaseDetail } from '@/types/releases'
import ReleasesPage from './ReleasesPage'

vi.mock('@/services/releasesService', () => ({
  releasesService: {
    list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(),
    getGate: vi.fn(), getGateBaseline: vi.fn(), getPhaseGates: vi.fn(),
  },
}))
vi.mock('@/services/userManagementService', () => ({ userManagementService: { listProjectMembers: vi.fn() } }))
vi.mock('@/services/gitlabIntegrationService', () => ({ gitlabIntegrationService: { get: () => Promise.reject(new Error('404')) } }))
vi.mock('@/hooks/useAIConfig', () => ({ useAIConfig: () => ({ data: { ai_offline_mode: false } }) }))
vi.mock('@/hooks/useRuns', () => ({ useRuns: () => ({ data: { items: [] } }) }))
vi.mock('@/components/compliance/CompliancePackPanel', () => ({ default: () => null }))
vi.mock('@/hooks/useProjectCompliancePacks', () => ({
  useProjectCompliancePacks: () => ({ packs: [], total: 0, isLoading: false, isError: false, refresh: vi.fn() }),
}))
vi.mock('@/hooks/useActivityFeed', () => ({ useActivityFeed: () => ({ events: [], isLoading: false, error: undefined }) }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const svc = vi.mocked(releasesService)
const release = (id: string, name: string, status: string, over: Record<string, unknown> = {}) => ({
  id, project_id: 'proj-1', project_name: 'Project One', name, version: '1.0.0', description: null, status, planned_date: null,
  released_at: null, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', phases: [], owner: null, gate: null, ...over,
}) as unknown as Release
const CHECKOUT = release('rel-a', 'Checkout', 'in_progress', {
  version: '2.5.0', description: 'Payment retries', planned_date: '2026-11-03T00:00:00Z',
  phases: [{ id: 'ph-1', name: 'Regression', phase_type: 'qa_testing', status: 'pending', order_index: 1 }],
})
const BILLING = release('rel-b', 'Billing', 'planning')
const SEARCH = release('rel-c', 'Search', 'released')

/** What the server holds: a write below changes it. */
let stored: Release[]
const initial = useProjectStore.getState()
beforeEach(() => {
  vi.resetAllMocks()
  const project = { id: 'proj-1', name: 'Project One' }
  useProjectStore.setState({ activeProjectId: 'proj-1', activeProject: project as never, projects: [project] as never })
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
  stored = [CHECKOUT, BILLING, SEARCH]
  svc.list.mockImplementation(async () => ({ items: stored, total: stored.length }))
  svc.get.mockImplementation(async (id) =>
    ({ ...stored.find(r => r.id === id), linked_runs: [], outcomes: [], metrics: { total_runs: 0 } }) as unknown as ReleaseDetail)
  svc.getGate.mockResolvedValue(null)
  svc.getGateBaseline.mockResolvedValue({ comparable: false, reason: 'no baseline' } as never)
  svc.getPhaseGates.mockResolvedValue({ phases: [] } as never)
  vi.mocked(userManagementService.listProjectMembers).mockResolvedValue([])
})
afterEach(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState(initial)
})

function show(path = '/releases') {
  const router = createMemoryRouter(
    [{ path: '/releases', element: <ReleasesPage /> }, { path: '/releases/:releaseId', element: <ReleasesPage /> }],
    { initialEntries: [path] },
  )
  render(<SWRConfig value={{ provider: () => new Map(), shouldRetryOnError: false }}><RouterProvider router={router} /></SWRConfig>)
  return router
}
const card = (name: string) => screen.findByRole('article', { name: new RegExp(`^${name} `) })
const names = () => screen.queryAllByRole('article').map(a => a.getAttribute('aria-label')?.split(' ')[0])
const editor = (name: 'New Release' | 'Edit Release') => screen.getByRole('region', { name })
const button = (name: string | RegExp, within_: HTMLElement = document.body) => within(within_).getByRole('button', { name })
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

async function openNew() {
  await card('Checkout')
  fireEvent.click(button('New release'))
  return editor('New Release')
}
/** Checkout open beside the list, with its editor open. */
async function openEdit() {
  fireEvent.click(await card('Checkout'))
  const pane = await screen.findByRole('complementary', { name: 'Checkout 2.5.0' })
  await within(pane).findByRole('heading', { name: 'Linked Test Runs (0)' })
  fireEvent.click(button('Edit', pane))
  return { pane, form: editor('Edit Release') }
}

it('closing the release beside the list gives the focus back to the button that opened it', async () => {
  show()
  const opener = button('Copy phases from…', await card('Billing'))
  opener.focus()
  fireEvent.click(opener)
  const close = button('Close release', await screen.findByRole('complementary', { name: 'Billing 1.0.0' }))
  close.focus()
  fireEvent.click(close)
  await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
  expect(opener).toHaveFocus()
})

describe('New release', () => {
  it('sends every field for the selected project and lists the new release', async () => {
    svc.create.mockImplementation(async (body) => {
      const made = release('rel-new', body.name, body.status as string)
      stored = [...stored, made]
      return made
    })
    show()
    const form = await openNew()
    type('Release Name *', '  Mobile  ')
    type('Version', '4.0.0')
    type('Status', 'in_progress')
    type('Planned Release Date', '2026-12-24')
    type('Description', 'First mobile release')
    fireEvent.click(button('Create Release', form))
    expect(await card('Mobile')).toBeInTheDocument()
    expect(svc.create.mock.calls).toEqual([[{
      project_id: 'proj-1', name: 'Mobile', version: '4.0.0', description: 'First mobile release', status: 'in_progress',
      planned_date: '2026-12-24T00:00:00.000Z',
    }]])
    expect(toast.success).toHaveBeenCalledWith('Release created')
    expect(screen.queryByRole('region', { name: 'New Release' })).toBeNull()
  })

  it('needs a name: spaces are not one, and nothing is sent', async () => {
    show()
    const form = await openNew()
    type('Release Name *', '   ')
    fireEvent.click(button('Create Release', form))
    expect(toast.error).toHaveBeenCalledWith('Release name is required')
    expect(svc.create).not.toHaveBeenCalled()
  })

  it('a refused save keeps the form and what was typed, ready to try again', async () => {
    svc.create.mockRejectedValue(new Error('500'))
    show()
    const form = await openNew()
    type('Release Name *', 'Mobile')
    fireEvent.click(button('Create Release', form))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to save release'))
    expect(screen.getByLabelText('Release Name *')).toHaveValue('Mobile')
    await waitFor(() => expect(button('Create Release', form)).toBeEnabled())
  })

  it('goes away when the top bar moves to All projects: there is no project to create it in', async () => {
    show()
    await openNew()
    act(() => useProjectStore.getState().setAllProjects())
    await waitFor(() => expect(screen.queryByRole('region', { name: 'New Release' })).toBeNull())
    await card('Checkout')
    expect(screen.queryByRole('button', { name: 'New release' })).toBeNull()
  })
})

describe('Edit', () => {
  it('on the release’s own page saves the changed fields of that release', async () => {
    svc.update.mockResolvedValue(CHECKOUT)
    show('/releases/rel-a')
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    expect(screen.getByLabelText('Planned Release Date')).toHaveValue('2026-11-03')
    type('Release Name *', 'Checkout+')
    type('Planned Release Date', '2026-11-10')
    fireEvent.click(button('Save Changes'))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Release updated'))
    expect(svc.update.mock.calls).toEqual([['rel-a', {
      name: 'Checkout+', version: '2.5.0', description: 'Payment retries', status: 'in_progress', planned_date: '2026-11-10T00:00:00.000Z',
    }]])
    expect(screen.queryByRole('region', { name: 'Edit Release' })).toBeNull()
  })

  it('under All projects reads the owners of the release’s own project', async () => {
    stored = [{ ...CHECKOUT, project_id: 'proj-7' } as Release]
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
    show()
    await openEdit()
    await waitFor(() => expect(userManagementService.listProjectMembers).toHaveBeenCalled())
    expect(vi.mocked(userManagementService.listProjectMembers).mock.calls.map(c => c[0])).toEqual(['proj-7'])
  })

  it('a cleared description is sent as cleared', async () => {
    svc.update.mockResolvedValue(CHECKOUT)
    show()
    const { form } = await openEdit()
    type('Description', '')
    fireEvent.click(button('Save Changes', form))
    await waitFor(() => expect(svc.update).toHaveBeenCalledTimes(1))
    expect(Object.keys(JSON.parse(JSON.stringify(svc.update.mock.calls[0][1])))).toContain('description')
  })

  it('so is a cleared version; what the release never had is not sent', async () => {
    svc.update.mockResolvedValue(BILLING)
    show('/releases/rel-b')
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    type('Version', '')
    fireEvent.click(button('Save Changes'))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Release updated'))
    expect(JSON.parse(JSON.stringify(svc.update.mock.calls))).toEqual([['rel-b', { name: 'Billing', version: '', status: 'planning' }]])
  })

  it('an emptied date is refused, not reported as saved: the server cannot take it away', async () => {
    show()
    const { form } = await openEdit()
    type('Planned Release Date', '')
    fireEvent.click(button('Save Changes', form))
    expect(toast.error).toHaveBeenCalledWith('The planned release date can be changed, not removed. Pick a date.')
    expect(svc.update).not.toHaveBeenCalled()
    expect(editor('Edit Release')).toBeInTheDocument()
  })
})

describe('typed text is not lost to another form', () => {
  const question = (form: HTMLElement) => within(form).getByRole('group', { name: /^Discard your changes to/ })

  it('New release asks before it replaces a typed edit', async () => {
    show()
    const { form } = await openEdit()
    type('Description', 'Typed')
    fireEvent.click(button('New release'))
    fireEvent.click(button('Keep editing', question(form)))
    expect(screen.getByLabelText('Description')).toHaveValue('Typed')
    expect(screen.queryByRole('region', { name: 'New Release' })).toBeNull()
    fireEvent.click(button('New release'))
    fireEvent.click(button('Discard changes', question(form)))
    expect(editor('New Release')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Edit Release' })).toBeNull()
  })

  it('Edit asks before it replaces a typed new release', async () => {
    show()
    const form = await openNew()
    type('Release Name *', 'Mobile')
    fireEvent.click(await card('Checkout'))
    const pane = await screen.findByRole('complementary', { name: 'Checkout 2.5.0' })
    fireEvent.click(button('Edit', pane))
    expect(screen.getByLabelText('Release Name *')).toHaveValue('Mobile')
    fireEvent.click(button('Discard changes', question(form)))
    expect(screen.getByLabelText('Release Name *')).toHaveValue('Checkout')
  })

  it('Open full page asks first, then goes', async () => {
    const router = show()
    const { pane, form } = await openEdit()
    type('Description', 'Typed')
    fireEvent.click(within(pane).getByRole('link', { name: 'Open full page' }))
    expect(router.state.location.pathname).toBe('/releases')
    fireEvent.click(button('Discard changes', question(form)))
    await waitFor(() => expect(router.state.location.pathname).toBe('/releases/rel-a'))
  })

  it('a planning card’s Copy phases asks, then opens that release', async () => {
    const router = show()
    const { form } = await openEdit()
    type('Description', 'Typed')
    fireEvent.click(button('Copy phases from…', await card('Billing')))
    expect(router.state.location.search).toBe('?open=rel-a')
    fireEvent.click(button('Discard changes', question(form)))
    await waitFor(() => expect(router.state.location.search).toBe('?open=rel-b'))
  })
})

describe('the list', () => {
  it('filters by status and by name, and Clear filters brings everything back', async () => {
    show()
    await card('Checkout')
    // Each filter names how many releases it holds.
    fireEvent.click(button('planning1'))
    expect(names()).toEqual(['Billing'])
    fireEvent.click(button('released1'))
    expect(names()).toEqual(['Search'])
    fireEvent.change(screen.getByPlaceholderText(/^Search releases/), { target: { value: 'checkout' } })
    expect(screen.getByText('No releases match these filters.')).toBeInTheDocument()
    fireEvent.click(button('Clear filters'))
    expect(names()).toEqual(['Checkout', 'Billing', 'Search'])
    expect(screen.getByPlaceholderText(/^Search releases/)).toHaveValue('')
    // The name matches whatever the case, and spaces around the text do not count.
    fireEvent.change(screen.getByPlaceholderText(/^Search releases/), { target: { value: ' cHECK ' } })
    expect(names()).toEqual(['Checkout'])
  })

  it('a refused delete says so and keeps the release, open and listed', async () => {
    svc.delete.mockRejectedValue(new Error('409'))
    show()
    fireEvent.click(await card('Checkout'))
    const pane = await screen.findByRole('complementary', { name: 'Checkout 2.5.0' })
    fireEvent.click(button('Delete', pane))
    fireEvent.click(button('Delete', within(pane).getByRole('group', { name: /^Delete this release/ })))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to delete release'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(names()).toContain('Checkout')
    expect(pane).toBeInTheDocument()
  })

  it('an open release can take the whole width and give it back', async () => {
    show()
    fireEvent.click(await card('Checkout'))
    const pane = await screen.findByRole('complementary', { name: 'Checkout 2.5.0' })
    const layout = () => document.querySelector('[data-master-detail]')?.getAttribute('data-master-detail')
    expect(layout()).toBe('split')
    fireEvent.click(button('Expand the release to full width', pane))
    expect(layout()).toBe('expanded')
    fireEvent.click(button('Show the list beside the release'))
    expect(layout()).toBe('split')
  })

  it('Cancel closes Sync releases', async () => {
    show()
    await card('Checkout')
    fireEvent.click(button('Sync releases'))
    fireEvent.click(button('Cancel', screen.getByRole('region', { name: 'Sync releases' })))
    expect(screen.queryByRole('region', { name: 'Sync releases' })).toBeNull()
  })

  it('with no project selected it asks for one and reads nothing', () => {
    useProjectStore.setState({ activeProjectId: null, activeProject: null })
    show()
    expect(screen.getByText('No project selected')).toBeInTheDocument()
    expect(svc.list).not.toHaveBeenCalled()
  })
})
