import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/store/authStore'
import { ragService } from '@/services/ragGenerationService'
import DescriptionGeneration from './DescriptionGeneration'

const service = vi.hoisted(() => ({
  aiRequirementsAsync: vi.fn(), aiGenerateAsync: vi.fn(), aiMissingAsync: vi.fn(), aiTaskStatus: vi.fn(),
}))
const onClose = vi.fn()
const onGenerated = vi.fn()
const notify = vi.hoisted(() => vi.fn())
vi.mock('react-hot-toast', () => ({ default: { success: notify } }))
vi.mock('@/services/testManagementService', () => ({ testManagementService: service }))
vi.mock('@/services/ragGenerationService', () => ({ ragService: { acceptCase: vi.fn(), rejectCase: vi.fn() } }))

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { role: 'TESTER' } as never })
  service.aiRequirementsAsync.mockResolvedValue({ task_id: 'extract' })
  service.aiGenerateAsync.mockResolvedValue({ task_id: 'generate' })
  service.aiMissingAsync.mockResolvedValue({ task_id: 'check' })
  render(<MemoryRouter><DescriptionGeneration projectId="p" onClose={onClose} onGenerated={onGenerated} /></MemoryRouter>)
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
  expect(screen.queryByText('Check for missing cases')).toBeNull()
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

const original = { title: 'Apply coupon', steps: [], requirement_refs: ['R1'], review_reason: 'Invented by generator' }
const noGaps = { batch_id: 'batch', created_ids: [], test_cases: [], rejected: [], open_questions: [] }
const extra = { title: 'Expired coupon', requirement_refs: ['R2'], review_reason: 'Expiry is a separate rule.',
  steps: [{ step_number: 1, action: 'Submit the expired coupon', expected_result: 'The total stays the same.' }] }
const added = { ...noGaps, created_ids: ['new'], test_cases: [extra] }

async function reviewedDrafts(answer?: string) {
  const generate = await extract()
  if (answer) fireEvent.change(screen.getByLabelText('Answer for R1'), { target: { value: answer } })
  else fireEvent.click(screen.getByRole('checkbox'))
  service.aiTaskStatus.mockImplementationOnce(async () => ({ status: 'success', result: {
    batch_id: 'batch', generation_mode: 'raw', can_check_missing: true,
    confirmed: service.aiGenerateAsync.mock.calls[0][0].confirmed,
    created_ids: ['first', 'second'], citations: [], gaps_noted: [],
    test_cases: [original, { title: 'Apply twice', steps: [] }],
  } }))
  fireEvent.click(generate)
  return screen.findByRole('button', { name: 'Check for missing cases' })
}

it('checks only on request, appends new drafts once and keeps prior QA decisions on the correct cases', async () => {
  act(() => useAuthStore.setState({ user: { role: 'QA_ENGINEER' } as never }))
  const check = await reviewedDrafts()
  expect(screen.getByText(/up to two more model calls/)).toBeVisible()
  expect(screen.queryByText('Added by review')).toBeNull()
  expect(service.aiMissingAsync).not.toHaveBeenCalled()
  fireEvent.click(screen.getAllByText('Accept draft')[0])
  expect(await screen.findByText('Accepted as draft')).toBeVisible()
  fireEvent.click(screen.getByText('Reject draft'))
  expect(await screen.findByText('Rejected')).toBeVisible()
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'success', result: added })
  fireEvent.click(check)
  fireEvent.click(check)
  expect(await screen.findByText('Checked. 1 draft added.')).toBeVisible()
  expect(service.aiMissingAsync).toHaveBeenCalledExactlyOnceWith({ project_id: 'p', batch_id: 'batch' })
  expect(service.aiTaskStatus).toHaveBeenLastCalledWith('check')
  expect(screen.queryByText('Check for missing cases')).toBeNull()
  expect(screen.getByText('Accepted as draft')).toBeVisible()
  expect(screen.getByText('Rejected')).toBeVisible()
  expect(screen.getByText('Added by review').parentElement).toHaveTextContent(extra.review_reason)
  expect(screen.getByRole('link', { name: extra.title })).toHaveAttribute('href', '#draft-new')
  expect(onGenerated).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByText('Accept draft'))
  expect(ragService.acceptCase).toHaveBeenNthCalledWith(1, 'batch', 'first')
  expect(ragService.rejectCase).toHaveBeenCalledWith('batch', 'second')
  expect(ragService.acceptCase).toHaveBeenNthCalledWith(2, 'batch', 'new')
  await waitFor(() => expect(screen.getAllByText('Accepted as draft')).toHaveLength(2))
})

it('distinguishes declined suggestions and open questions from finding no missing cases', async () => {
  const check = await reviewedDrafts()
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'success', result: {
    ...noGaps, rejected: [{ title: 'Duplicate', reason: 'Already tested.' }], open_questions: ['Expiry time zone?'],
  } })
  fireEvent.click(check)
  expect(await screen.findByText('Checked. No drafts added.')).toBeVisible()
  expect(screen.getByText('Skipped Duplicate · Already tested.')).toBeVisible()
  expect(screen.getByText('Open question · Expiry time zone?')).toBeVisible()
  expect(screen.queryByText(/No missing cases found/)).toBeNull()
  expect(onGenerated).toHaveBeenCalledTimes(1)
})

