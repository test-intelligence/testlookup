/** The reviewer's verdict on an AI-flagged failure: read, set, file a defect, clear, and refusals. */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { testExecutionReviewService, type TestExecutionReviewRead } from '@/services/testExecutionReviewService'
import ReviewStateControl from './ReviewStateControl'

vi.mock('@/services/testExecutionReviewService', () => ({
  testExecutionReviewService: { get: vi.fn(), upsert: vi.fn(), clear: vi.fn() },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
const service = vi.mocked(testExecutionReviewService)

const review = (over: Partial<TestExecutionReviewRead> = {}): TestExecutionReviewRead => ({
  id: 'r1', test_case_id: 'case-1', project_id: 'p1', state: 'reviewed', reviewed_by_user_id: 'u1',
  reviewed_by_username: 'alice', reviewed_by_full_name: 'Alice Doe', defect_link: null, note: null,
  transitioned_at: null, created_at: '', updated_at: null, ...over,
})
const refusal = (status: number, detail?: unknown) => Object.assign(new Error('x'), { response: { status, data: { detail } } })

const show = () => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><ReviewStateControl testCaseId="case-1" /></SWRConfig>,
)
const openMenu = async (label: RegExp) => fireEvent.click(await screen.findByRole('button', { name: label }))
const pick = (label: RegExp) => fireEvent.click(screen.getByRole('button', { name: label }))
const url = () => screen.getByPlaceholderText(/jira\.example\.com/)

beforeEach(() => {
  vi.resetAllMocks()
  service.get.mockResolvedValue(null)
})

describe('ReviewStateControl', () => {
  it('a 404 is "no review yet": it reads as pending', async () => {
    service.get.mockRejectedValue(refusal(404))
    show()
    expect(await screen.findByRole('button', { name: /Pending Human Review/ })).toBeInTheDocument()
  })

  it('names the verdict and who gave it, and does not offer the current one again', async () => {
    service.get.mockResolvedValue(review())
    show()
    await openMenu(/Reviewed.*by Alice Doe/)
    expect(screen.getByRole('button', { name: /A person confirmed this result/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: /False positive/ })).toBeEnabled()
  })

  it('one click records a verdict and the badge follows the server’s answer', async () => {
    service.upsert.mockResolvedValue(review({ state: 'false_positive', reviewed_by_full_name: null }))
    show()
    await openMenu(/Pending Human Review/)
    expect(screen.queryByRole('button', { name: /Clear review/ })).toBeNull()
    pick(/False positive/)
    expect(await screen.findByRole('button', { name: /False positive.*by alice/ })).toBeInTheDocument()
    expect(service.upsert).toHaveBeenCalledWith('case-1', { state: 'false_positive' })
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('a defect needs its link: nothing is sent until there is one, and blanks are trimmed', async () => {
    service.upsert.mockResolvedValue(review({ state: 'defect_filed' }))
    show()
    await openMenu(/Pending Human Review/)
    pick(/Defect filed/)
    expect(service.upsert).not.toHaveBeenCalled()
    const save = screen.getByRole('button', { name: 'Save' })
    fireEvent.change(url(), { target: { value: '   ' } })
    expect(save).toBeDisabled()
    fireEvent.change(url(), { target: { value: ' https://jira.test/browse/P-1 ' } })
    fireEvent.change(screen.getByPlaceholderText(/Optional note/), { target: { value: '  ' } })
    fireEvent.click(save)
    expect(await screen.findByRole('button', { name: /Defect filed/ })).toBeInTheDocument()
    expect(service.upsert).toHaveBeenCalledWith('case-1', { state: 'defect_filed', defect_link: 'https://jira.test/browse/P-1' })
  })

  it('Cancel on the defect form returns to the choices with the link cleared', async () => {
    show()
    await openMenu(/Pending Human Review/)
    pick(/Defect filed/)
    fireEvent.change(url(), { target: { value: 'https://jira.test/browse/P-1' } })
    pick(/Cancel/)
    expect(screen.getByRole('listbox')).toBeInTheDocument()
    pick(/Defect filed/)
    expect(url()).toHaveValue('')
  })

  it('a refusal shows the server’s sentence and keeps the old verdict', async () => {
    service.upsert.mockRejectedValue(refusal(403, 'Only QA engineers can review'))
    show()
    await openMenu(/Pending Human Review/)
    pick(/Reproducible/)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Only QA engineers can review'))
    expect(screen.getByRole('button', { name: /Pending Human Review/ })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: /Reproducible/ })).toBeEnabled())
  })

  it('a failed clear keeps the verdict; a clear goes back to pending', async () => {
    service.get.mockResolvedValue(review())
    service.clear.mockRejectedValueOnce(new Error('500'))
    service.clear.mockResolvedValueOnce(undefined as never)
    show()
    await openMenu(/Reviewed/)
    pick(/Clear review/)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to clear review'))
    expect(screen.getByRole('button', { name: /by Alice Doe/ })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: /Clear review/ })).toBeEnabled())
    pick(/Clear review/)
    expect(await screen.findByRole('button', { name: /Pending Human Review/ })).toBeInTheDocument()
  })

  it('a validation refusal reaches the toast as text', async () => {
    service.upsert.mockRejectedValue(refusal(422, [{ loc: ['body', 'note'], msg: 'too long', type: 'x' }]))
    show()
    await openMenu(/Pending Human Review/)
    pick(/Reproducible/)
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(typeof vi.mocked(toast.error).mock.calls[0][0]).toBe('string')
  })

  it('a failed read is not shown as pending', async () => {
    service.get.mockRejectedValue(refusal(500))
    show()
    await waitFor(() => expect(screen.queryByText(/Loading review/)).toBeNull())
    expect(screen.queryByText(/Pending Human Review/)).toBeNull()
  })

  it('after a failed read no verdict is offered until Retry has read the stored one', async () => {
    service.get.mockRejectedValueOnce(refusal(500, 'The database is starting.')).mockResolvedValue(review())
    show()
    const retry = await screen.findByRole('button', { name: 'Could not load the review. Retry' })
    expect(retry).toHaveAttribute('title', 'The database is starting.')
    expect(screen.queryByTitle('Change review state')).toBeNull()
    fireEvent.click(retry)
    await openMenu(/Reviewed.*by Alice Doe/)
    expect(screen.getByRole('listbox')).toBeInTheDocument()
  })

  it('a defect link typed for one test is not carried to the next test', async () => {
    const at = (testCaseId: string) => (
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><ReviewStateControl testCaseId={testCaseId} /></SWRConfig>
    )
    const view = render(at('case-1'))
    await openMenu(/Pending Human Review/)
    pick(/Defect filed/)
    fireEvent.change(url(), { target: { value: 'https://jira.test/browse/P-1' } })
    view.rerender(at('case-2'))
    await waitFor(() => expect(service.get).toHaveBeenCalledWith('case-2'))
    await screen.findByRole('button', { name: /Pending Human Review/ })
    expect(screen.queryByPlaceholderText(/jira\.example\.com/)).toBeNull()
  })
})
