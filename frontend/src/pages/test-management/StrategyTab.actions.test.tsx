/** The Strategy tab's actions (generate, sign off, export) and the strategy's own sections. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import type { TestStrategy } from '@/types/test-management'
import { useAiTasks } from './aiTasks'
import StrategyTab from './StrategyTab'

/** The tab as its page draws it: the page follows the generations. */
const Tab = () => <StrategyTab projectId="project-1" followAiTask={useAiTasks('project-1')} />

const hook = vi.hoisted(() => ({ data: [] as unknown[] | undefined, error: undefined as unknown, mutate: vi.fn() }))
vi.mock('@/hooks/useTestManagement', () => ({
  useStrategies: () => ({ data: hook.data, error: hook.error, isLoading: false, mutate: hook.mutate }),
  useStrategyHistory: () => ({ data: [], error: undefined, isLoading: false, mutate: vi.fn() }),
}))
vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: {
    updateStrategy: vi.fn(), aiGenerateStrategyAsync: vi.fn(), aiTaskStatus: vi.fn(),
    downloadStrategyWord: vi.fn(), downloadStrategyPdf: vi.fn(),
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
  hook.error = undefined
  useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
})
afterEach(() => useAuthStore.setState({ user: null }))

describe('StrategyTab: generating', () => {
  const openForm = () => {
    render(<Tab />)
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

describe('StrategyTab: a generation is followed until it has ended', () => {
  const NO_ANSWER = 'The model did not answer, so no strategy was written. Check Admin → AI → AI configuration and try again.'
  const task = (status: string, error?: string | null) => ({ task_id: 't-1', status, error }) as never
  const generate = async () => {
    fireEvent.click(screen.getAllByRole('button', { name: /Generate Strategy/ })[0])
    fireEvent.change(screen.getByRole('textbox', { name: /Project Context/ }), { target: { value: 'Payments team' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Generate & Save/ })) })
    hook.mutate.mockClear()
  }
  /** Lets the next status read run (one every 3 s). */
  const nextRead = () => act(async () => { await vi.advanceTimersByTimeAsync(3000) })
  const errors = () => vi.mocked(toast.error).mock.calls.map(([text]) => text)

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    service.aiGenerateStrategyAsync.mockResolvedValue({ task_id: 't-1', status: 'queued' })
  })
  afterEach(() => { vi.useRealTimers() })

  it.each([
    ['the reason of the server', NO_ANSWER, NO_ANSWER],
    ['its own words when the server gives no reason', null, 'Strategy generation failed'],
  ])('a generation that failed is said, with %s', async (_what, reason, words) => {
    service.aiTaskStatus.mockResolvedValueOnce(task('pending')).mockResolvedValue(task('failure', reason))
    render(<Tab />)
    await generate()
    await nextRead()
    expect(errors()).toEqual([])
    await nextRead()
    expect(errors()).toEqual([words])
    await nextRead()
    expect(service.aiTaskStatus.mock.calls).toEqual([['t-1'], ['t-1']])
    expect(hook.mutate).not.toHaveBeenCalled()
  })

  it('a finished one reads the list again', async () => {
    service.aiTaskStatus.mockResolvedValue(task('success'))
    render(<Tab />)
    await generate()
    expect(hook.mutate).not.toHaveBeenCalled()
    await nextRead()
    await nextRead()
    expect(hook.mutate).toHaveBeenCalledTimes(1)
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(1)
    expect(errors()).toEqual([])
  })

  it('a second generation does not hide that the first one failed', async () => {
    service.aiTaskStatus.mockImplementation(async (id) => (id === 't-1' ? task('failure', NO_ANSWER) : task('pending')))
    render(<Tab />)
    await generate()
    service.aiGenerateStrategyAsync.mockResolvedValue({ task_id: 't-2', status: 'queued' })
    await generate()
    await nextRead()
    expect(errors()).toEqual([NO_ANSWER])
  })

  it('ends with the tab: no reads and no messages for a page that is gone', async () => {
    service.aiTaskStatus.mockResolvedValue(task('pending'))
    const view = render(<Tab />)
    await generate()
    await nextRead()
    view.unmount()
    service.aiTaskStatus.mockResolvedValue(task('failure', NO_ANSWER))
    await nextRead()
    await nextRead()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(1)
    expect(errors()).toEqual([])
  })

  it('one status read that fails does not end it; three in a row do, and the page says that it does not know', async () => {
    service.aiTaskStatus
      .mockRejectedValueOnce(new Error('502')).mockRejectedValueOnce(new Error('502'))
      .mockResolvedValueOnce(task('pending'))
      .mockRejectedValue(new Error('502'))
    render(<Tab />)
    await generate()
    for (let i = 0; i < 5; i += 1) await nextRead()
    expect(errors()).toEqual([])
    await nextRead()
    expect(errors()).toEqual(['No answer about the new strategy yet. Check this tab again later.'])
    await nextRead()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(6)
  })

  it('stops after a quarter of an hour without an end, and says so', async () => {
    service.aiTaskStatus.mockResolvedValue(task('pending'))
    render(<Tab />)
    await generate()
    await act(async () => { await vi.advanceTimersByTimeAsync(14 * 60 * 1000) })
    expect(errors()).toEqual([])
    await act(async () => { await vi.advanceTimersByTimeAsync(2 * 60 * 1000) })
    expect(errors()).toEqual(['No answer about the new strategy yet. Check this tab again later.'])
    const reads = service.aiTaskStatus.mock.calls.length
    await nextRead()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(reads)
  })
})