it('keeps skipped requirements visible even when the model reports no gaps', async () => {
  const check = await reviewedDrafts()
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'success', result: noGaps })
  fireEvent.click(check)
  expect(await screen.findByText('Checked. No drafts added.')).toBeVisible()
  expect(screen.getByText(/Review the unanswered requirements/)).toBeVisible()
  expect(screen.getByText('How many?')).toBeVisible()
  expect(screen.queryByText(/No missing cases found/)).toBeNull()
})

it('rechecks status without a second paid request, then reports an explicit no-gap result', async () => {
  const check = await reviewedDrafts('One')
  service.aiTaskStatus.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ status: 'success', result: noGaps })
  fireEvent.click(check)
  const status = await screen.findByText('Check status')
  expect(check).toBeDisabled()
  fireEvent.click(status)
  expect(await screen.findByText('Checked. No missing cases found.')).toBeVisible()
  expect(service.aiMissingAsync).toHaveBeenCalledTimes(1)
  expect(onGenerated).toHaveBeenCalledTimes(1)
})

it.each(['The model took too long.', 'Model unavailable'])('reports not checked when the job fails with %s', async error => {
  const check = await reviewedDrafts()
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'failure', error })
  fireEvent.click(check)
  expect(await screen.findByRole('alert')).toHaveTextContent(`Not checked. ${error}`)
  expect(screen.getByText('2 cases generated')).toBeVisible()
  expect(screen.queryByText(/Checked\./)).toBeNull()
})

it.each([
  { ...noGaps, batch_id: 'another' },
  { ...added, created_ids: ['first'] },
  { ...added, created_ids: [] },
  { ...added, test_cases: [{ ...extra, steps: [] }] },
  { ...added, test_cases: [{ ...extra, requirement_refs: [] }] },
  { ...added, test_cases: [{ ...extra, requirement_refs: ['R7'] }] },
  { ...added, test_cases: [{ ...extra, requirement_refs: 'invalid' }] },
  { batch_id: 'batch' },
])('keeps the original drafts and declines an invalid result %o', async result => {
  const check = await reviewedDrafts()
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'success', result })
  fireEvent.click(check)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not verify the result.')
  expect(check).toBeDisabled()
  expect(screen.getByText('2 cases generated')).toBeVisible()
  expect(screen.queryByText(/Checked\./)).toBeNull()
  expect(screen.queryByText('Added by review')).toBeNull()
  expect(onGenerated).toHaveBeenCalledTimes(1)
})

it('requires explicit success before showing an empty review as no gaps', async () => {
  const check = await reviewedDrafts()
  service.aiTaskStatus.mockResolvedValueOnce({ status: 'unknown', result: noGaps })
  fireEvent.click(check)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not verify the result.')
  expect(screen.queryByText(/No missing cases found/)).toBeNull()
})

it('shows a refused check without polling or discarding saved cases', async () => {
  const check = await reviewedDrafts()
  service.aiMissingAsync.mockRejectedValueOnce({ response: { status: 429 } })
  fireEvent.click(check)
  expect(await screen.findByRole('alert')).toHaveTextContent('Not checked. Hourly generation limit reached.')
  expect(service.aiTaskStatus).toHaveBeenCalledTimes(2)
  expect(screen.getByText('2 cases generated')).toBeVisible()
})

it('prevents a duplicate submission after the queue response is lost', async () => {
  const check = await reviewedDrafts()
  service.aiMissingAsync.mockRejectedValueOnce(new Error('network timeout'))
  fireEvent.click(check)
  expect(await screen.findByRole('alert')).toHaveTextContent('The check may still be running')
  expect(check).toBeDisabled()
  fireEvent.click(check)
  expect(service.aiMissingAsync).toHaveBeenCalledTimes(1)
  expect(service.aiTaskStatus).toHaveBeenCalledTimes(2)
  expect(screen.getByText('2 cases generated')).toBeVisible()
})

it('does not resubmit a running or completed check after a conflict', async () => {
  const check = await reviewedDrafts()
  service.aiMissingAsync.mockRejectedValueOnce({ response: { status: 409 } })
  fireEvent.click(check)
  expect(await screen.findByRole('alert')).toHaveTextContent('A check is already running or complete.')
  expect(check).toBeDisabled()
  expect(service.aiTaskStatus).toHaveBeenCalledTimes(2)
})

it('ignores a late review result after leaving the project', async () => {
  const check = await reviewedDrafts()
  let finish!: (value: unknown) => void
  service.aiTaskStatus.mockReturnValueOnce(new Promise(done => { finish = done }))
  fireEvent.click(check)
  await waitFor(() => expect(service.aiTaskStatus).toHaveBeenLastCalledWith('check'))
  cleanup()
  await act(async () => finish({ status: 'success', result: added }))
  expect(onGenerated).toHaveBeenCalledTimes(1)
})
