/**
 * AI Generate › From a description runs in the background. The form closes at
 * once, so the page follows the job and says how it ended, on whichever tab
 * the reader is by then.
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { Project } from '@/types/projects'
import TestManagementPage from './TestManagementPage'

const casesMutate = vi.hoisted(() => vi.fn())
vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: () => false }))
vi.mock('@/hooks/useTestLibrary', async () => (await import('@/test/testLibraryMocks')).testLibraryHookMocks())
vi.mock('@/hooks/useTestManagement', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useTestManagement')>(),
  useTestCases: () => ({ data: { items: [], total: 0, page: 1, size: 25, pages: 0 }, isLoading: false, mutate: casesMutate }),
  useAuditLog: () => ({ data: { items: [], total: 0, page: 1, size: 5, pages: 0 } }),
}))
vi.mock('@/hooks/useSuites', () => ({ useSuites: () => ({ data: { items: [], total: 0 } }) }))
vi.mock('@/hooks/useUserManagement', () => ({ useProjectMembers: () => ({ data: [] }) }))
vi.mock('@/components/testManagement/EvidenceGapLists', () => ({ default: () => null }))
vi.mock('@/pages/test-management/ApprovalsTab', () => ({ default: () => <p>Approvals are open</p> }))
vi.mock('@/services/testManagementService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testManagementService')>()
  return { ...real, testManagementService: { ...real.testManagementService, aiRequirementsAsync: vi.fn(), aiGenerateAsync: vi.fn(), aiTaskStatus: vi.fn() } }
})
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), loading: vi.fn() }) }))

const service = vi.mocked(testManagementService)
const task = (status: string, over: object = {}) => ({ task_id: 't-1', status, ...over })
const said = () => ({ good: vi.mocked(toast.success).mock.calls.map(([text]) => text), bad: vi.mocked(toast.error).mock.calls.map(([text]) => text) })
const STARTED = 'Test cases are being generated in the background and will be saved as drafts.'

const selectProject = (id: string) => act(() => useProjectStore.getState().setActiveProject({ id, name: id } as Project))
/** Lets the next status read run (one every 3 s). */
const nextRead = () => act(async () => { await vi.advanceTimersByTimeAsync(3000) })

function open() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={['/test-management']}><TestManagementPage /></MemoryRouter>
    </SWRConfig>,
  )
}

