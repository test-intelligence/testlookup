/**
 * /test-management Suites, "Add test suite": the body it sends, the names it
 * refuses, and what a refused create leaves behind.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { suitesService } from '@/services/suitesService'
import { testManagementService, usersService } from '@/services/testManagementService'
import { userManagementService } from '@/services/userManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { TestSuite } from '@/types/suites'
import TestManagementPage from './TestManagementPage'

vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: () => false }))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return {
    ...real,
    usersService: { listUsers: vi.fn() },
    testManagementService: { ...real.testManagementService, listSuites: vi.fn(), listReviewsForRun: vi.fn() },
  }
})
vi.mock('@/services/suitesService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/suitesService')>()
  return { suitesService: { ...real.suitesService, list: vi.fn(), create: vi.fn() } }
})
vi.mock('@/services/userManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/userManagementService')>()
  return { ...real, userManagementService: { ...real.userManagementService, listProjectMembers: vi.fn() } }
})

const service = vi.mocked(testManagementService)
const create = vi.mocked(suitesService.create)

const CHECKOUT = {
  suite_name: 'Checkout', test_count: 2, passed_count: 2, failed_count: 0, pass_rate: 100, last_run_at: null, last_run_id: null,
}
const EMPTY_API = { ...CHECKOUT, suite_name: 'Checkout API', test_count: 0, passed_count: 0, pass_rate: null, empty: true, suite_id: 'suite-9' }

/** The tab with its form open. */
async function openForm() {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={['/test-management?tab=suites']}>
        <Routes>
          <Route path="/test-management" element={<TestManagementPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Add test suite' }))
  return form() as HTMLElement
}
const form = () => screen.queryByRole('region', { name: 'Add test suite' })
const field = (label: RegExp) => within(form() as HTMLElement).getByLabelText(label)
const type = (label: RegExp, value: string) => fireEvent.change(field(label), { target: { value } })
const submit = () => within(form() as HTMLElement).getByRole('button', { name: 'Create suite' })

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  act(() => {
    useAuthStore.setState({ user: { id: 'u-me', role: 'QA_LEAD' } as never })
    useProjectStore.setState({ activeProjectId: 'project-1', activeProject: { id: 'project-1', name: 'One' } as never })
  })
  service.listSuites.mockResolvedValue([CHECKOUT] as never)
  service.listReviewsForRun.mockResolvedValue([])
  vi.mocked(suitesService.list).mockResolvedValue({ items: [], total: 0 })
  vi.mocked(usersService.listUsers).mockResolvedValue([])
  vi.mocked(userManagementService.listProjectMembers).mockResolvedValue([
    { user_id: 'zoe', username: 'zoe', full_name: 'Zoe Lead', email: 'zoe@example.com', role: 'QA_LEAD' },
    { user_id: 'tim', username: 'tim', full_name: 'Tim Tester', email: 'tim@example.com', role: 'TESTER' },
  ] as never)
})
afterEach(() => {
  act(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: 'all', activeProject: null })
  })
})

