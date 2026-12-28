/** TM-6 L1 — the folder column: choosing, changing and dropping on a folder. */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { refreshTestCaseFolders } from '@/hooks/useTestCaseFolders'
import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import { FOLDERS, NO_FOLDERS_LIST, PAYMENTS, REFUNDS, SHOP, SIGN_IN, folder } from '@/test/folderFixtures'
import FolderTree, { type FolderTreeProps } from './FolderTree'

vi.mock('@/services/testCaseFoldersService', () => ({
  testCaseFoldersService: { create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}))
vi.mock('@/hooks/useTestCaseFolders', () => ({ refreshTestCaseFolders: vi.fn(async () => []) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))

const service = vi.mocked(testCaseFoldersService)
const refusal = (detail: string) => ({ response: { status: 409, data: { detail } } })

function props(over: Partial<FolderTreeProps> = {}): FolderTreeProps {
  return {
    projectId: 'project-1', data: FOLDERS, failed: false, onRetry: vi.fn(), selected: null, subfolders: true, onSelect: vi.fn(),
    canWrite: true, canReorganise: true, drag: null, onDrag: vi.fn(), onDropCases: vi.fn(), onSetUp: vi.fn(), onCasesMoved: vi.fn(), ...over,
  }
}
function show(over: Partial<FolderTreeProps> = {}) {
  const given = props(over)
  const view = render(<FolderTree {...given} />)
  return { given, rerender: (next: Partial<FolderTreeProps>) => view.rerender(<FolderTree {...given} {...next} />) }
}
const row = (key: string) => document.querySelector(`[data-folder-row="${key}"]`) as HTMLElement
const rows = () => [...document.querySelectorAll('[data-folder-row]')].map((el) => el.textContent)
const button = (name: string) => screen.getByRole('button', { name })
const transfer = () => ({ dataTransfer: { effectAllowed: '', dropEffect: '', setData: vi.fn() } })

beforeEach(() => vi.clearAllMocks())

describe('the tree', () => {
  it('lists the folders with what choosing each one lists; opening one shows what is in it', () => {
    show()
    expect(rows()).toEqual(['All test cases', 'Shop6', 'Sign in4', 'No folder5'])
    fireEvent.click(button('Open Shop'))
    expect(rows()).toEqual(['All test cases', 'Shop6', 'Payments4', 'Sign in4', 'No folder5'])
    fireEvent.click(button('Close Shop'))
    expect(rows()).toHaveLength(4)
  })

  it('choosing a row filters the list by it', () => {
    const { given } = show()
    fireEvent.click(row('Shop'))
    fireEvent.click(row('none'))
    fireEvent.click(row('all'))
    expect(vi.mocked(given.onSelect).mock.calls).toEqual([[SHOP, true], ['none', true], [null, true]])
  })

  it('opens the way to the chosen folder, and only then: closing it by hand holds when the counts are read again', () => {
    const { rerender } = show({ selected: REFUNDS })
    expect(row('Shop/Payments/Refunds')).toHaveAttribute('aria-current', 'true')
    fireEvent.click(button('Close Shop'))
    rerender({ selected: REFUNDS, data: { ...FOLDERS, items: FOLDERS.items.map((one) => ({ ...one, cases: one.cases + 1 })) } })
    expect(row('Shop/Payments')).toBeNull()
    rerender({ selected: PAYMENTS })
    expect(row('Shop/Payments')).toHaveAttribute('aria-current', 'true')
  })

  it('"Include subfolders" is offered for a folder that has some, and its count follows', () => {
    const { given, rerender } = show({ selected: SHOP })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include subfolders' }))
    expect(given.onSelect).toHaveBeenCalledWith(SHOP, false)
    rerender({ selected: SHOP, subfolders: false })
    expect(row('Shop')).toHaveTextContent('Shop2')
    rerender({ selected: SIGN_IN })
    expect(screen.queryByRole('checkbox')).toBeNull()
  })

  it('says when it could not be read, with a retry', () => {
    const { given } = show({ data: undefined, failed: true })
    expect(screen.getByRole('alert')).toHaveTextContent('The folders could not be loaded.')
    fireEvent.click(button('Retry'))
    expect(given.onRetry).toHaveBeenCalled()
  })
})

describe('changing folders', () => {
  it('adds a folder in the chosen one and chooses it', async () => {
    service.create.mockResolvedValue(folder('new', 'Shop/Gift cards', SHOP, 0))
    const { given } = show({ selected: SHOP })
    fireEvent.click(button('New folder in Shop'))
    const input = screen.getByLabelText('New folder in Shop', { selector: 'input' })
    fireEvent.change(input, { target: { value: '  Gift cards ' } })
    fireEvent.click(button('Add'))
    await waitFor(() => expect(given.onSelect).toHaveBeenCalledWith('new', true))
    expect(service.create).toHaveBeenCalledWith('project-1', 'Gift cards', SHOP)
    expect(refreshTestCaseFolders).toHaveBeenCalled()
    expect(document.querySelector('[data-folder-form]')).toBeNull()
  })

  it('adds one at the top while none is chosen; a name with a slash is not sent', () => {
    show({ selected: 'none' })
    fireEvent.click(button('New folder'))
    fireEvent.change(screen.getByLabelText('New folder', { selector: 'input' }), { target: { value: 'a/b' } })
    fireEvent.click(button('Add'))
    expect(screen.getByRole('alert')).toHaveTextContent("A folder's name cannot hold a slash (/).")
    expect(service.create).not.toHaveBeenCalled()
  })

  it("keeps the form open with the server's sentence when a name is refused", async () => {
    service.update.mockRejectedValue(refusal('There is already a folder Shop / Refunds.'))
    show({ selected: PAYMENTS })
    fireEvent.click(button('Rename Payments'))
    const input = screen.getByLabelText('New name for Payments')
    expect(input).toHaveValue('Payments')
    fireEvent.change(input, { target: { value: 'Refunds' } })
    fireEvent.click(button('Rename'))
    expect(await screen.findByRole('alert')).toHaveTextContent('There is already a folder Shop / Refunds.')
    expect(service.update).toHaveBeenCalledWith(PAYMENTS, { name: 'Refunds' })
    expect(screen.getByLabelText('New name for Payments')).toHaveValue('Refunds')
  })

  it('moves a folder: only where it can go, the top included', async () => {
    service.update.mockResolvedValue(folder(PAYMENTS, 'Payments', null, 3, 1))
    show({ selected: PAYMENTS })
    fireEvent.click(button('Move Payments'))
    const select = screen.getByLabelText('Move Payments to')
    expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual(['Choose a folder', 'Top level', 'Sign in'])
    expect(button('Move')).toBeDisabled()
    fireEvent.change(select, { target: { value: 'none' } })
    fireEvent.click(button('Move'))
    await waitFor(() => expect(service.update).toHaveBeenCalledWith(PAYMENTS, { parent_id: null }))
  })

  it('deletes a folder after saying what happens, then shows the one above', async () => {
    service.remove.mockResolvedValue({ deleted: 2, cases_moved: 4, moved_to: 'Shop' })
    const { given } = show({ selected: PAYMENTS })
    fireEvent.click(button('Delete Payments'))
    expect(document.querySelector('[data-folder-form]')).toHaveTextContent(
      'Delete Payments? The folder in it is deleted too. Its 4 test cases move to Shop.',
    )
    expect(service.remove).not.toHaveBeenCalled()
    fireEvent.click(button('Delete'))
    await waitFor(() => expect(given.onSelect).toHaveBeenCalledWith(SHOP, true))
    expect(service.remove).toHaveBeenCalledWith(PAYMENTS)
    expect(given.onCasesMoved).toHaveBeenCalledTimes(1)
  })

  it('offers each role what it can do', () => {
    const { rerender } = show({ selected: SHOP, canReorganise: false })
    expect(button('Rename Shop')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete Shop' })).toBeNull()
    rerender({ selected: SHOP, canWrite: false, canReorganise: false })
    for (const name of ['Rename Shop', 'Move Shop', 'New folder in Shop']) expect(screen.queryByRole('button', { name })).toBeNull()
    expect(row('Shop')).toHaveAttribute('draggable', 'false')
  })

  it('the sixth level takes no folder', () => {
    const deep = folder('deep', 'a/b/c/d/e/f', null, 0)
    show({ data: { ...FOLDERS, items: [deep] }, selected: 'deep' })
    expect(button('Folders go at most 6 levels deep')).toBeDisabled()
  })
})

describe('no folders yet, and the first ones', () => {
  it('offers to create them from the suites to a QA engineer', () => {
    const { given, rerender } = show({ data: NO_FOLDERS_LIST })
    expect(rows()).toEqual(['All test cases'])
    expect(document.querySelector('[data-folders-empty]')).toHaveTextContent('No folders yet.')
    fireEvent.click(button('Create from suites'))
    expect(given.onSetUp).toHaveBeenCalled()
    rerender({ data: NO_FOLDERS_LIST, canReorganise: false })
    expect(screen.queryByRole('button', { name: 'Create from suites' })).toBeNull()
  })

  it('and again over the test cases that are in no folder', () => {
    const { rerender } = show({ selected: 'none' })
    expect(button('Create from suites')).toBeInTheDocument()
    rerender({ selected: SHOP })
    expect(screen.queryByRole('button', { name: 'Create from suites' })).toBeNull()
    rerender({ selected: 'none', data: { ...FOLDERS, without_folder: 0 } })
    expect(screen.queryByRole('button', { name: 'Create from suites' })).toBeNull()
  })
})

describe('dropping', () => {
  it('test cases go to a folder or to none, never to "All test cases"', () => {
    const { given } = show({ drag: { kind: 'cases', count: 2 } })
    fireEvent.drop(row('Sign in'), transfer())
    fireEvent.drop(row('none'), transfer())
    fireEvent.drop(row('all'), transfer())
    expect(vi.mocked(given.onDropCases).mock.calls).toEqual([[FOLDERS.items[3]], [null]])
    // A row the browser may drop on is one whose dragover was taken.
    expect(fireEvent.dragOver(row('Sign in'), transfer())).toBe(false)
    expect(fireEvent.dragOver(row('all'), transfer())).toBe(true)
  })

  it('a folder goes into another or to the top, never below itself', async () => {
    service.update.mockResolvedValue(FOLDERS.items[1])
    const { given, rerender } = show({ selected: REFUNDS })
    fireEvent.dragStart(row('Shop/Payments'), transfer())
    expect(given.onDrag).toHaveBeenCalledWith({ kind: 'folder', id: PAYMENTS })
    rerender({ selected: REFUNDS, drag: { kind: 'folder', id: PAYMENTS } })
    expect(fireEvent.dragOver(row('Shop/Payments/Refunds'), transfer())).toBe(true)
    fireEvent.drop(row('Shop/Payments/Refunds'), transfer())
    fireEvent.drop(row('none'), transfer())
    expect(service.update).not.toHaveBeenCalled()
    fireEvent.drop(row('Sign in'), transfer())
    await waitFor(() => expect(service.update).toHaveBeenCalledWith(PAYMENTS, { parent_id: SIGN_IN }))
    await waitFor(() => expect(refreshTestCaseFolders).toHaveBeenCalledTimes(1))
    fireEvent.drop(row('all'), transfer())
    await waitFor(() => expect(service.update).toHaveBeenLastCalledWith(PAYMENTS, { parent_id: null }))
  })

  it('says why a dropped folder did not move', async () => {
    service.update.mockRejectedValue(refusal('There is already a folder Payments.'))
    show({ selected: PAYMENTS, drag: { kind: 'folder', id: PAYMENTS } })
    fireEvent.drop(row('all'), transfer())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('There is already a folder Payments.'))
  })

  it('a closed folder held over opens after a moment, and stays closed when the pointer goes on', () => {
    vi.useFakeTimers()
    try {
      show({ drag: { kind: 'cases', count: 1 } })
      fireEvent.dragEnter(row('Shop'), transfer())
      expect(row('Shop').className).toContain('ring-1')
      fireEvent.dragLeave(row('Shop'), transfer())
      act(() => vi.advanceTimersByTime(1000))
      expect(row('Shop/Payments')).toBeNull()
      fireEvent.dragEnter(row('Shop'), transfer())
      act(() => vi.advanceTimersByTime(700))
      expect(row('Shop/Payments')).not.toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})
