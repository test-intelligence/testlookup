/** TM-3 V2: a strategy's History: who changed what, the text of a version, and Restore asked in the card. */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { TestStrategy, TestStrategyVersion } from '@/types/test-management'

const hook = vi.hoisted(() => ({ data: undefined as unknown, error: undefined as unknown, isLoading: false, mutate: vi.fn() }))
const toastSuccess = vi.hoisted(() => vi.fn())
vi.mock('@/hooks/useTestManagement', () => ({ useStrategyHistory: () => hook }))
vi.mock('@/services/testManagementService', () => ({ testManagementService: { restoreStrategy: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: toastSuccess, error: vi.fn() } }))

import { testManagementService } from '@/services/testManagementService'
import StrategyHistoryPanel, { STRATEGY_HISTORY_EMPTY_TEXT, STRATEGY_HISTORY_FAILED } from './StrategyHistoryPanel'

const restoreStrategy = vi.mocked(testManagementService.restoreStrategy)

const STRATEGY: TestStrategy = {
  id: 's-1', project_id: 'p-1', name: 'Checkout strategy', version_label: '1.0', status: 'approved', ai_generated: true,
  created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-03T10:00:00Z', version: 3, approved_version: 2,
}
const version = (n: number, over: Partial<TestStrategyVersion> = {}): TestStrategyVersion => ({
  id: `sv-${n}`, strategy_id: 's-1', version: n, name: 'Checkout strategy', version_label: '1.0', status: 'approved',
  objective: 'Ship checkout safely', exit_criteria: ['No open critical defect'], change_type: 'updated', changed_fields: [],
  changed_by_name: 'Lena Lead', source: 'person', created_at: `2026-12-0${n}T10:00:00Z`, ...over,
})
const VERSIONS = [
  version(1, { status: 'draft', change_type: 'created', source: 'ai', changed_by_name: null }),
  version(3, { exit_criteria: ['All smoke tests pass'], change_summary: 'After the audit' }),
  version(2, { change_type: 'approved' }),
]

function renderPanel(over: Partial<React.ComponentProps<typeof StrategyHistoryPanel>> = {}) {
  const props = { strategy: STRATEGY, canRestore: true, onChanged: vi.fn(), ...over }
  render(<StrategyHistoryPanel {...props} />)
  return props
}
const card = (n: number) => document.querySelector(`[data-strategy-history-version="${n}"]`) as HTMLElement
const lines = (el: Element | null) => Array.from(el?.querySelectorAll('li') ?? []).map((li) => li.textContent)
const askRestore = (n: number) => fireEvent.click(within(card(n)).getByRole('button', { name: 'Restore this version' }))
const confirm = () => fireEvent.click(screen.getByRole('button', { name: 'Restore' }))

beforeEach(() => {
  hook.data = VERSIONS
  hook.error = undefined
  hook.isLoading = false
  hook.mutate.mockReset().mockResolvedValue(undefined)
  restoreStrategy.mockReset()
  toastSuccess.mockReset()
})