describe('Add test suite', () => {
  it('creates the suite as typed in this project; the list is read again and shows it waiting for its first run', async () => {
    create.mockResolvedValue({ id: 'suite-9' } as TestSuite)
    await openForm()
    await waitFor(() => expect(field(/^Owner/)).toBeInTheDocument())
    expect(within(field(/^Owner/)).getAllByRole('option').map((option) => option.textContent)).toEqual([
      '— Use project default QA Lead —', 'Zoe Lead (zoe@example.com)',
    ])
    type(/^Suite name/, '  Checkout API ')
    type(/^Description/, ' The public endpoints ')
    fireEvent.change(field(/^Owner/), { target: { value: 'zoe' } })
    // Trimmed, without blanks and doubles.
    type(/^Tags/, 'smoke, api , ,smoke')
    service.listSuites.mockResolvedValue([CHECKOUT, EMPTY_API] as never)
    fireEvent.click(submit())

    await waitFor(() => expect(form()).toBeNull())
    expect(create.mock.calls).toEqual([[{
      project_id: 'project-1', name: 'Checkout API', description: 'The public endpoints', owner_user_id: 'zoe', tags: ['smoke', 'api'],
    }]])
    expect(toast.success).toHaveBeenCalledWith('Test suite "Checkout API" created')
    expect(screen.getByText('2 suites')).toBeInTheDocument()
    expect(document.getElementById('suite-card-Checkout API')).toHaveTextContent('Waiting for its first run')
  })

  it('a name alone sends no description, owner or tags', async () => {
    create.mockResolvedValue({ id: 'suite-9' } as TestSuite)
    await openForm()
    type(/^Suite name/, 'Search')
    type(/^Tags/, ' , ')
    fireEvent.click(submit())
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1))
    expect(create.mock.calls[0][0]).toEqual({ project_id: 'project-1', name: 'Search', description: null, owner_user_id: null, tags: null })
    await waitFor(() => expect(form()).toBeNull())
  })

  it('refuses a name of one character and a name this project has already, spaces around it or not', async () => {
    await openForm()
    expect(submit()).toBeDisabled()
    type(/^Suite name/, ' S ')
    expect(submit()).toBeDisabled()
    type(/^Suite name/, 'Se')
    expect(submit()).toBeEnabled()
    type(/^Suite name/, ' Checkout ')
    expect(within(form() as HTMLElement).getByText('A suite named “Checkout” already exists in this project.')).toBeInTheDocument()
    expect(submit()).toBeDisabled()
    type(/^Suite name/, 'Checkout 2')
    expect(within(form() as HTMLElement).queryByText(/already exists/)).toBeNull()
    expect(submit()).toBeEnabled()
    expect(create).not.toHaveBeenCalled()
  })

  it.each([
    ['the server\'s reason', { response: { status: 409, data: { detail: 'A suite with this name was archived' } } }, 'A suite with this name was archived'],
    ['a plain sentence when there is no answer', new Error('Network Error'), 'Failed to create test suite'],
  ])('a refused create shows %s and keeps what was typed', async (_case, reason, message) => {
    let refuse: (reason: unknown) => void = () => undefined
    create.mockReturnValueOnce(new Promise((_, reject) => { refuse = reject }))
    await openForm()
    type(/^Suite name/, 'Search')
    type(/^Description/, 'Finds things')
    fireEvent.click(submit())
    // While it is in flight it cannot be sent twice, nor cancelled.
    const busy = await within(form() as HTMLElement).findByRole('button', { name: /Creating…/ })
    expect(busy).toBeDisabled()
    expect(within(form() as HTMLElement).getByRole('button', { name: 'Cancel' })).toBeDisabled()
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1))
    await act(async () => { refuse(reason) })

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
    expect(toast.success).not.toHaveBeenCalled()
    expect(field(/^Suite name/)).toHaveValue('Search')
    expect(field(/^Description/)).toHaveValue('Finds things')
    expect(submit()).toBeEnabled()
    expect(service.listSuites).toHaveBeenCalledTimes(1)
  })

  it('without a QA lead on the project it says who will own the suite instead of an empty list', async () => {
    vi.mocked(userManagementService.listProjectMembers).mockResolvedValue([])
    create.mockResolvedValue({ id: 'suite-9' } as TestSuite)
    await openForm()
    expect(form()).toHaveTextContent('No project members have the QA Lead role yet. Leave unset to inherit the project\'s default QA lead')
    expect(within(form() as HTMLElement).queryByRole('combobox')).toBeNull()
    type(/^Suite name/, 'Search')
    fireEvent.click(submit())
    await waitFor(() => expect(create.mock.calls[0]?.[0]).toMatchObject({ name: 'Search', owner_user_id: null }))
    await waitFor(() => expect(form()).toBeNull())
  })

  it('is offered on a project without any suite, and Cancel sends nothing', async () => {
    service.listSuites.mockResolvedValue([])
    await openForm()
    expect(screen.getByText('No test suites yet')).toBeInTheDocument()
    expect(screen.getByText('No test suites found')).toBeInTheDocument()
    type(/^Suite name/, 'Search')
    fireEvent.click(within(form() as HTMLElement).getByRole('button', { name: 'Cancel' }))
    expect(form()).toBeNull()
    expect(create).not.toHaveBeenCalled()
  })
})
