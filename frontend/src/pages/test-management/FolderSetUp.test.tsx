/** TM-6 — the first folders: a report first, then what it said. */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { beforeEach, expect, it, vi } from 'vitest'
import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import type { FolderSetUpReport } from '@/types/test-library'
import FolderSetUp from './FolderSetUp'

vi.mock('@/services/testCaseFoldersService', () => ({ testCaseFoldersService: { setUp: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

const setUp = vi.mocked(testCaseFoldersService.setUp)
const REPORT: FolderSetUpReport = {
  project_id: 'project-1', source: 'suite', dry_run: true, folders_new: 3, cases: 7, without_value: 2,
  folders: [
    { path: 'api/payments', cases: 4, new: true },
    { path: 'Sign in', cases: 3, new: false },
  ],
  left_out: [{ value: 'a/b/c/d/e/f/g', cases: 1, reason: 'Folders go at most 6 levels deep.' }],
}
const onClose = vi.fn()
const onDone = vi.fn()
const show = () => render(
  <SWRConfig value={{ provider: () => new Map() }}>
    <FolderSetUp projectId="project-1" onClose={onClose} onDone={onDone} />
  </SWRConfig>,
)
const create = () => screen.getByRole('button', { name: 'Create folders' })

beforeEach(() => {
  vi.clearAllMocks()
  setUp.mockImplementation(async (_project, source, dryRun) => ({ ...REPORT, source, dry_run: dryRun }))
})

it('shows what would be made, writing nothing until Create folders', async () => {
  show()
  expect(create()).toBeDisabled()
  expect(await screen.findByText(/3 folders will be created and 7 test cases moved/)).toHaveTextContent('2 test cases have no suite and stay in no folder.')
  const cells = within(screen.getByRole('table')).getAllByRole('row').slice(1).map((tr) => within(tr).getAllByRole('cell').map((td) => td.textContent))
  expect(cells).toEqual([['api / payments', 'New', '4'], ['Sign in', 'Already there', '3']])
  expect(document.querySelector('[data-folder-left-out]')).toHaveTextContent('a/b/c/d/e/f/g (1): Folders go at most 6 levels deep.')
  expect(setUp.mock.calls).toEqual([['project-1', 'suite', true]])
  await waitFor(() => expect(create()).toBeEnabled())
  fireEvent.click(create())
  await waitFor(() => expect(onDone).toHaveBeenCalled())
  expect(setUp).toHaveBeenLastCalledWith('project-1', 'suite', false)
  expect(toast.success).toHaveBeenCalledWith('3 folders created, 7 test cases moved')
  expect(onClose).toHaveBeenCalled()
})

it('reads again for the feature areas', async () => {
  show()
  await screen.findByText(/3 folders will be created/)
  fireEvent.click(screen.getByRole('radio', { name: 'Feature areas' }))
  expect(await screen.findByText(/have no feature area and stay/)).toBeInTheDocument()
  expect(setUp).toHaveBeenLastCalledWith('project-1', 'feature_area', true)
})

it('has nothing to create in a library without suites', async () => {
  setUp.mockResolvedValue({ ...REPORT, folders: [], folders_new: 0, cases: 0, without_value: 8, left_out: [] })
  show()
  expect(await screen.findByText(/there is nothing to create/)).toBeInTheDocument()
  expect(screen.queryByRole('table')).toBeNull()
  expect(create()).toBeDisabled()
})

it("stays open with the server's sentence", async () => {
  setUp.mockImplementation(async (_project, source, dryRun) => {
    if (!dryRun) throw { response: { status: 422, data: { detail: 'There are 60,000 test cases without a folder.' } } }
    return { ...REPORT, source }
  })
  show()
  await waitFor(() => expect(create()).toBeEnabled())
  fireEvent.click(create())
  expect(await screen.findByRole('alert')).toHaveTextContent('There are 60,000 test cases without a folder.')
  expect(onClose).not.toHaveBeenCalled()
  expect(create()).toBeEnabled()
})
