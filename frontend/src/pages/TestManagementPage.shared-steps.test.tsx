/**
 * TM-6 L2 and L4 on /test-management: shared steps and files on test cases.
 *
 *  - More offers the Shared steps section only while the project has them on; a link opens it either way;
 *  - the open shared steps leave the address with their project;
 *  - the page tells the test cases which of the two are on.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuditLog, useTestCase, useTestCases } from '@/hooks/useTestManagement'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { LOGIN_DETAIL, LOGIN_ID, LOGIN_STEPS, LOGIN_USE, LONGER_STEPS, SHARED_LIST, from, numbered, step } from '@/test/sharedStepsFixtures'
import type { ManagedTestCase } from '@/types/test-management'
import TestManagementPage, { TestCasesTab } from './TestManagementPage'

const flags = vi.hoisted(() => ({ on: new Set<string>() }))
const http = vi.hoisted(() => ({ sharedList: vi.fn(), sharedGet: vi.fn(), rules: vi.fn(), addFile: vi.fn() }))
vi.mock('@/hooks/useFeatureFlags', () => ({
  useFeatureEnabled: (key: string) => flags.on.has(key), useFeatureFlagStatus: (key: string) => flags.on.has(key),
}))
vi.mock('@/pages/test-management/SharedStepsTab', () => ({ default: ({ projectId }: { projectId: string }) => <p>shared steps of {projectId}</p> }))
vi.mock('@/services/sharedStepsService', () => ({ sharedStepsService: { list: http.sharedList, get: http.sharedGet } }))
vi.mock('@/services/testCaseFilesService', () => ({ testCaseFilesService: { rules: http.rules, add: http.addFile, read: vi.fn() } }))
vi.mock('@/hooks/useTestManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useTestManagement')>(),
  useAuditLog: vi.fn(), useTestCases: vi.fn(), useTestCase: vi.fn(),
}))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: () => true }) }))
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [], isLoading: false }) }))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testCaseEditingService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testCaseEditingService')>(),
  testCaseEditingService: { bulkUpdate: vi.fn(), updateCase: vi.fn(), getCaseFresh: vi.fn() },
}))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return { ...real, testManagementService: { ...real.testManagementService, createCase: vi.fn(), getCase: vi.fn() } }
})

const updateCase = vi.mocked(testCaseEditingService.updateCase)
const createCase = vi.mocked(testManagementService.createCase)
const caseFile = (n: number, file_name: string) => ({
  id: `file-${n}`, file_name, media_type: 'text/csv', size_bytes: 2048, scan_status: 'clean', uploaded_by_name: null, uploaded_at: '2026-12-01T10:00:00Z',
})
const CARD: ManagedTestCase = {
  id: 'c-1', project_id: 'project-1', title: 'Pay by card', test_type: 'functional', priority: 'medium', severity: 'major', test_suite_id: null,
  status: 'draft', version: 3, is_automated: false, automation_status: 'not_automated', ai_generated: false, source: 'managed',
  allowed_actions: ['activate'], created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-09T00:00:00Z',
  steps: numbered([step(1, 'Pay'), ...from(LOGIN_STEPS)]), shared_steps: [LOGIN_USE], files: [caseFile(1, 'cards.csv')], file_ids: ['file-1'],
}
const project = (id: string) => ({ activeProjectId: id, activeProject: { id, name: id, slug: id } as never })
const Address = () => <output data-testid="address">{useLocation().search}</output>
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

function show(path: string) {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <MemoryRouter initialEntries={[path]}><TestManagementPage /><Address /></MemoryRouter>
    </SWRConfig>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  flags.on = new Set(['test_case_shared_steps', 'test_case_files'])
  act(() => useAuthStore.setState({ user: { id: 'u-1', role: 'QA_LEAD' } as never }))
  useProjectStore.setState(project('project-1'))
  vi.mocked(useAuditLog).mockReturnValue({ data: undefined } as ReturnType<typeof useAuditLog>)
  vi.mocked(useTestCases).mockReturnValue({
    data: { items: [CARD], total: 1, page: 1, size: 25, pages: 1 }, error: undefined, isLoading: false, mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTestCases>)
  vi.mocked(useTestCase).mockReturnValue({ data: undefined } as ReturnType<typeof useTestCase>)
  http.sharedList.mockResolvedValue(SHARED_LIST)
  http.sharedGet.mockResolvedValue(LOGIN_DETAIL)
  http.rules.mockResolvedValue({ extensions: ['csv'], max_bytes: 100, per_case: 10 })
  http.addFile.mockImplementation(async (_project: string, file: File) => caseFile(2, file.name))
})

describe('More › Shared steps', () => {
  it.each([[true, 1], [false, 0]])('with shared steps on = %s the menu offers %i entry', async (on, entries) => {
    if (!on) flags.on.delete('test_case_shared_steps')
    show('/test-management?tab=shared-steps')
    expect(await screen.findByText('shared steps of project-1')).toBeInTheDocument()
    fireEvent.click(screen.getByText(/^More/))
    expect(await screen.findByRole('menuitem', { name: 'Audit log' })).toBeInTheDocument()
    expect(screen.queryAllByRole('menuitem', { name: 'Shared steps' })).toHaveLength(entries)
  })

  it('another project does not open the shared steps of the one before', async () => {
    show(`/test-management?tab=shared-steps&shared=${LOGIN_ID}`)
    await screen.findByText('shared steps of project-1')
    act(() => { useProjectStore.setState(project('project-2')) })
    expect(await screen.findByText('shared steps of project-2')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('address').textContent).toBe('?tab=shared-steps'))
  })
})

describe('a test case', () => {
  const openCase = async () => {
    show('/test-management?tab=cases')
    fireEvent.click(await screen.findByText('Pay by card'))
    await screen.findByRole('link', { name: 'Log in' })
  }

  it('shows its shared steps and its files', async () => {
    await openCase()
    expect(document.querySelector('[data-shared-steps="Log in"]')).toHaveTextContent('Open the sign-in page')
    expect(within(document.querySelector('[data-case-files]') as HTMLElement).getByRole('button', { name: 'cards.csv' })).toBeInTheDocument()
  })

  it('is saved with the shared steps at their newest version and a new file', async () => {
    updateCase.mockResolvedValue({ ...CARD, version: 4 })
    await openCase()
    press('Edit')
    press('Update to version 3')
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Update to version 3' })).toBeNull())
    expect(await screen.findByRole('combobox', { name: 'Add shared steps' })).toBeInTheDocument()
    fireEvent.change(await screen.findByLabelText('Files to attach', { selector: 'input' }), { target: { files: [new File(['x'], 'more.csv')] } })
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
    await screen.findByRole('button', { name: 'more.csv' })
    press('Save changes')
    await waitFor(() => expect(updateCase).toHaveBeenCalledTimes(1))
    expect(updateCase.mock.calls[0]).toEqual(['c-1', {
      expected_version: 3, steps: numbered([step(1, 'Pay'), ...from(LONGER_STEPS, LOGIN_ID, 3)]), file_ids: ['file-1', 'file-2'],
    }])
  })

  it('a new one is made with them', async () => {
    createCase.mockResolvedValue({ ...CARD, id: 'c-9' })
    show('/test-management?tab=cases')
    fireEvent.click(await screen.findByRole('button', { name: /new test case/i }))
    fireEvent.change(await screen.findByLabelText(/^Title/), { target: { value: 'Pay by phone' } })
    fireEvent.change(await screen.findByRole('combobox', { name: 'Add shared steps' }), { target: { value: LOGIN_ID } })
    await waitFor(() => expect(document.querySelector('[data-edit-shared="Log in"]')).not.toBeNull())
    fireEvent.change(await screen.findByLabelText('Files to attach', { selector: 'input' }), { target: { files: [new File(['x'], 'cards.csv')] } })
    expect(screen.getByRole('button', { name: /^create/i })).toBeDisabled()
    await screen.findByRole('button', { name: 'cards.csv' })
    press(/^create/i)
    await waitFor(() => expect(createCase).toHaveBeenCalledTimes(1))
    expect(createCase.mock.calls[0][0]).toMatchObject({
      project_id: 'project-1', title: 'Pay by phone', steps: from(LONGER_STEPS, LOGIN_ID, 3), file_ids: ['file-2'],
    })
    expect(toast.error).not.toHaveBeenCalled()
  })

  it.each([
    ['a new one', async () => press(/new test case/i), () => press('Import')],
    [
      'an open one', async () => { fireEvent.click(screen.getByText('Pay by card')); fireEvent.click(await screen.findByRole('button', { name: 'Edit' })) },
      () => fireEvent.click(document.querySelector('[data-case-row="c-1"]') as HTMLElement),
    ],
  ])('%s: a file dropped on it is an edit, which leaving the form asks about', async (_which, open, leave) => {
    show('/test-management?tab=cases')
    await screen.findByText('Pay by card')
    await open()
    await screen.findByRole('button', { name: 'Attach files' })
    fireEvent.drop(document.querySelector('[data-case-files-field]') as HTMLElement, { dataTransfer: { types: ['Files'], files: [new File(['x'], 'more.csv')] } })
    await screen.findByRole('button', { name: 'more.csv' })
    expect(screen.queryByText(/^Discard your changes/)).toBeNull()
    leave()
    expect(await screen.findByText(/^Discard your changes/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'more.csv' })).toBeInTheDocument()
  })

  it.each([
    ['test_case_shared_steps', 1, 0], ['test_case_files', 0, 1],
  ])('with only %s on offers only that', async (flag, sharedSteps, files) => {
    flags.on = new Set([flag])
    show('/test-management?tab=cases')
    fireEvent.click(await screen.findByRole('button', { name: /new test case/i }))
    await waitFor(() => expect([
      screen.queryAllByRole('combobox', { name: 'Add shared steps' }).length, screen.queryAllByRole('button', { name: 'Attach files' }).length,
    ]).toEqual([sharedSteps, files]))
  })

  it('of a project that has neither on offers neither, and asks for nothing', async () => {
    flags.on.clear()
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <MemoryRouter initialEntries={['/test-management']}><TestCasesTab followAiTask={vi.fn()} projectId="project-1" lifecycleV2 /></MemoryRouter>
      </SWRConfig>,
    )
    fireEvent.click(await screen.findByText('Pay by card'))
    press('Edit')
    expect(await screen.findByRole('button', { name: 'Add step' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Add shared steps' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Attach files' })).toBeNull()
    for (const asked of Object.values(http)) expect(asked).not.toHaveBeenCalled()
  })
})
