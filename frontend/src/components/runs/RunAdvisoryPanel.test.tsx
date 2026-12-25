/**
 * The advisory evidence panel: load, review one signal, copy its brief. The
 * promise under test is the copy: it re-reads the evidence and copies only what
 * the reviewer saw.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getRunAdvisory, type AdvisorySignal, type RunAdvisoryResponse } from '@/services/runAdvisoryService'
import { copyTextToClipboard } from '@/utils/clipboard'
import RunAdvisoryPanel from './RunAdvisoryPanel'

vi.mock('@/services/runAdvisoryService', () => ({ getRunAdvisory: vi.fn() }))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
const read = vi.mocked(getRunAdvisory)
const copy = vi.mocked(copyTextToClipboard)

const signal = (over: Partial<AdvisorySignal> = {}): AdvisorySignal => ({
  kind: 'new_skip', suite_name: 'Login', baseline_test_id: 'base-test-1', target_test_id: 'target-test-1',
  baseline_status: 'PASSED', target_status: 'SKIPPED', source_id: 'src-1', observed_at: null, affected_tests: 1,
  retry_count: null, ...over,
})
const evidence = (over: Partial<RunAdvisoryResponse> = {}): RunAdvisoryResponse => ({
  state: 'ready', reason: null, total_signals: 4, signals: [signal()],
  scope: { baseline_run_id: 'run-a', target_run_id: 'run-b', project_id: 'p1', suite_name: null, branch: 'main', environment: 'qa' },
  denominators: { baseline_tests: 20, target_tests: 19, matched_tests: 18 }, ...over,
})

const show = () => render(
  <MemoryRouter><RunAdvisoryPanel leftId="run-a" rightId="run-b" suiteName="Login" /></MemoryRouter>,
)
const load = () => fireEvent.click(screen.getByRole('button', { name: 'Load advisory evidence' }))
const copyButton = () => screen.getByRole('button', { name: 'Copy evidence brief' })

async function review() {
  show()
  load()
  fireEvent.click(await screen.findByRole('button', { name: /New skip · Login · target-t/ }))
  fireEvent.change(screen.getByRole('combobox', { name: /Reviewer disposition/ }), { target: { value: 'expected' } })
}

beforeEach(() => {
  vi.resetAllMocks()
  read.mockResolvedValue(evidence())
  copy.mockResolvedValue(true)
})

describe('RunAdvisoryPanel loading', () => {
  it('asks nothing until the reader does, then lists the signals and the counts', async () => {
    show()
    expect(read).not.toHaveBeenCalled()
    load()
    expect(screen.getByRole('status')).toHaveTextContent('Checking advisory evidence.')
    expect(await screen.findByText('Showing 1 of 4 recorded signals.')).toBeInTheDocument()
    expect(screen.getByText(/20 baseline tests, 19 target tests, 18 matched\./)).toBeInTheDocument()
    expect(read.mock.calls[0].slice(0, 3)).toEqual(['run-a', 'run-b', 'Login'])
  })

  it('insufficient evidence says what to change', async () => {
    read.mockResolvedValue(evidence({ state: 'insufficient', reason: 'branch_mismatch', signals: [], denominators: null }))
    show()
    load()
    expect(await screen.findByText(/Insufficient evidence\. Choose two runs from the same branch\./)).toBeInTheDocument()
  })

  it('no signals is said, not left blank', async () => {
    read.mockResolvedValue(evidence({ state: 'no_signals', signals: [], total_signals: 0 }))
    show()
    load()
    expect(await screen.findByText('No advisory signals were observed in this scope.')).toBeInTheDocument()
  })

  it('a failed refresh drops the old evidence and says so', async () => {
    show()
    load()
    await screen.findByText(/recorded signals/)
    read.mockRejectedValue(new Error('403'))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh advisory evidence' }))
    expect(await screen.findByText(/Advisory evidence is unavailable/)).toBeInTheDocument()
    expect(screen.queryByText(/recorded signals/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Load advisory evidence' })).toBeEnabled()
  })

  it('leaving the page cancels the read', () => {
    read.mockReturnValue(new Promise(() => {}))
    const { unmount } = show()
    load()
    const abort = read.mock.calls[0][3]
    expect(abort.aborted).toBe(false)
    unmount()
    expect(abort.aborted).toBe(true)
  })
})

describe('RunAdvisoryPanel review and copy', () => {
  it('links each side to its own run, and needs a disposition before copying', async () => {
    show()
    load()
    fireEvent.click(await screen.findByRole('button', { name: /New skip/ }))
    expect(screen.getByRole('link', { name: 'Open baseline result' })).toHaveAttribute('href', '/runs/run-a/tests/base-test-1')
    expect(screen.getByRole('link', { name: 'Open target result' })).toHaveAttribute('href', '/runs/run-b/tests/target-test-1')
    expect(copyButton()).toBeDisabled()
  })

  it('copies exactly the previewed brief when the evidence is unchanged', async () => {
    await review()
    const preview = screen.getByLabelText('Evidence brief preview').textContent
    expect(preview).toContain('Reviewer disposition - Expected change')
    fireEvent.click(copyButton())
    expect(await screen.findByText('Evidence brief copied.')).toBeInTheDocument()
    expect(copy).toHaveBeenCalledWith(preview)
    expect(read).toHaveBeenCalledTimes(2)
  })

  it('a blocked clipboard is not reported as copied', async () => {
    copy.mockResolvedValue(false)
    await review()
    fireEvent.click(copyButton())
    expect(await screen.findByText('Clipboard unavailable. Try copying again.')).toBeInTheDocument()
  })

  it.each([
    ['the counts moved', evidence({ denominators: { baseline_tests: 21, target_tests: 19, matched_tests: 18 } })],
    ['the signal is gone', evidence({ signals: [signal({ source_id: 'src-2' })] })],
    // The branch and the suite name are kept out of the brief, so only the scope checks can see these two.
    ['the branch changed', evidence({ scope: { ...evidence().scope, branch: 'release' } })],
    ['the suite was renamed', evidence({ signals: [signal({ suite_name: 'Sign in' })] })],
  ])('%s: copies nothing and asks for a new review', async (_why, fresh) => {
    await review()
    read.mockResolvedValue(fresh)
    fireEvent.click(copyButton())
    expect(await screen.findByText('Evidence changed. Review it again before copying.')).toBeInTheDocument()
    expect(copy).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Copy evidence brief' })).toBeNull())
  })
})
