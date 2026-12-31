/**
 * PolicyEditorPage: the list after a write and after a failed read, over the
 * real `usePolicies`, and the simulator's answer (`PolicyEditorPage.test.tsx`
 * covers the order of the list, the questions and the refused simulation).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  deactivatePolicy, DEFAULT_THRESHOLDS, getPolicy, listPolicies, type PolicySummary, simulatePolicy, type SimulateResponse,
} from '@/services/policyService'
import { useAuthStore } from '@/store/authStore'
import PolicyEditorPage from './PolicyEditorPage'
import { expectNoStoredValues } from '@/test/storedValues'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/components/runs/RunPicker', () => ({
  default: ({ label, value, onChange }: { label: string; value: string; onChange: (id: string) => void }) => (
    <input aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} />
  ),
}))
vi.mock('@/services/policyService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/policyService')>()),
  deactivatePolicy: vi.fn(), getPolicy: vi.fn(), listPolicies: vi.fn(), simulatePolicy: vi.fn(),
}))

const policy = (id: string, over: Partial<PolicySummary>) => ({
  id, project_id: null, version: 1, name: id, description: null, is_active: false, is_draft: false, created_at: '2026-10-01T09:00:00Z', ...over,
}) as PolicySummary
const LIVE = policy('live', { name: 'Live gate', is_active: true, version: 4 })

function Where() { return <output data-testid="where">{useLocation().pathname}</output> }
function open(path = '/policies') {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <MemoryRouter initialEntries={[path]}>
        <Where />
        <Routes>
          <Route path="policies" element={<PolicyEditorPage />} />
          <Route path="policies/:policyId" element={<PolicyEditorPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const refused = (detail?: unknown) => Object.assign(new Error('Request failed with status code 409'), { response: { status: 409, data: { detail } } })

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
})
afterEach(() => { useAuthStore.setState({ user: null }) })

describe('PolicyEditorPage: the list', () => {
  /** Answers the Deactivate question of the one active policy. */
  async function deactivate() {
    await screen.findByText('Live gate')
    press('Deactivate')
    const question = screen.getByText('Deactivate this policy?').closest('[data-inline-confirm]') as HTMLElement
    fireEvent.click(within(question).getByRole('button', { name: 'Deactivate' }))
  }

  it('a deactivated policy moves to the past versions, and the page says no policy is active', async () => {
    vi.mocked(listPolicies).mockResolvedValueOnce([LIVE]).mockResolvedValue([{ ...LIVE, is_active: false }])
    vi.mocked(deactivatePolicy).mockResolvedValue(LIVE)
    open()
    expect(screen.getByText('Loading…')).toBeInTheDocument()
    await deactivate()
    expect(await screen.findByText('No active policy: the built-in rule applies.')).toBeInTheDocument()
    expect(vi.mocked(deactivatePolicy).mock.calls).toEqual([['live']])
    expect(toast.success).toHaveBeenCalledWith('Policy deactivated')
    expect(screen.queryByText('Live gate')).toBeNull()
    press(/^Past versions/)
    expect(screen.getByText('Live gate')).toBeInTheDocument()
    press('View')
    expect(screen.getByTestId('where')).toHaveTextContent('/policies/live')
  })

  it.each([
    { detail: 'This policy is not active', says: 'This policy is not active' },
    { detail: undefined, says: 'Could not deactivate the policy' },
  ])('a refused deactivation says "$says" and the policy stays active', async ({ detail, says }) => {
    vi.mocked(listPolicies).mockResolvedValue([LIVE])
    vi.mocked(deactivatePolicy).mockRejectedValue(refused(detail))
    open()
    await deactivate()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    expect(toast.success).not.toHaveBeenCalled()
    expect(screen.getByText('Active')).toBeInTheDocument()
  })

  it('a list that could not be read says so', async () => {
    vi.mocked(listPolicies).mockRejectedValue(new Error('503'))
    open()
    expect(await screen.findByText('Could not load policies')).toBeInTheDocument()
    expect(screen.queryByText(/No active policy/)).toBeNull()
  })

  it('a list that could not be read is not called empty', async () => {
    vi.mocked(listPolicies).mockRejectedValue(new Error('503'))
    open()
    await screen.findByText('Could not load policies')
    expect(screen.queryByText(/No policies configured/)).toBeNull()
    vi.mocked(listPolicies).mockResolvedValue([])
    press('Retry')
    expect(await screen.findByText(/No policies configured/)).toBeInTheDocument()
    expect(screen.queryByText('Could not load policies')).toBeNull()
  })
})

