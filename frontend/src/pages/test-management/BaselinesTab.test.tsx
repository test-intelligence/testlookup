/**
 * TM-3 V3: the Baselines section. When it asks the server nothing, what the
 * form counts, sends and shows when it is refused, who is offered a change,
 * and the warning when the stored rows no longer match their digest.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { FIELD_LIST, NO_FIELD_LIST } from '@/test/caseFieldFixtures'
import { FOLDERS, NO_FOLDERS_LIST, PAYMENTS } from '@/test/folderFixtures'
import type { TestBaseline, TestBaselineDetail } from '@/types/test-management'

const flag = vi.fn<() => boolean | undefined>()
const role = { engineer: true, lead: true }
let foldersOn = false
let fieldsOn = false
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureFlagStatus: () => flag(), useFeatureEnabled: (key: string) => (key === 'test_case_folders' ? foldersOn : fieldsOn) }))
const folders = vi.hoisted(() => ({ data: undefined as unknown }))
vi.mock('@/hooks/useTestCaseFolders', () => ({ useTestCaseFolders: (_project: string, enabled: boolean) => ({ data: enabled ? folders.data : undefined }) }))
const fields = vi.hoisted(() => ({ data: undefined as unknown }))
vi.mock('@/hooks/useTestCaseFields', () => ({ useTestCaseFields: (_project: string, enabled: boolean) => ({ data: enabled ? fields.data : undefined }) }))
vi.mock('@/hooks/useProjectPeople', () => ({ useProjectPeople: () => [] }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ hasRole: () => role.engineer, isQaLead: role.lead }),
}))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [{ id: 'rel-1', name: '2.4 GA' }] } }) }))
vi.mock('@/hooks/useTestLibrary', () => ({ useLibraryHealth: () => ({ data: { suite_names: ['Checkout', 'Accounts'] } }) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({
  testManagementService: {
    listBaselines: vi.fn(), previewBaseline: vi.fn(), createBaseline: vi.fn(), getBaseline: vi.fn(),
    listBaselineItems: vi.fn(), compareBaselines: vi.fn(), deleteBaseline: vi.fn(), listPlans: vi.fn(),
    exportBaselineUrl: () => '/x',
  },
}))
vi.mock('@/hooks/useTestManagement', async (original) => ({
  ...(await original<typeof import('@/hooks/useTestManagement')>()),
  useTestPlans: () => ({ data: { items: [{ id: 'pl-1', name: 'Release regression' }] } }),
}))

import { testManagementService } from '@/services/testManagementService'
import BaselinesTab from './BaselinesTab'
import { BASELINES_EMPTY_TITLE, BASELINES_NEED_PROJECT, BASELINES_OFF_TITLE, DIGEST_CHANGED, SOURCE_DIGEST_LABEL, NOTHING_TO_FREEZE } from './baselinesModel'

const [B0, B1, B2] = [0, 1, 2].map((n) => `9f000000-0000-4000-8000-00000000000${n}`)
const service = vi.mocked(testManagementService)
const baseline = (over: Partial<TestBaseline> = {}): TestBaseline => ({
  id: B1, project_id: 'pr-1', name: 'Release 2.4', source_kind: 'filter', source_label: 'Status: approved', item_count: 2,
  content_digest: 'ab'.repeat(32), created_at: '2026-12-01T10:00:00Z', created_by_name: 'Tess Tester', ...over,
})
const detail = (over: Partial<TestBaselineDetail> = {}): TestBaselineDetail => ({
  ...baseline(), states: { unchanged: 2, changed: 0, retired: 0, missing: 0 }, digest_matches: true, ...over,
})
const page = <T,>(items: T[]) => ({ items, total: items.length, page: 1, size: 20, pages: 1 })
const refusal = (status: number, text: string) => Object.assign(new Error('x'), { isAxiosError: true, response: { status, data: { detail: text } } })

function show(projectId: string | null = 'pr-1', path = '/test-management?tab=baselines') {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[path]}><BaselinesTab projectId={projectId} /></MemoryRouter>
    </SWRConfig>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  flag.mockReturnValue(true)
  Object.assign(role, { engineer: true, lead: true })
  service.listBaselines.mockResolvedValue(page([baseline()]))
  service.previewBaseline.mockResolvedValue({ count: 2, by_status: { approved: 2 }, source_label: '' })
  service.getBaseline.mockResolvedValue(detail())
  service.listBaselineItems.mockResolvedValue(page([]))
})

describe('BaselinesTab', () => {
  it('asks for a project, and says when baselines are off, without a request', () => {
    const { unmount } = show(null)
    expect(screen.getByText(BASELINES_NEED_PROJECT)).toBeInTheDocument()
    unmount()
    flag.mockReturnValue(false)
    show()
    expect(screen.getByText(BASELINES_OFF_TITLE)).toBeInTheDocument()
    expect(service.listBaselines).not.toHaveBeenCalled()
  })

  it('does not say "off" while the answer is not known yet', () => {
    flag.mockReturnValue(undefined)
    show()
    expect(screen.queryByText(BASELINES_OFF_TITLE)).toBeNull()
    expect(service.listBaselines).not.toHaveBeenCalled()
  })

  it('offers the first baseline to those who may make one', async () => {
    service.listBaselines.mockResolvedValue(page([]))
    const { unmount } = show()
    expect(await screen.findByText(BASELINES_EMPTY_TITLE)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New baseline' })).toBeInTheDocument()
    unmount()
    role.engineer = false
    show()
    expect(await screen.findByText(BASELINES_EMPTY_TITLE)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New baseline' })).toBeNull()
  })

  it('offers Compare only when there are two', async () => {
    const { unmount } = show()
    await screen.findByText('Release 2.4')
    expect(screen.queryByRole('button', { name: 'Compare' })).toBeNull()
    unmount()
    service.listBaselines.mockResolvedValue(page([baseline(), baseline({ id: B0, name: 'Release 2.3' })]))
    show()
    expect(await screen.findByRole('button', { name: 'Compare' })).toBeInTheDocument()
  })
})

describe('the form', () => {
  beforeEach(() => { foldersOn = false; fieldsOn = false })
  async function openForm() {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'New baseline' }))
  }
  const create = () => screen.getByRole('button', { name: 'Create baseline' })

  it('freezes one suite for a release, and opens what it made', async () => {
    service.createBaseline.mockResolvedValue(detail({ id: B2, name: 'GA' }))
    await openForm()
    fireEvent.change(screen.getByLabelText('Name *'), { target: { value: ' GA ' } })
    fireEvent.change(screen.getByLabelText('Release (optional)'), { target: { value: 'rel-1' } })
    fireEvent.change(screen.getByLabelText('What to freeze'), { target: { value: 'suite' } })
    expect(screen.getByRole('status')).toHaveTextContent('Choose the suite')
    expect(create()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Suite'), { target: { value: 'Checkout' } })
    await screen.findByText('2 test cases will be frozen: 2 approved.')
    fireEvent.click(create())
    await waitFor(() => expect(service.createBaseline).toHaveBeenCalledTimes(1))
    expect(service.createBaseline).toHaveBeenCalledWith({
      project_id: 'pr-1', name: 'GA', description: undefined, release_id: 'rel-1', supersedes_id: undefined,
      source: { kind: 'suite', suite_name: 'Checkout', status: ['approved', 'active'] },
    })
    await waitFor(() => expect(service.getBaseline).toHaveBeenCalledWith(B2))
  })

  it('shows no filter for a plan, and asks for the plan alone', async () => {
    await openForm()
    fireEvent.change(screen.getByLabelText('What to freeze'), { target: { value: 'plan' } })
    expect(screen.queryByLabelText('Automation')).toBeNull()
    fireEvent.change(screen.getByLabelText('Test plan'), { target: { value: 'pl-1' } })
    await waitFor(() => expect(service.previewBaseline).toHaveBeenLastCalledWith('pr-1', { kind: 'plan', plan_id: 'pl-1' }))
  })

  it('freezes one folder, with or without its subfolders, when the project has some', async () => {
    await openForm()
    const kinds = () => within(screen.getByLabelText('What to freeze')).getAllByRole('option').map((option) => option.textContent)
    expect(kinds(), 'the flag is off').toEqual(['Test cases by filter', 'One suite', 'A test plan'])
    cleanup()
    foldersOn = true
    folders.data = NO_FOLDERS_LIST
    await openForm()
    expect(kinds(), 'no folder to choose').toEqual(['Test cases by filter', 'One suite', 'A test plan'])
    cleanup()
    folders.data = FOLDERS
    await openForm()
    expect(kinds()).toEqual(['Test cases by filter', 'One suite', 'One folder', 'A test plan'])
    fireEvent.change(screen.getByLabelText('What to freeze'), { target: { value: 'folder' } })
    expect(screen.getByRole('status')).toHaveTextContent('Choose the folder to see how many test cases will be frozen.')
    fireEvent.change(screen.getByLabelText('Folder'), { target: { value: PAYMENTS } })
    const asked = { kind: 'folder', folder: PAYMENTS, status: ['approved', 'active'] }
    await waitFor(() => expect(service.previewBaseline).toHaveBeenLastCalledWith('pr-1', { ...asked, subfolders: true }))
    fireEvent.click(screen.getByLabelText('Include subfolders'))
    await waitFor(() => expect(service.previewBaseline).toHaveBeenLastCalledWith('pr-1', { ...asked, subfolders: false }))
  })

  it("freezes the cases the project's own fields select, when it has some", async () => {
    fields.data = FIELD_LIST
    await openForm()
    expect(screen.queryByLabelText('Field'), 'the flag is off').toBeNull()
    cleanup()
    fieldsOn = true
    fields.data = NO_FIELD_LIST
    await openForm()
    expect(screen.queryByLabelText('Field'), 'no field in use').toBeNull()
    cleanup()
    fields.data = FIELD_LIST
    await openForm()
    fireEvent.change(screen.getByLabelText('Field'), { target: { value: 'browser' } })
    fireEvent.change(screen.getByLabelText('Browser is'), { target: { value: 'Chrome' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }))
    const asked = { kind: 'filter', status: ['approved', 'active'] }
    await waitFor(() => expect(service.previewBaseline).toHaveBeenLastCalledWith('pr-1', { ...asked, custom_field: ['browser:Chrome'] }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Browser: Chrome' }))
    await waitFor(() => expect(service.previewBaseline).toHaveBeenLastCalledWith('pr-1', asked))
  })

  it('cannot freeze nothing', async () => {
    service.previewBaseline.mockResolvedValue({ count: 0, by_status: {}, source_label: '' })
    await openForm()
    fireEvent.change(screen.getByLabelText('Name *'), { target: { value: 'GA' } })
    expect(await screen.findByText(NOTHING_TO_FREEZE)).toBeInTheDocument()
    expect(create()).toBeDisabled()
  })

  it('keeps what was typed when the server refuses, and says why', async () => {
    service.createBaseline.mockRejectedValue(refusal(409, 'This project already has a baseline named "GA".'))
    await openForm()
    fireEvent.change(screen.getByLabelText('Name *'), { target: { value: 'GA' } })
    await screen.findByText(/will be frozen/)
    fireEvent.click(create())
    expect(await screen.findByRole('alert')).toHaveTextContent('This project already has a baseline named "GA".')
    expect(screen.getByLabelText('Name *')).toHaveValue('GA')
    expect(create()).toBeEnabled()
  })
})

describe('one baseline', () => {
  const OPEN = `/test-management?tab=baselines&baseline=${B1}`

  it('warns when the stored rows no longer match the digest', async () => {
    const { unmount } = show('pr-1', OPEN)
    await screen.findByRole('heading', { name: 'Release 2.4' })
    expect(screen.queryByText(DIGEST_CHANGED)).toBeNull()
    unmount()
    service.getBaseline.mockResolvedValue(detail({ digest_matches: false }))
    show('pr-1', OPEN)
    expect(await screen.findByText(DIGEST_CHANGED)).toBeInTheDocument()
  })

  it('shows the digest of the source project only on a baseline that was imported', async () => {
    const { unmount } = show('pr-1', OPEN)
    await screen.findByRole('heading', { name: 'Release 2.4' })
    expect(screen.queryByText(SOURCE_DIGEST_LABEL)).toBeNull()
    unmount()
    service.getBaseline.mockResolvedValue(detail({ source_content_digest: 'cd'.repeat(32) }))
    show('pr-1', OPEN)
    const label = await screen.findByText(SOURCE_DIGEST_LABEL)
    const value = label.parentElement?.querySelector('[data-baseline-source-digest]')
    expect(value).toHaveTextContent(`${'cd'.repeat(8)}…`)
    expect(value).toHaveAttribute('title', 'cd'.repeat(32))
    expect(document.querySelector('[data-baseline-digest]')).toHaveTextContent(`${'ab'.repeat(8)}…`)
    expect(screen.queryByText(DIGEST_CHANGED)).toBeNull()
  })

  it('Delete is for a QA lead; a refusal keeps the reason', async () => {
    role.lead = false
    const { unmount } = show('pr-1', OPEN)
    await screen.findByRole('button', { name: 'Replace' })
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
    unmount()
    role.lead = true
    service.deleteBaseline.mockRejectedValue(refusal(403, 'Not allowed here'))
    show('pr-1', OPEN)
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    const box = screen.getByRole('textbox', { name: /Delete Release 2.4/ })
    fireEvent.change(box, { target: { value: 'Wrong plan' } })
    fireEvent.click(screen.getByRole('button', { name: 'Delete baseline' }))
    await waitFor(() => expect(service.deleteBaseline).toHaveBeenCalledWith(B1, 'Wrong plan'))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(box).toHaveValue('Wrong plan')
  })

  it('a version whose text was never saved says so and offers no difference', async () => {
    service.listBaselineItems.mockResolvedValue(page([{
      test_case_id: 'c-1', case_version: 1, case_title: 'Old case', state: 'changed' as const, current_version: 2, recorded: false,
    }]))
    show('pr-1', OPEN)
    const row = (await screen.findByText('Old case')).closest('tr') as HTMLElement
    expect(within(row).getByText('v1 (no text)')).toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Show changes' })).toBeNull()
  })
})
