/**
 * SuitesPage: what each action sends and what the list shows afterwards or
 * when it is refused, over the real hooks and shared cache
 * (`SuitesPage.test.tsx` covers the columns and the Delete question,
 * `SuitesPage.edit.test.tsx` where Edit opens).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { patchData } from '@/services/http'
import { suitesService } from '@/services/suitesService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import type { TestSuite } from '@/types/suites'
import type { SuiteAggregate } from './suite/useSuiteAggregates'
import SuitesPage from './SuitesPage'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/http', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/services/http')>()), patchData: vi.fn() }))
vi.mock('@/services/suitesService', () => ({ suitesService: { list: vi.fn(), create: vi.fn(), setDefault: vi.fn(), remove: vi.fn() } }))
vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/testManagementService')>()), testManagementService: { listSuites: vi.fn() },
}))
const service = vi.mocked(suitesService)

const suite = (id: string, name: string, over: Partial<TestSuite> = {}): TestSuite => ({
  id, name, project_id: 'project-1', description: null, is_default: false, tags: null, test_case_count: 3, created_at: '2026-10-01T09:00:00Z', updated_at: null, ...over,
})
const refused = (detail?: string) => ({ response: { status: 409, data: { detail } } })
/** What the server holds; every write below changes it, every read answers from it. */
let stored: TestSuite[]

function Where() { return <output data-testid="where">{useLocation().pathname}</output> }
function show() {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={['/suites']}><Where /><SuitesPage /></MemoryRouter>
    </SWRConfig>,
  )
}
async function open() { show(); await screen.findByText('All Tests') }
const row = (name: string) => within(screen.getByText(name).closest('tr') as HTMLElement)
const isDefault = (name: string) => row(name).queryByText('Default') !== null
const form = () => within(screen.getByRole('region', { name: 'New Test Suite' }))
const type = (label: string | RegExp, value: string) => fireEvent.change(form().getByLabelText(label), { target: { value } })
const where = () => screen.getByTestId('where').textContent

beforeEach(() => {
  vi.resetAllMocks()
  stored = [suite('s-all', 'All Tests', { is_default: true }), suite('s-smoke', 'Smoke')]
  service.list.mockImplementation(async () => ({ items: stored, total: stored.length }))
  vi.mocked(testManagementService.listSuites).mockResolvedValue([])
  act(() => {
    useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
    useProjectStore.setState({ activeProjectId: 'project-1', activeProject: { id: 'project-1', name: 'Web Shop' } as never, projects: [{ id: 'project-1', name: 'Web Shop' }] as never })
  })
})
afterEach(() => act(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null, projects: [] })
}))

describe('SuitesPage: Make default', () => {
  it('moves the Default mark to that suite, without opening it', async () => {
    service.setDefault.mockImplementationOnce(async (id) => { stored = stored.map((s) => ({ ...s, is_default: s.id === id })); return stored[1] })
    await open()
    expect([isDefault('All Tests'), isDefault('Smoke')]).toEqual([true, false])
    // The default suite offers neither: there is always one, and it cannot be deleted.
    expect(row('All Tests').queryByTitle('Make default')).toBeNull()
    expect(row('All Tests').queryByTitle('Delete')).toBeNull()
    fireEvent.click(row('Smoke').getByTitle('Make default'))
    await waitFor(() => expect([isDefault('All Tests'), isDefault('Smoke')]).toEqual([false, true]))
    expect(service.setDefault.mock.calls).toEqual([['s-smoke']])
    expect(toast.success).toHaveBeenCalledWith('"Smoke" is now the default suite')
    expect(where()).toBe('/suites')
  })

  it.each([
    { detail: 'Suite belongs to an archived project', says: 'Suite belongs to an archived project' },
    { detail: undefined, says: 'Failed to set default' },
  ])('a refusal says "$says" and leaves the mark where it was', async ({ detail, says }) => {
    service.setDefault.mockRejectedValueOnce(refused(detail))
    await open()
    fireEvent.click(row('Smoke').getByTitle('Make default'))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    expect(toast.success).not.toHaveBeenCalled()
    expect(isDefault('All Tests')).toBe(true)
  })
})

describe('SuitesPage: Delete', () => {
  const confirmDelete = () => {
    fireEvent.click(row('Smoke').getByTitle('Delete'))
    fireEvent.click(within(document.querySelector('[data-inline-confirm]') as HTMLElement).getByRole('button', { name: 'Delete' }))
  }

  it('takes the suite off the list', async () => {
    service.remove.mockImplementationOnce(async (id) => { stored = stored.filter((s) => s.id !== id) })
    await open()
    confirmDelete()
    await waitFor(() => expect(screen.queryByText('Smoke')).toBeNull())
    expect(service.remove.mock.calls).toEqual([['s-smoke']])
    expect(where()).toBe('/suites')
  })

  it.each([
    { detail: 'Suite still has 3 test cases', says: 'Suite still has 3 test cases' },
    { detail: undefined, says: 'Delete failed' },
  ])('a refusal says "$says" and keeps the suite', async ({ detail, says }) => {
    service.remove.mockRejectedValueOnce(refused(detail))
    await open()
    confirmDelete()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    expect(toast.success).not.toHaveBeenCalled()
    expect(screen.getByText('Smoke')).toBeInTheDocument()
  })
})