describe('PolicyEditorPage: the simulator', () => {
  const ANSWER: SimulateResponse = {
    original_recommendation: 'GO', simulated_recommendation: 'NO_GO', original_composite: 18.25, simulated_composite: 61,
    diff_summary: 'The defect rule now blocks', rule_evaluations: [
      { rule_id: 'r1', rule_name: 'No open defects', rule_type: 'open_defect_limit', passed: false, action: 'BLOCK', message: 'Open defect count 3 exceeds limit of 0', actual_value: 3, threshold_value: 0 },
      { rule_id: 'r2', rule_name: 'Few flaky tests', rule_type: 'flaky_recurrence', passed: true, action: 'BLOCK', message: 'Flaky tests: 1 (limit: 10)', actual_value: 1, threshold_value: 10 },
    ],
  }
  const simulator = () => document.querySelector('[data-policy-simulator]') as HTMLElement
  const result = () => document.querySelector('[data-policy-simulation]') as HTMLElement

  it('asks for a run first, then shows both verdicts and every rule\'s answer', async () => {
    let answer: () => void = () => undefined
    vi.mocked(simulatePolicy).mockReturnValueOnce(new Promise((resolve) => { answer = () => resolve(ANSWER) }))
    open('/policies/new')
    fireEvent.change(screen.getByLabelText('Past run'), { target: { value: '   ' } })
    press('Simulate')
    expect(toast.error).toHaveBeenCalledWith('Choose a run to simulate')
    expect(simulatePolicy).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('Go below risk score'), { target: { value: '10' } })
    fireEvent.change(screen.getByLabelText('Past run'), { target: { value: ' run-7 ' } })
    press('Simulate')
    expect(within(simulator()).getByRole('button', { name: 'Simulating...' })).toBeDisabled()
    expect(result()).toBeNull()
    await act(async () => answer())

    // The document on the screen, saved or not.
    expect(vi.mocked(simulatePolicy).mock.calls).toEqual([['run-7', expect.objectContaining({ thresholds: { ...DEFAULT_THRESHOLDS, go_threshold: 10 } })]])
    const [before, after] = [within(result()).getByText('Original').parentElement, within(result()).getByText('Simulated').parentElement]
    expect(before).toHaveTextContent('OriginalGoRisk score 18.3 (lower is better)')
    expect(after).toHaveTextContent('SimulatedNo-GoRisk score 61.0 (lower is better)')
    // Issue 998: the simulation prints no stored verdict or action.
    expectNoStoredValues(result(), { minText: 20 })
    expect(result()).toHaveTextContent('The defect rule now blocks')
    // Issue 986: each rule's answer is a word beside a SOLID dot; the dot was the chip tint (about 1.2:1) and the only sign.
    expect(result()).toHaveTextContent('FailedNo open defectsOpen defect count 3 exceeds limit of 0')
    const word = (rule: string) => within(result()).getByText(rule).previousElementSibling
    const dot = (rule: string) => word(rule)?.previousElementSibling?.className
    expect(word('No open defects')).toHaveTextContent('Failed')
    expect(word('Few flaky tests')).toHaveTextContent('Passed')
    expect(dot('No open defects')).toContain('bg-[var(--ui-danger)]')
    expect(dot('Few flaky tests')).toContain('bg-[var(--ui-success)]')
    expect(within(simulator()).getByRole('button', { name: 'Simulate' })).toBeEnabled()
    // Reads nothing and saves nothing.
    expect(getPolicy).not.toHaveBeenCalled()
  })

  it('a failure with no sentence from the server still says it failed, and can be tried again', async () => {
    vi.mocked(simulatePolicy).mockRejectedValueOnce(new Error('Network Error'))
    open('/policies/new')
    fireEvent.change(screen.getByLabelText('Past run'), { target: { value: 'run-7' } })
    press('Simulate')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Simulation failed'))
    expect(result()).toBeNull()
    expect(within(simulator()).getByRole('button', { name: 'Simulate' })).toBeEnabled()
  })
})
