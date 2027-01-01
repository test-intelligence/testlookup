import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TriageEvidencePanel from './TriageEvidencePanel'
import type { TriageEvidence } from '@/types/ai'
import { expectNoStoredValues } from '@/test/storedValues'

const { fetchEvidence } = vi.hoisted(() => ({ fetchEvidence: vi.fn() }))
vi.mock('@/services/aiService', () => ({ aiService: { getTriageEvidence: fetchEvidence } }))

const current: TriageEvidence = {
  run_id: 'run-1',
  test_case_id: 'test-1',
  build_number: '101',
  status: 'FAILED',
  current_category: 'PRODUCT_BUG',
  classification_source: null,
  history_status: 'insufficient',
  sources: [],
}

describe('TriageEvidencePanel', () => {
  beforeEach(() => {
    fetchEvidence.mockReset()
  })

  it('reads evidence only on request and preserves unknown classification provenance', async () => {
    fetchEvidence.mockResolvedValue(current)
    render(<TriageEvidencePanel testCaseId={current.test_case_id} />, { wrapper: MemoryRouter })

    expect(fetchEvidence).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Review evidence' }))

    expect(await screen.findByText('Recorded classification: Product bug (source unknown)')).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('No retained classification history')
    expect(fetchEvidence).toHaveBeenCalledTimes(1)
  })

  it('keeps the evidence already loaded when a refresh fails for an outage', async () => {
    fetchEvidence.mockResolvedValueOnce(current)
    render(<TriageEvidencePanel testCaseId={current.test_case_id} />, { wrapper: MemoryRouter })
    fireEvent.click(screen.getByRole('button', { name: 'Review evidence' }))
    expect(await screen.findByText('Recorded classification: Product bug (source unknown)')).toBeVisible()

    fetchEvidence.mockRejectedValueOnce({ response: { status: 503 } })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to refresh triage evidence. Showing the evidence loaded at')
    expect(screen.getByText('Recorded classification: Product bug (source unknown)')).toBeVisible()
    expect(screen.getByText('Build 101 · Failed')).toBeVisible()

    // The next successful read replaces it and clears the notice.
    fetchEvidence.mockResolvedValueOnce({ ...current, build_number: '102' })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))
    expect(await screen.findByText('Build 102 · Failed')).toBeVisible()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it.each([401, 403, 404])('removes loaded evidence when a refresh is refused with %i', async (status) => {
    fetchEvidence.mockResolvedValueOnce(current)
    render(<TriageEvidencePanel testCaseId={current.test_case_id} />, { wrapper: MemoryRouter })
    fireEvent.click(screen.getByRole('button', { name: 'Review evidence' }))
    expect(await screen.findByText('Build 101 · Failed')).toBeVisible()

    fetchEvidence.mockRejectedValueOnce({ response: { status } })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh evidence' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load triage evidence. Review the current test result or try again.')
    expect(screen.queryByText('Build 101 · Failed')).toBeNull()
    expect(screen.queryByText('Recorded classification: Product bug (source unknown)')).toBeNull()
  })

  it('cancels the pending evidence read when leaving the test', async () => {
    fetchEvidence.mockImplementation((_testCaseId: string, signal: AbortSignal) => new Promise((_, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true })
    }))
    const { unmount } = render(<TriageEvidencePanel testCaseId={current.test_case_id} />, { wrapper: MemoryRouter })
    fireEvent.click(screen.getByRole('button', { name: 'Review evidence' }))

    await waitFor(() => expect(fetchEvidence).toHaveBeenCalledTimes(1))
    const signal = fetchEvidence.mock.calls[0][1] as AbortSignal
    expect(screen.getByRole('button', { name: 'Loading evidence…' })).toBeDisabled()
    expect(signal.aborted).toBe(false)
    unmount()
    expect(signal.aborted).toBe(true)
  })
})

// Issue 1075: the panel printed the result, the category and who set it as the API stores them
// ("Build 101 · failed" from `FAILED`, "product bug (human)", "Prior analysis · automation defect").
describe('TriageEvidencePanel: labels in place of stored values (issue 1075)', () => {
  beforeEach(() => {
    fetchEvidence.mockReset()
  })

  it('the result, the category and who set it read in words, with the stored values in the titles', async () => {
    fetchEvidence.mockResolvedValue({
      ...current, status: 'BROKEN', current_category: 'AUTOMATION_DEFECT', classification_source: 'human', history_status: 'conflicting',
      sources: [
        { kind: 'human_correction', source_id: 's-1', run_id: 'run-0', test_case_id: 'test-0', build_number: '99', category: 'TEST_DATA', recorded_at: '2026-12-01T10:00:00Z' },
        { kind: 'prior_analysis', source_id: 's-2', run_id: 'run-9', test_case_id: 'test-9', build_number: '98', category: 'INFRASTRUCTURE', recorded_at: '2026-11-30T10:00:00Z' },
      ],
    } satisfies TriageEvidence)
    render(<TriageEvidencePanel testCaseId={current.test_case_id} />, { wrapper: MemoryRouter })
    fireEvent.click(screen.getByRole('button', { name: 'Review evidence' }))

    const result = await screen.findByText('Build 101 · Broken')
    expect(result).toHaveAttribute('title', 'BROKEN')
    const recorded = screen.getByText('Recorded classification: Automation defect (set by a person)')
    expect(recorded).toHaveAttribute('title', 'AUTOMATION_DEFECT · human')
    const panel = screen.getByRole('region', { name: 'Triage evidence' })
    expect(panel).toHaveTextContent('Human correction · Test data · ')
    expect(panel).toHaveTextContent('Prior analysis · Infrastructure · ')
    // Nothing the API stores is printed: no status, category, source or kind as stored.
    expectNoStoredValues(panel, { also: ['BROKEN', 'human', 'analysis', 'human_correction', 'prior_analysis', 'automation defect', 'test data'] })
    expect(panel.textContent).not.toMatch(/\b(broken|failed|human|infrastructure)\b/)
  })

  it('a classification set by analysis says so', async () => {
    fetchEvidence.mockResolvedValue({ ...current, classification_source: 'analysis' } satisfies TriageEvidence)
    render(<TriageEvidencePanel testCaseId={current.test_case_id} />, { wrapper: MemoryRouter })
    fireEvent.click(screen.getByRole('button', { name: 'Review evidence' }))
    expect(await screen.findByText('Recorded classification: Product bug (set by analysis)')).toBeVisible()
  })
})