async function generate(text = 'Guest checkout') {
  fireEvent.click(screen.getAllByRole('button', { name: 'AI Generate' })[0])
  fireEvent.change(screen.getByRole('textbox', { name: 'What to generate test cases for' }), { target: { value: text } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Generate & Save' })) })
}

beforeEach(() => {
  vi.clearAllMocks()
  service.aiTaskStatus.mockReset()
  service.aiGenerateAsync.mockReset().mockResolvedValue({ task_id: 't-1', status: 'queued' })
  useAuthStore.setState({ user: { id: 'u-qa', role: 'QA_ENGINEER' } as never })
  selectProject('project-1')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
})
afterEach(() => {
  vi.useRealTimers()
  useAuthStore.setState({ user: null })
})

describe('a generation of test cases', () => {
  it.each([
    [{ result: { saved: 3 } }, '3 generated test cases were saved as drafts.'],
    [{ result: { saved: 1 } }, '1 generated test case was saved as drafts.'],
    [{}, 'The generated test cases were saved as drafts.'],
  ])('that has ended says what it brought, and the list is read again (%j)', async (answer, words) => {
    service.aiTaskStatus.mockResolvedValueOnce(task('pending')).mockResolvedValue(task('success', answer))
    open()
    await generate()
    expect(screen.queryByRole('textbox', { name: 'What to generate test cases for' })).toBeNull()
    await nextRead()
    expect(said()).toEqual({ good: [STARTED], bad: [] })
    expect(casesMutate).not.toHaveBeenCalled()
    await nextRead()
    expect(said()).toEqual({ good: [STARTED, words], bad: [] })
    expect(casesMutate).toHaveBeenCalledTimes(1)
    await nextRead()
    expect(service.aiTaskStatus.mock.calls).toEqual([['t-1'], ['t-1']])
  })

  it.each([
    ['with the reason of the server', { error: 'The model did not answer, so no test cases were saved.' }, 'The model did not answer, so no test cases were saved.'],
    ['in its own words when there is no reason', { error: null }, 'The test cases could not be generated. Try again later.'],
  ])('that failed is said, %s', async (_how, answer, words) => {
    service.aiTaskStatus.mockResolvedValue(task('failure', answer))
    open()
    await generate()
    await nextRead()
    expect(said()).toEqual({ good: [STARTED], bad: [words] })
    expect(casesMutate).not.toHaveBeenCalled()
  })

  it('whose end nobody can read is not called failed', async () => {
    service.aiTaskStatus.mockRejectedValue(new Error('502'))
    open()
    await generate()
    for (let i = 0; i < 3; i += 1) await nextRead()
    expect(said().bad).toEqual(['No answer about the generated test cases yet. Check the list again later.'])
  })

  it('is followed on another tab as well', async () => {
    service.aiTaskStatus.mockResolvedValue(task('failure', { error: 'The model did not answer.' }))
    open()
    await generate()
    fireEvent.click(screen.getByRole('tab', { name: /Approvals/ }))
    expect(screen.getByText('Approvals are open')).toBeInTheDocument()
    await nextRead()
    expect(said().bad).toEqual(['The model did not answer.'])
  })

  it.each([
    ['the page is left', (view: ReturnType<typeof open>) => view.unmount()],
    ['another project is shown', () => selectProject('project-2')],
  ])('is no longer followed once %s', async (_when, leave) => {
    service.aiTaskStatus.mockResolvedValue(task('pending'))
    const view = open()
    await generate()
    await nextRead()
    leave(view)
    service.aiTaskStatus.mockResolvedValue(task('failure'))
    await nextRead()
    await nextRead()
    expect(service.aiTaskStatus).toHaveBeenCalledTimes(1)
    expect(said().bad).toEqual([])
  })

  it('from reviewed requirements shows its drafts in the form, and the list is read again', async () => {
    service.aiRequirementsAsync.mockResolvedValue({ task_id: 't-0', status: 'queued' })
    service.aiTaskStatus
      .mockResolvedValueOnce(task('success', { result: { requirements: [{ id: 'R1', ears: 'Pay as a guest' }], open_questions: [] } }) as never)
      .mockResolvedValueOnce(task('success', { result: {
        batch_id: 'b-1', generation_mode: 'raw', created_ids: ['c-9'], citations: [], coverage_summary: null, gaps_noted: [],
        test_cases: [{ title: 'Guest pays once', steps: [], test_type: 'functional', priority: 'high', severity: 'major' }],
      } }) as never)
    open()
    fireEvent.click(screen.getAllByRole('button', { name: 'AI Generate' })[0])
    fireEvent.change(screen.getByRole('textbox', { name: 'What to generate test cases for' }), { target: { value: 'Guest checkout' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Find requirements' })) })
    expect(casesMutate).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Generate test cases' })) })
    expect(screen.getByRole('heading', { name: 'Guest pays once' })).toBeInTheDocument()
    expect(casesMutate).toHaveBeenCalledTimes(1)
    expect(said()).toEqual({ good: [], bad: [] })
  })

  it('that could not start keeps the form and what was typed', async () => {
    service.aiGenerateAsync.mockRejectedValue(new Error('503'))
    open()
    await generate('Guest checkout')
    expect(screen.getByRole('alert')).toHaveTextContent('Could not start generation.')
    expect(said()).toEqual({ good: [], bad: [] })
    expect(screen.getByRole('textbox', { name: 'What to generate test cases for' })).toHaveValue('Guest checkout')
    expect(service.aiTaskStatus).not.toHaveBeenCalled()
  })
})
