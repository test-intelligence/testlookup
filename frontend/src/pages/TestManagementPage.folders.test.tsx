/**
 * TM-6 on /test-management: folders beside the case list, and cloning.
 *
 *  - without the `test_case_folders` flag, and in All Projects, nothing of it
 *    is read, shown or sent;
 *  - the folder filter rides the URL; the list waits for the folder tree to
 *    know the id, and an id the project does not have is dropped;
 *  - dragging rows onto a folder sends ONE bulk move with the versions seen;
 *  - the column folds away (remembered) and beside an open case; a chip then
 *    says the filter;
 *  - Clone opens the new draft.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useEffect } from 'react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { refreshTestCaseFolders, useTestCaseFolders } from '@/hooks/useTestCaseFolders'
import { useAuditLog, useTestCase, useTestCases } from '@/hooks/useTestManagement'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore, type User } from '@/store/authStore'
import { FOLDERS, NO_FOLDERS_LIST, PAYMENTS, SHOP, SIGN_IN } from '@/test/folderFixtures'
import type { ManagedTestCase } from '@/types/test-management'
import { TestCasesTab } from './TestManagementPage'

vi.mock('@/hooks/useTestManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useTestManagement')>(),
  useAuditLog: vi.fn(),
  useTestCases: vi.fn(),
  useTestCase: vi.fn(() => ({ data: undefined })),
}))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useTestCaseFolders', () => ({ useTestCaseFolders: vi.fn(), refreshTestCaseFolders: vi.fn(async () => []) }))
vi.mock('@/hooks/useMyPermissions', () => ({ useMyPermissions: () => ({ can: () => true }) }))
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [], isLoading: false }) }))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testCaseEditingService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testCaseEditingService')>(),
  testCaseEditingService: { bulkUpdate: vi.fn(), getCaseFresh: vi.fn() },
}))
vi.mock('@/services/testCaseFoldersService', () => ({ testCaseFoldersService: { cloneCase: vi.fn(), setUp: vi.fn() } }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return { ...real, testManagementService: { ...real.testManagementService, createCase: vi.fn(), getCase: vi.fn() } }
})

const bulkUpdate = vi.mocked(testCaseEditingService.bulkUpdate)
const readFolders = vi.mocked(useTestCaseFolders)

function signIn(role: string) {
  const user: User = {
    id: 'u-1', email: 'qa@example.test', username: 'qa', full_name: 'QA', role,
    is_active: true, must_change_password: false, avatar_color: null,
  }
  act(() => useAuthStore.setState({ user }))
}

function testCase(overrides: Partial<ManagedTestCase>): ManagedTestCase {
  return {
    id: 'case-x', project_id: 'project-1', title: 'x', test_type: 'functional', priority: 'medium',
    severity: 'major', test_suite_id: null, status: 'draft', version: 1, is_automated: false,
    automation_status: 'not_automated', ai_generated: false, source: 'managed', allowed_actions: ['activate'],
    created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-09T00:00:00Z', ...overrides,
  }
}
const A = testCase({ id: 'c-1', title: 'Pay by card', version: 2, folder_id: PAYMENTS, folder_path: 'Shop/Payments' })
const B = testCase({ id: 'c-2', title: 'Pay by invoice', version: 4 })
const AUTOMATION = testCase({ id: 'auto-1', title: 'checkout_spec › pays', source: 'automation' })

let address = ''
/** The address the page shows, written once it is on screen (a URL write is a transition). */
function Address() {
  const { search } = useLocation()
  useEffect(() => { address = search }, [search])
  return null
}
function renderTab(search = '', { projectId = 'project-1' as string | null, folders = true } = {}) {
  return render(
    <MemoryRouter initialEntries={[`/test-management${search}`]}>
      <Address />
      <Routes>
        <Route
          path="/test-management"
          element={<TestCasesTab followAiTask={vi.fn()} projectId={projectId} lifecycleV2 foldersEnabled={folders} />}
        />
      </Routes>
    </MemoryRouter>,
  )
}
function answerFolders(over: Partial<ReturnType<typeof useTestCaseFolders>>) {
  readFolders.mockReturnValue(
    { data: undefined, error: undefined, isLoading: false, isValidating: false, mutate: vi.fn(), ...over } as ReturnType<typeof useTestCaseFolders>,
  )
}
const sent = () => vi.mocked(useTestCases).mock.calls.slice(-1)[0] as [Record<string, unknown>, boolean]
const row = (id: string) => document.querySelector(`tr[data-case-row="${id}"]`) as HTMLElement
const folderRow = (path: string) => document.querySelector(`[data-folder-row="${path}"]`) as HTMLElement
const column = () => document.querySelector('[data-folder-tree]')
const transfer = () => ({ dataTransfer: { effectAllowed: '', dropEffect: '', setData: vi.fn(), setDragImage: vi.fn() } })
const treeShown = () => waitFor(() => expect(folderRow('all')).not.toBeNull())
const bulkAnswer = (changed: string[], skipped: string[] = []) => ({
  action: 'move_to_folder', requested: changed.length + skipped.length, changed: changed.length, unchanged: 0, skipped: skipped.length, not_found: 0,
  results: [
    ...changed.map((id) => ({ id, outcome: 'changed' as const })),
    ...skipped.map((id) => ({ id, outcome: 'skipped' as const, reason: 'It changed since you read it.' })),
  ],
})

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  signIn('QA_ENGINEER')
  vi.mocked(useAuditLog).mockReturnValue({ data: undefined } as ReturnType<typeof useAuditLog>)
  vi.mocked(useTestCases).mockReturnValue({
    data: { items: [A, B, AUTOMATION], total: 3, page: 1, size: 25, pages: 1 }, error: undefined, isLoading: false, mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTestCases>)
  answerFolders({ data: FOLDERS })
  vi.mocked(testManagementService.getCase).mockReturnValue(new Promise(() => undefined))
})
afterEach(() => act(() => useAuthStore.setState({ user: null })))