describe('StrategyTab: a list that could not be read', () => {
  it('is not called empty, and Retry reads it again', () => {
    hook.data = undefined
    hook.error = { response: { status: 503, data: { detail: 'The database is starting.' } } }
    render(<Tab />)
    expect(screen.getByText('The database is starting.')).toBeInTheDocument()
    expect(screen.queryByText('No test strategy')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(hook.mutate).toHaveBeenCalledTimes(1)
  })

  it('a refresh that fails keeps the strategy on the page', () => {
    hook.data = [strategy()]
    hook.error = { response: { status: 503, data: { detail: 'The database is starting.' } } }
    render(<Tab />)
    expect(screen.getByText('Checkout strategy')).toBeInTheDocument()
    expect(screen.queryByText('The database is starting.')).toBeNull()
  })
})

describe('StrategyTab: status and exports', () => {
  it('a status change is saved and the strategy re-read', async () => {
    hook.data = [strategy()]
    service.updateStrategy.mockResolvedValue({} as never)
    render(<Tab />)
    const select = screen.getByRole('combobox', { name: 'Strategy status' })
    fireEvent.change(select, { target: { value: 'approved' } })
    expect(select).toBeDisabled()
    await waitFor(() => expect(select).toBeEnabled())
    expect(service.updateStrategy).toHaveBeenCalledWith('strategy-1', { status: 'approved' })
    expect(hook.mutate).toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('Strategy status updated')
  })

  it('sends the version on the page; when the strategy has moved on, says so and reads it again', async () => {
    hook.data = [strategy({ version: 4 })]
    service.updateStrategy.mockRejectedValue({ response: { status: 409, data: { detail: { current_version: 5 } } } })
    render(<Tab />)
    fireEvent.change(screen.getByRole('combobox', { name: 'Strategy status' }), { target: { value: 'approved' } })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      'This strategy changed since you opened it. It has been reloaded: check it, then set the status again.', { duration: 7000 },
    ))
    expect(service.updateStrategy).toHaveBeenCalledWith('strategy-1', { status: 'approved', expected_version: 4 })
    expect(hook.mutate).toHaveBeenCalledTimes(1)
  })

  it('the header names the version, its label and who approved which version', () => {
    hook.data = [strategy({
      version: 4, status: 'approved', approved_version: 3, approved_by_name: 'Lena Lead', approved_at: '2026-12-20T10:00:00Z',
      changed_since_approval: true,
    })]
    render(<Tab />)
    expect(screen.getByTestId('strategy-version')).toHaveTextContent('Version 4')
    expect(screen.getByTestId('strategy-label')).toHaveTextContent('Label 1.0')
    expect(screen.getByTestId('strategy-approval')).toHaveTextContent(/^Version 3 approved by Lena Lead on .*2026 · The text has changed since$/)
  })

  it('a strategy nobody approved has no approval line', () => {
    hook.data = [strategy({ version: 1 })]
    render(<Tab />)
    expect(screen.queryByTestId('strategy-approval')).toBeNull()
  })

  it('History takes the place of the text, and Back to strategy brings it back', async () => {
    hook.data = [strategy({ version: 1, objective: 'Ship checkout safely' })]
    render(<Tab />)
    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    expect(await screen.findByText('No history yet')).toBeInTheDocument()
    expect(screen.queryByText('Ship checkout safely')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Back to strategy' }))
    expect(screen.getByText('Ship checkout safely')).toBeInTheDocument()
  })

  it('a refused status change says so, and the select still shows the stored status', async () => {
    hook.data = [strategy()]
    service.updateStrategy.mockRejectedValue(new Error('403'))
    render(<Tab />)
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
    render(<Tab />)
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
    render(<Tab />)
    expect(screen.getByText('Ship checkout safely')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: title }))
    for (const text of texts) expect(screen.getByText(text)).toBeInTheDocument()
    expect(screen.queryByText('Ship checkout safely')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: title }))
    expect(screen.queryByText(texts[0])).toBeNull()
  })

  it('empty criteria lists print no stray "0"', () => {
    hook.data = [strategy({ entry_criteria: [], exit_criteria: [] })]
    render(<Tab />)
    expect(screen.queryByText('0')).toBeNull()
  })
})
