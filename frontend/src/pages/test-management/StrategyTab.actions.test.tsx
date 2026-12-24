/** The Strategy tab's actions (generate, sign off, export) and the strategy's own sections. */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import type { TestStrategy } from '@/types/test-management'
import StrategyTab from './StrategyTab'

const hook = vi.hoisted(() => ({ data: [] as unknown[], mutate: vi.fn() }))
vi.mock('@/hooks/useTestManagement', () => ({
  useStrategies: () => ({ data: hook.data, isLoading: false, mutate: hook.mutate }),
}))
vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: {
    updateStrategy: vi.fn(), aiGenerateStrategyAsync: vi.fn(), downloadStrategyWord: vi.fn(), downloadStrategyPdf: vi.fn(),
  },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const service = vi.mocked(testManagementService)

const strategy = (over: Partial<TestStrategy> = {}): TestStrategy => ({
  id: 'strategy-1', project_id: 'project-1', name: 'Checkout strategy', version_label: '1.0', status: 'draft',
  ai_generated: true, created_at: '2026-09-01T12:00:00Z', updated_at: '2026-09-01T12:00:00Z', ...over,
})

beforeEach(() => {
  vi.resetAllMocks()
  hook.data = []
  useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
})
afterEach(() => useAuthStore.setState({ user: null }))

describe('StrategyTab: generating', () => {
  const openForm = () => {
    render(<StrategyTab projectId="project-1" />)
    fireEvent.click(screen.getAllByRole('button', { name: /Generate Strategy/ })[0])
  }
  const context = () => screen.getByRole('textbox', { name: /Project Context/ })
  const submit = () => screen.getByRole('button', { name: /Generate & Save/ })

  it('needs a context that is more than spaces', () => {
    openForm()
    expect(context()).toHaveFocus()
    expect(submit()).toBeDisabled()
    fireEvent.change(context(), { target: { value: '   ' } })
    expect(submit()).toBeDisabled()
  })

  it('sends the trimmed context, omits a blank name, then closes and re-reads the list', async () => {
    service.aiGenerateStrategyAsync.mockResolvedValue({} as never)
    openForm()
    fireEvent.change(context(), { target: { value: '  Payments team  ' } })
    fireEvent.click(submit())
    await waitFor(() => expect(screen.queryByRole('textbox', { name: /Project Context/ })).toBeNull())
    expect(service.aiGenerateStrategyAsync).toHaveBeenCalledWith({
      project_id: 'project-1', project_context: 'Payments team', strategy_name: undefined,
    })
    expect(hook.mutate).toHaveBeenCalled()
  })

  it('a refusal keeps the form and what was typed, ready to retry', async () => {
    service.aiGenerateStrategyAsync.mockRejectedValue(new Error('500'))
    openForm()
    fireEvent.change(context(), { target: { value: 'Payments team' } })
    fireEvent.click(submit())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Strategy generation failed'))
    expect(context()).toHaveValue('Payments team')
    expect(submit()).toBeEnabled()
  })
})

describe('StrategyTab: status and exports', () => {
  it('a status change is saved and the strategy re-read', async () => {
    hook.data = [strategy()]
    service.updateStrategy.mockResolvedValue({} as never)
    render(<StrategyTab projectId="project-1" />)
    const select = screen.getByRole('combobox', { name: 'Strategy status' })
    fireEvent.change(select, { target: { value: 'approved' } })
    expect(select).toBeDisabled()
    await waitFor(() => expect(select).toBeEnabled())
    expect(service.updateStrategy).toHaveBeenCalledWith('strategy-1', { status: 'approved' })
    expect(hook.mutate).toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('Strategy status updated')
  })

  it('a refused status change says so, and the select still shows the stored status', async () => {
    hook.data = [strategy()]
    service.updateStrategy.mockRejectedValue(new Error('403'))
    render(<StrategyTab projectId="project-1" />)
    const select = screen.getByRole('combobox', { name: 'Strategy status' })
    fireEvent.change(select, { target: { value: 'approved' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to update status'))
    expect(select).toHaveValue('draft')
    expect(hook.mutate).not.toHaveBeenCalled()
  })

  it.each([
    ['Word', 'downloadStrategyWord', 'Failed to export strategy as WORD'],
    ['PDF', 'downloadStrategyPdf', 'Failed to export strategy as PDF'],
  ] as const)('%s: both exports wait while one runs, and a failure is named', async (label, method, message) => {
    hook.data = [strategy()]
    let fail!: (e: Error) => void
    service[method].mockImplementation(() => new Promise((_r, reject) => { fail = reject }) as never)
    render(<StrategyTab projectId="project-1" />)
    fireEvent.click(screen.getByRole('button', { name: label }))
    expect(screen.getByRole('button', { name: 'Exporting…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: label === 'Word' ? 'PDF' : 'Word' })).toBeDisabled()
    fail(new Error('500'))
    await waitFor(() => expect(screen.getByRole('button', { name: label })).toBeEnabled())
    expect(service[method]).toHaveBeenCalledWith('strategy-1')
    expect(toast.error).toHaveBeenCalledWith(message)
  })
})

describe('StrategyTab: the strategy’s sections', () => {
  const full = strategy({
    objective: 'Ship checkout safely', scope: 'Card payments', out_of_scope: 'Refunds',
    test_types: [{ type: 'api', priority: 'high', tools: ['pytest', 'k6'], coverage_target_pct: 85 }] as never,
    risk_assessment: [{ risk: 'Gateway outage', likelihood: 'low', impact: 'high', mitigation: 'Sandbox fallback' }] as never,
    entry_criteria: ['Build is green'], exit_criteria: ['No open P0'],
    environments: [{ name: 'Staging', type: 'cloud', purpose: 'Regression' }] as never,
    automation_approach: 'Automate the happy path',
  })

  it.each([
    ['Scope', ['Card payments', 'Refunds']],
    ['Test Types', ['pytest, k6', '85%']],
    ['Risk Assessment', ['Gateway outage', 'Sandbox fallback']],
    ['Entry / Exit Criteria', ['Build is green', 'No open P0']],
    ['Test Environments', ['Staging', 'Regression']],
    ['Automation Approach', ['Automate the happy path']],
  ])('%s opens on click, closing the one that was open', (title, texts) => {
    hook.data = [full]
    render(<StrategyTab projectId="project-1" />)
    expect(screen.getByText('Ship checkout safely')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: title }))
    for (const text of texts) expect(screen.getByText(text)).toBeInTheDocument()
    expect(screen.queryByText('Ship checkout safely')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: title }))
    expect(screen.queryByText(texts[0])).toBeNull()
  })

  // BUG: `(entry?.length || exit?.length) && …` evaluates to 0, which React prints.
  it.fails('empty criteria lists print no stray "0"', () => {
    hook.data = [strategy({ entry_criteria: [], exit_criteria: [] })]
    render(<StrategyTab projectId="project-1" />)
    expect(screen.queryByText('0')).toBeNull()
  })
})