describe('where folders are', () => {
  it('nothing of it without the flag: no column, no field, and a folder in the address is not sent', () => {
    renderTab(`?folder=${SHOP}`, { folders: false })
    expect(readFolders).toHaveBeenLastCalledWith('project-1', false)
    expect(column()).toBeNull()
    expect(screen.queryByRole('button', { name: 'Folders' })).toBeNull()
    expect(sent()[0]).not.toHaveProperty('folder')
    expect(sent()[1]).toBe(true)
    expect(row('c-1')).not.toHaveAttribute('draggable')
    expect(address).toBe(`?folder=${SHOP}`)
  })

  it('nor in All Projects', () => {
    renderTab(`?folder=${SHOP}`, { projectId: null })
    expect(readFolders).toHaveBeenLastCalledWith(null, false)
    expect(column()).toBeNull()
    expect(sent()[0]).not.toHaveProperty('folder')
  })

  it('a viewer sees the folders there are, and none while there are none', async () => {
    signIn('VIEWER')
    const view = renderTab()
    await treeShown()
    expect(row('c-1')).not.toHaveAttribute('draggable')
    view.unmount()
    answerFolders({ data: NO_FOLDERS_LIST })
    renderTab()
    expect(column()).toBeNull()
    expect(screen.queryByRole('button', { name: 'Folders' })).toBeNull()
  })

  it('folds away and stays so', async () => {
    const view = renderTab()
    await treeShown()
    fireEvent.click(screen.getByRole('button', { name: 'Folders' }))
    expect(column()).toBeNull()
    view.unmount()
    renderTab()
    expect(column()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Folders' }))
    await treeShown()
  })
})

describe('the folder filter', () => {
  it('a folder chosen in the tree filters the list, and rides the address', async () => {
    renderTab('?status=draft')
    await treeShown()
    fireEvent.click(folderRow('Shop'))
    await waitFor(() => expect(sent()[0]).toMatchObject({ folder: SHOP, status: 'draft' }))
    expect(sent()[0]).not.toHaveProperty('subfolders')
    expect(address).toBe(`?status=draft&folder=${SHOP}`)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include subfolders' }))
    await waitFor(() => expect(sent()[0]).toMatchObject({ folder: SHOP, subfolders: false }))
    expect(address).toBe(`?status=draft&folder=${SHOP}&subfolders=0`)
    fireEvent.click(folderRow('none'))
    await waitFor(() => expect(sent()[0]).toMatchObject({ folder: 'none' }))
    fireEvent.click(folderRow('all'))
    await waitFor(() => expect(sent()[0]).not.toHaveProperty('folder'))
    expect(address).toBe('?status=draft')
  })

  it('a folder with nothing in it says so, and leads back to every test case', async () => {
    vi.mocked(useTestCases).mockReturnValue(
      { data: { items: [], total: 0, page: 1, size: 25, pages: 0 }, error: undefined, isLoading: false, mutate: vi.fn() } as unknown as ReturnType<typeof useTestCases>)
    renderTab(`?folder=${PAYMENTS}`)
    await treeShown()
    const block = screen.getByText('No test cases in Payments.').parentElement as HTMLElement
    expect(block).toHaveTextContent('Drag test cases onto the folder, or select them and choose Move to folder.')
    fireEvent.click(within(block).getByRole('button', { name: 'All test cases' }))
    await waitFor(() => expect(address).toBe(''))
  })

  it('the list waits until the tree knows the folder in the address', () => {
    answerFolders({ isLoading: true, isValidating: true })
    renderTab(`?folder=${SHOP}`)
    expect(sent()[1]).toBe(false)
    expect(row('c-1')).toBeNull()
  })

  it('a folder the project does not have is dropped, never sent', async () => {
    renderTab('?folder=99999999-0000-4000-8000-000000000009&priority=high')
    await waitFor(() => expect(address).toBe('?priority=high'))
    for (const [params] of vi.mocked(useTestCases).mock.calls) expect(params).not.toHaveProperty('folder')
  })

  it('beside an open case a chip says the filter and takes it away', async () => {
    renderTab(`?folder=${PAYMENTS}&subfolders=0&case=c-1`)
    expect(column()).toBeNull()
    const chip = document.querySelector('[data-folder-filter]') as HTMLElement
    expect(chip).toHaveTextContent('Folder: Shop / Payments, without subfolders')
    fireEvent.click(within(chip).getByRole('button', { name: 'Remove the folder filter' }))
    await waitFor(() => expect(address).toBe('?case=c-1'))
  })

  it('no chip while the tree shows what is chosen', async () => {
    renderTab(`?folder=${PAYMENTS}`)
    await treeShown()
    expect(document.querySelector('[data-folder-filter]')).toBeNull()
  })
})

describe('dragging test cases onto a folder', () => {
  it('moves the row that is dragged, with the version seen, and reads everything again', async () => {
    bulkUpdate.mockResolvedValue(bulkAnswer(['c-2']))
    renderTab()
    await treeShown()
    expect(row('auto-1'), 'an automation row has no place in the library').not.toHaveAttribute('draggable')
    fireEvent.dragStart(row('c-2'), transfer())
    fireEvent.drop(folderRow('Sign in'), transfer())
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('1 test case moved to Sign in'))
    expect(bulkUpdate).toHaveBeenCalledWith({
      project_id: 'project-1', case_ids: ['c-2'], expected_versions: { 'c-2': 4 }, action: 'move_to_folder', folder_id: SIGN_IN,
    })
    expect(refreshTestCaseFolders).toHaveBeenCalled()
    expect(document.querySelector('[data-bulk-bar]')).toBeNull()
  })

  it('takes every ticked row when a ticked one is dragged; what was skipped stays ticked', async () => {
    bulkUpdate.mockResolvedValue(bulkAnswer(['c-1'], ['c-2']))
    renderTab()
    await treeShown()
    const tick = (title: string) => screen.getByRole('checkbox', { name: `Select ${title}` })
    fireEvent.click(tick('Pay by card'))
    fireEvent.click(tick('Pay by invoice'))
    fireEvent.dragStart(row('c-1'), transfer())
    fireEvent.drop(folderRow('none'), transfer())
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('1 test case moved out of their folder · 1 skipped'))
    expect(bulkUpdate).toHaveBeenCalledWith(expect.objectContaining({ case_ids: ['c-1', 'c-2'], folder_id: null }))
    expect(tick('Pay by card')).not.toBeChecked()
    expect(tick('Pay by invoice')).toBeChecked()
  })

  it('says why nothing moved', async () => {
    bulkUpdate.mockRejectedValue({ response: { status: 422, data: { detail: 'That folder is gone.' } } })
    renderTab()
    await treeShown()
    fireEvent.dragStart(row('c-2'), transfer())
    fireEvent.drop(folderRow('Sign in'), transfer())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('That folder is gone.'))
  })
})