describe('StrategyHistoryPanel', () => {
  it('newest first, with who, what and which version is approved', () => {
    renderPanel()
    expect(Array.from(document.querySelectorAll('[data-strategy-history-version]')).map((el) => el.getAttribute('data-strategy-history-version')))
      .toEqual(['3', '2', '1'])
    expect(within(card(3)).getByText('by Lena Lead')).toBeInTheDocument()
    expect(within(card(3)).getByText('After the audit')).toBeInTheDocument()
    expect(within(card(3)).getByText('current')).toBeInTheDocument()
    expect(lines(card(3))).toEqual(['Exit criteria, removed: No open critical defect', 'Exit criteria, added: All smoke tests pass'])
    expect(lines(card(2))).toEqual(['Status: Draft → Approved'])
    expect(within(card(2)).getByText('Approved version')).toBeInTheDocument()
    expect(screen.getAllByText('Approved version')).toHaveLength(1)
    expect(within(card(1)).getByText('AI')).toBeInTheDocument()
  })

  it('a strategy approved twice marks the version of the last approval only', () => {
    hook.data = [version(3, { change_type: 'approved' }), version(2, { change_type: 'approved' }), version(1)]
    renderPanel({ strategy: { ...STRATEGY, approved_version: 3 } })
    expect(within(card(3)).getByText('Approved version')).toBeInTheDocument()
    expect(within(card(2)).queryByText('Approved version')).toBeNull()
  })

  it('shows the whole text of one version on request', () => {
    renderPanel()
    fireEvent.click(within(card(1)).getByRole('button', { name: 'Show the text' }))
    const text = card(1).querySelector('[data-strategy-version-document]') as HTMLElement
    expect(text).toHaveTextContent('Ship checkout safely')
    expect(text).toHaveTextContent('No open critical defect')
    fireEvent.click(within(card(1)).getByRole('button', { name: 'Hide the text' }))
    expect(card(1).querySelector('[data-strategy-version-document]')).toBeNull()
  })

  it('no history yet, a list that could not be read, and a cut list each say so', () => {
    hook.data = []
    const { unmount } = render(<StrategyHistoryPanel strategy={STRATEGY} canRestore onChanged={vi.fn()} />)
    expect(screen.getByText(STRATEGY_HISTORY_EMPTY_TEXT)).toBeInTheDocument()
    unmount()
    hook.data = undefined
    hook.error = new Error('503')
    const second = render(<StrategyHistoryPanel strategy={STRATEGY} canRestore onChanged={vi.fn()} />)
    expect(screen.getByRole('alert')).toHaveTextContent(STRATEGY_HISTORY_FAILED)
    second.unmount()
    hook.error = undefined
    hook.data = [version(3), version(2)]
    renderPanel()
    expect(screen.getByText('The newest 2 versions are listed. v1 is not.')).toBeInTheDocument()
  })

  it('Restore is offered on older versions only, and to nobody below the floor', () => {
    renderPanel()
    expect(within(card(3)).queryByRole('button', { name: 'Restore this version' })).toBeNull()
    expect(screen.getAllByRole('button', { name: 'Restore this version' })).toHaveLength(2)
  })

  it('a reader gets the history without Restore', () => {
    renderPanel({ canRestore: false })
    expect(screen.queryByRole('button', { name: 'Restore this version' })).toBeNull()
  })

  it('asks first, says what stays, then restores onto the version on the page and reads both again', async () => {
    restoreStrategy.mockResolvedValue({ strategy: { ...STRATEGY, version: 4 }, from_version: 1, restored: true })
    const { onChanged } = renderPanel()
    askRestore(1)
    expect(screen.getByTestId('strategy-restore-confirm')).toHaveTextContent(
      'Restore the text of v1 as a new version? The status stays Approved and the label stays 1.0.',
    )
    expect(restoreStrategy).not.toHaveBeenCalled()
    confirm()
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    expect(restoreStrategy.mock.calls).toEqual([['s-1', { version: 1, expected_version: 3 }]])
    expect(hook.mutate).toHaveBeenCalledTimes(1)
    expect(toastSuccess).toHaveBeenCalledWith('Restored v1 as v4')
  })

  it('a history newer than the strategy on the page is the version it restores onto', async () => {
    restoreStrategy.mockResolvedValue({ strategy: { ...STRATEGY, version: 4 }, from_version: 1, restored: true })
    renderPanel({ strategy: { ...STRATEGY, version: 2 } })
    askRestore(1)
    confirm()
    await waitFor(() => expect(restoreStrategy).toHaveBeenCalledWith('s-1', { version: 1, expected_version: 3 }))
  })

  it('nothing to restore, a stale page and a refusal are said in the card', async () => {
    const { onChanged } = renderPanel()
    restoreStrategy.mockResolvedValueOnce({ strategy: STRATEGY, from_version: 2, restored: false })
    askRestore(2)
    confirm()
    expect(await within(card(2)).findByRole('status')).toHaveTextContent('The text of v2 is the current text: nothing to restore.')
    expect(onChanged).not.toHaveBeenCalled()

    restoreStrategy.mockRejectedValueOnce({ response: { status: 403, data: { detail: 'You cannot change this project.' } } })
    askRestore(1)
    confirm()
    expect(await within(card(1)).findByRole('status')).toHaveTextContent('You cannot change this project.')

    restoreStrategy.mockRejectedValueOnce({ response: { status: 409, data: { detail: { current_version: 4 } } } })
    askRestore(1)
    confirm()
    expect(await within(card(1)).findByRole('alert')).toHaveTextContent('This strategy changed since you opened it.')
    expect(onChanged).not.toHaveBeenCalled()
    fireEvent.click(within(card(1)).getByRole('button', { name: 'Reload' }))
    expect(onChanged).toHaveBeenCalledTimes(1)
    expect(hook.mutate).toHaveBeenCalledTimes(1)
  })
})