describe('SuitesPage: New suite', () => {
  const openForm = async () => { await open(); fireEvent.click(screen.getByRole('button', { name: /New suite/ })) }
  const create = () => form().getByRole('button', { name: /Create suite|Creating…/ })

  it('is made in the project of the top bar, its texts trimmed, and joins the list', async () => {
    let answer: () => void = () => undefined
    service.create.mockReturnValueOnce(new Promise((resolve) => {
      answer = () => { const made = suite('s-new', 'Regression'); stored = [...stored, made]; resolve(made) }
    }))
    await openForm()
    expect(form().queryByLabelText('Project')).toBeNull()
    type('Name', '   ')
    expect(create()).toBeDisabled()
    type('Name', '  Regression ')
    type(/^Description/, '  Every night  ')
    fireEvent.click(create())
    expect(create()).toBeDisabled()
    expect(create()).toHaveTextContent('Creating…')
    await act(async () => answer())
    expect(service.create.mock.calls).toEqual([[{ project_id: 'project-1', name: 'Regression', description: 'Every night' }]])
    expect(toast.success).toHaveBeenCalledWith('Suite "Regression" created in Web Shop')
    expect(await screen.findByText('Regression')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'New Test Suite' })).toBeNull()
  })

  it.each([
    { detail: 'A suite named "Smoke" exists', says: 'A suite named "Smoke" exists' },
    { detail: undefined, says: 'Failed to create suite' },
  ])('a refusal says "$says" and keeps the form as typed', async ({ detail, says }) => {
    service.create.mockRejectedValueOnce(refused(detail))
    await openForm()
    type('Name', 'Smoke')
    type(/^Description/, '   ')
    fireEvent.click(create())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    // No description is none, never an empty text.
    expect(service.create.mock.calls[0][0].description).toBeNull()
    expect(toast.success).not.toHaveBeenCalled()
    expect(form().getByLabelText('Name')).toHaveValue('Smoke')
    await waitFor(() => expect(create()).toBeEnabled())
  })

  it('a description the server finds too long is refused in words', async () => {
    service.create.mockRejectedValueOnce({ response: { status: 422, data: { detail: [{ loc: ['body', 'description'], msg: 'String should have at most 50000 characters', type: 'string_too_long' }] } } })
    await openForm()
    type('Name', 'Regression')
    type(/^Description/, 'x'.repeat(50_001))
    fireEvent.click(create())
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error).toHaveBeenCalledWith(expect.any(String))
  })
})

describe('SuitesPage: before a project is chosen', () => {
  it('it asks for one and reads no suites', async () => {
    act(() => useProjectStore.setState({ activeProjectId: null, activeProject: null } as never))
    show()
    expect(screen.getByRole('heading', { name: 'Select a project' })).toBeInTheDocument()
    expect(service.list).not.toHaveBeenCalled()
    expect(testManagementService.listSuites).not.toHaveBeenCalled()
  })
})

describe('SuitesPage: the row', () => {
  const ran = (over: Partial<SuiteAggregate>) => ({ suite_name: 'Smoke', empty: false, test_count: 3, run_count: 2, authored_count: 0, pass_rate: 90, total_executions: 9, failed_count: 0, last_run_at: '2026-10-05T09:00:00Z', ...over }) as SuiteAggregate

  it('opens the suite; its last-run link opens the run instead', async () => {
    vi.mocked(testManagementService.listSuites).mockResolvedValue([ran({ last_run_id: 'run-7' })])
    await open()
    // Issue 1000: the name is a link too, so the last-run link is asked for by its cell.
    const lastRun = () => (screen.getByText('Smoke').closest('tr') as HTMLElement).querySelector('[data-col="last-run"]') as HTMLElement
    const link = await waitFor(() => within(lastRun()).getByRole('link'))
    fireEvent.click(link)
    expect(where()).toBe('/runs/run-7')
    fireEvent.click(screen.getByText('Smoke'))
    expect(where()).toBe('/suites/s-smoke')
    expect(vi.mocked(testManagementService.listSuites).mock.calls).toEqual([['project-1']])
  })

  it('a last run without an id is a time, not a link', async () => {
    vi.mocked(testManagementService.listSuites).mockResolvedValue([ran({ last_run_id: null as never })])
    await open()
    await row('Smoke').findByText('90.0%')
    // Issue 1000: the row's only link is its name (to the suite); the last run is text.
    const lastRun = (screen.getByText('Smoke').closest('tr') as HTMLElement).querySelector('[data-col="last-run"]') as HTMLElement
    expect(within(lastRun).queryByRole('link')).toBeNull()
    expect(row('Smoke').getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['/suites/s-smoke'])
    expect(lastRun).toHaveTextContent(/ago$/)
  })

  it('Edit saves the changed field, closes, and the list shows the new name', async () => {
    vi.mocked(patchData).mockImplementationOnce(async () => { stored = stored.map((s) => (s.id === 's-smoke' ? { ...s, name: 'Smoke nightly' } : s)); return stored[1] })
    await open()
    fireEvent.click(screen.getByRole('button', { name: 'Edit Smoke' }))
    const edit = within(screen.getByRole('region', { name: 'Edit suite' }))
    fireEvent.change(edit.getByLabelText('Name'), { target: { value: 'Smoke nightly' } })
    fireEvent.click(edit.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Smoke nightly')).toBeInTheDocument()
    expect(vi.mocked(patchData).mock.calls).toEqual([['/api/v1/suites/s-smoke', { name: 'Smoke nightly' }, { suppressToast: true }]])
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Edit suite' })).toBeNull())
  })

  it('Edit left unchanged closes at once', async () => {
    await open()
    fireEvent.click(screen.getByRole('button', { name: 'Edit Smoke' }))
    fireEvent.click(within(screen.getByRole('region', { name: 'Edit suite' })).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name: 'Edit suite' })).toBeNull()
    expect(patchData).not.toHaveBeenCalled()
  })
})