describe('a test case and its folder', () => {
  it('a new case goes to the folder the list shows, unless another is chosen', async () => {
    vi.mocked(testManagementService.createCase).mockResolvedValue(B)
    renderTab(`?folder=${SHOP}`)
    fireEvent.click(screen.getByRole('button', { name: 'New test case from catalog toolbar' }))
    const select = await screen.findByLabelText('Folder')
    expect(select).toHaveValue(SHOP)
    expect(within(select).getAllByRole('option').map((option) => option.textContent))
      .toEqual(['No folder', 'Shop', 'Shop / Payments', 'Shop / Payments / Refunds', 'Sign in'])
    fireEvent.change(select, { target: { value: SIGN_IN } })
    fireEvent.change(screen.getByLabelText('Title *'), { target: { value: 'Sign in with a passkey' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create Test Case' }))
    await waitFor(() => expect(testManagementService.createCase).toHaveBeenCalledWith(expect.objectContaining({ folder_id: SIGN_IN })))
  })

  it('the open case says its folder as it is spelled', () => {
    renderTab('?case=c-1')
    const cell = document.querySelector('[data-case-folder]') as HTMLElement
    expect(cell).toHaveTextContent('FolderShop / Payments')
    expect(cell.querySelector('.capitalize')).toBeNull()
  })

  it('Create from suites opens the report in the page', async () => {
    vi.mocked(testCaseFoldersService.setUp).mockReturnValue(new Promise(() => undefined))
    answerFolders({ data: NO_FOLDERS_LIST })
    renderTab()
    fireEvent.click(await screen.findByRole('button', { name: 'Create from suites' }))
    expect(await screen.findByRole('heading', { name: 'Create folders from what your test cases have' })).toBeInTheDocument()
    expect(testCaseFoldersService.setUp).toHaveBeenCalledWith('project-1', 'suite', true)
  })
})

describe('cloning a test case', () => {
  const COPY = testCase({ id: 'c-9', title: 'Copy of Pay by card', cloned_from_id: 'c-1', cloned_from_version: 2, cloned_from_title: 'Pay by card' })

  it('one click makes the draft and opens it, with a way back to the original', async () => {
    vi.mocked(testCaseFoldersService.cloneCase).mockResolvedValue(COPY)
    renderTab('?case=c-1', { folders: false })
    fireEvent.click(screen.getByRole('button', { name: 'Clone' }))
    expect(await screen.findByRole('heading', { name: 'Copy of Pay by card' })).toBeInTheDocument()
    expect(testCaseFoldersService.cloneCase).toHaveBeenCalledWith('c-1')
    expect(toast.success).toHaveBeenCalledWith('Copy of Pay by card created as a draft')
    await waitFor(() => expect(address).toBe('?case=c-9'))
    const from = document.querySelector('[data-cloned-from]') as HTMLElement
    expect(from).toHaveTextContent('Cloned from Pay by card, version 2')
    fireEvent.click(within(from).getByRole('button', { name: 'Pay by card' }))
    expect(await screen.findByRole('heading', { name: 'Pay by card' })).toBeInTheDocument()
  })

  it("reads the original's title for a row of the list", () => {
    vi.mocked(useTestCase).mockImplementation((id) => ({ data: id === 'c-9' ? COPY : undefined }) as ReturnType<typeof useTestCase>)
    vi.mocked(useTestCases).mockReturnValue({
      data: { items: [{ ...COPY, cloned_from_title: undefined }], total: 1, page: 1, size: 25, pages: 1 }, isLoading: false, mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTestCases>)
    renderTab('?case=c-9', { folders: false })
    expect(document.querySelector('[data-cloned-from]')).toHaveTextContent('Cloned from Pay by card, version 2')
  })

  it('is not offered to a viewer, and a refusal is said', async () => {
    vi.mocked(testCaseFoldersService.cloneCase).mockRejectedValue({ response: { status: 403, data: { detail: 'Not allowed here.' } } })
    const view = renderTab('?case=c-1')
    fireEvent.click(screen.getByRole('button', { name: 'Clone' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Not allowed here.'))
    view.unmount()
    signIn('VIEWER')
    renderTab('?case=c-1')
    expect(screen.queryByRole('button', { name: 'Clone' })).toBeNull()
  })
})
