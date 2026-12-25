import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/store/authStore'
import DescriptionGeneration from './DescriptionGeneration'

const service = vi.hoisted(() => ({
  aiRequirementsAsync: vi.fn(), aiGenerateAsync: vi.fn(), aiTaskStatus: vi.fn(),
}))
const onClose = vi.fn()
const notify = vi.hoisted(() => vi.fn())
vi.mock('react-hot-toast', () => ({ default: { success: notify } }))
vi.mock('@/services/testManagementService', () => ({ testManagementService: service }))

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { role: 'TESTER' } as never })
  service.aiRequirementsAsync.mockResolvedValue({ task_id: 'extract' })
  service.aiGenerateAsync.mockResolvedValue({ task_id: 'generate' })
  render(<MemoryRouter><DescriptionGeneration projectId="p" onClose={onClose} /></MemoryRouter>)
  fireEvent.change(screen.getByLabelText(/What to generate/), { target: { value: 'Apply coupon' } })
})

async function extract() {
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'success', result: {
    requirements: [
      { id: 'R1', ears: 'Apply', source: 'Apply', source_found: true, blocking_ambiguity: 'How many?' },
      { id: 'R2', ears: 'Reject expired' }, { id: 'R3', ears: 'Remove me' },
    ], open_questions: ['Where?'],
  } })
  fireEvent.click(screen.getByText('Find requirements'))
  return screen.findByText('Generate test cases')
}

it('reviews before saving and shows linked, missing and unlinked drafts to testers', async () => {
  const generate = await extract()
  expect(generate).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Requirement R1'), { target: { value: 'Apply once' } })
  fireEvent.click(screen.getByLabelText('Remove R3'))
  fireEvent.change(screen.getByLabelText('Where?'), { target: { value: 'Checkout' } })
  fireEvent.change(screen.getByLabelText('Answer for R1'), { target: { value: 'One' } })
  service.aiTaskStatus.mockImplementationOnce(async () => ({ status: 'success', result: {
    batch_id: 'b', generation_mode: 'raw', confirmed: service.aiGenerateAsync.mock.calls[0][0].confirmed,
    created_ids: ['a', 'b'], citations: [], gaps_noted: [],
    test_cases: [{ title: 'Coupon', steps: [], expected_result: 'Must check: discount', requirement_refs: ['R1'] },
      { title: 'Other', steps: [] }],
  } }))
  fireEvent.click(generate)
  expect(await screen.findByText('No draft case')).toBeVisible()
  expect(screen.getByText('Not linked to a requirement')).toBeVisible()
  expect(screen.getByText(/Must check: discount/)).toBeVisible()
  expect(screen.queryByText('Accept draft')).toBeNull()
  expect(screen.getByRole('link', { name: 'Coupon' })).toHaveAttribute('href', '#draft-a')
  expect(service.aiGenerateAsync).toHaveBeenCalledWith({
    requirements: 'Apply coupon', project_id: 'p', persist: true,
    confirmed: { continue_unanswered: false, questions: [{ question: 'Where?', answer: 'Checkout' }],
      items: [expect.objectContaining({ id: 'R1', ears: 'Apply once', answer: 'One' }), expect.objectContaining({ id: 'R2' })] },
  })
})

it('requires an explicit decision to skip a blocking question', async () => {
  const button = await extract()
  fireEvent.click(screen.getByRole('checkbox'))
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'failure', error: 'Model unavailable' })
  fireEvent.click(button)
  expect(await screen.findByRole('alert')).toHaveTextContent('Model unavailable')
  expect(service.aiGenerateAsync.mock.calls[0][0].confirmed.continue_unanswered).toBe(true)
})

it('queues one-step generation in the background and closes without polling', async () => {
  fireEvent.click(screen.getByText('Generate & Save'))
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  expect(notify).toHaveBeenCalledWith(expect.stringContaining('background'), expect.anything())
  expect(service.aiGenerateAsync).toHaveBeenCalledWith({ project_id: 'p', requirements: 'Apply coupon', persist: true })
  expect(service.aiRequirementsAsync).not.toHaveBeenCalled()
  expect(service.aiTaskStatus).not.toHaveBeenCalled()
})

it('keeps the description open if the queue does not return a task ID', async () => {
  service.aiGenerateAsync.mockResolvedValueOnce({})
  fireEvent.click(screen.getByText('Generate & Save'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not start generation')
  expect(screen.getByLabelText(/What to generate/)).toHaveValue('Apply coupon')
  expect(notify).not.toHaveBeenCalled()
  expect(onClose).not.toHaveBeenCalled()
})

it('does not close another form if the queue responds after dismissal', async () => {
  let resolve!: (value: { task_id: string }) => void
  service.aiGenerateAsync.mockReturnValueOnce(new Promise(done => { resolve = done }))
  fireEvent.click(screen.getByText('Generate & Save'))
  fireEvent.click(screen.getByText('Close'))
  expect(onClose).toHaveBeenCalledTimes(1)
  cleanup()
  resolve({ task_id: 'late' })
  await waitFor(() => expect(notify).toHaveBeenCalledTimes(1))
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(service.aiTaskStatus).not.toHaveBeenCalled()
})

it('rechecks the original reviewed job without submitting twice', async () => {
  const generate = await extract()
  fireEvent.change(screen.getByLabelText('Answer for R1'), { target: { value: 'One' } })
  service.aiTaskStatus.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ status: 'failure', error: 'Too long' })
  fireEvent.click(generate)
  fireEvent.click(await screen.findByText('Check status'))
  expect(await screen.findByText('Too long')).toBeVisible()
  expect(service.aiGenerateAsync).toHaveBeenCalledTimes(1)
  expect(service.aiRequirementsAsync).toHaveBeenCalledTimes(1)
  expect(service.aiTaskStatus).toHaveBeenLastCalledWith('generate')
  expect(onClose).not.toHaveBeenCalled()
})

it('keeps the description editable after empty extraction', async () => {
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'success', result: { requirements: [] } })
  fireEvent.click(screen.getByText('Find requirements'))
  expect(await screen.findByRole('alert')).toHaveTextContent('No requirements found')
  expect(screen.getByLabelText(/What to generate/)).toBeEnabled()
})
