import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import GeneratedTestFiles from './GeneratedTestFiles'

const http = vi.hoisted(() => ({ getData: vi.fn(), postData: vi.fn() }))
vi.mock('@/services/http', () => http)
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isQaLead: true }) }))

const file = {
  id: 'one', case_id: 'abc', path: 'tests/test_total.py', content: '# <img src=x>\nassert total() == 4',
  language: 'python', framework: 'pytest', revision: 2, head_sha: 'a'.repeat(40), state: 'ready', can_review: true,
  checks: { discovery: 'passed', stability: 'passed', mutation: 'passed', added_value: 'passed',
    caught: ['M1', 'M2'], missed: ['M3'], additional: ['M2'] },
}
const path = '/api/v1/test-management/cases/abc/generated-tests'
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
beforeEach(() => vi.resetAllMocks())

async function show(row = file, writable = true) {
  http.getData.mockResolvedValueOnce([row, { ...row, id: 'foreign', path: 'other.py', case_id: 'wrong' }])
  render(<GeneratedTestFiles caseId="abc" title="Total" writable={writable} />)
  expect(http.getData).not.toHaveBeenCalled()
  click('Show generated tests')
  expect(await screen.findByText(file.path)).toBeVisible()
  expect(screen.queryByText('other.py')).toBeNull()
}

it('keeps the sandbox review and removes both delivery paths for a hidden case', async () => {
  http.getData.mockResolvedValueOnce([{ ...file, state: 'accepted', can_review: false }])
  render(<GeneratedTestFiles caseId="abc" title="Total" writable hidden />)
  click('Show generated tests')
  expect(await screen.findByText(file.path)).toBeVisible()
  expect(screen.queryByRole('button', { name: /Download patch|Review draft PR delivery/ })).toBeNull()
})

it('renders literal code and all checks then accepts the current revision only', async () => {
  await show()
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getByText(/<img src=x>/)).toBeVisible()
  expect(screen.getAllByText('Passed')).toHaveLength(4)
  expect(screen.getByText(/M3/)).toBeVisible()
  http.postData.mockResolvedValue({ ...file, state: 'accepted', revision: 3, can_review: false })
  click('Accept file')
  expect(await screen.findByText('Accepted')).toBeVisible()
  expect(http.postData).toHaveBeenCalledWith(path + '/one/review', { action: 'accept', revision: 2 }, expect.anything())
  expect(screen.queryByText('Edit file')).toBeNull()
})

it('requires confirmation, prevents unchecked acceptance and hides source after access loss', async () => {
  await show({ ...file, checks: { ...file.checks, mutation: 'not_checked' } })
  expect(screen.getByText('Accept file')).toBeDisabled()
  expect(screen.getByText('Not checked')).toBeVisible()
  click('Reject file')
  click('Cancel')
  expect(http.postData).not.toHaveBeenCalled()
  http.postData.mockRejectedValue(new Error('private'))
  click('Reject file')
  click('Confirm rejection')
  expect(await screen.findByRole('alert')).not.toHaveTextContent('private')
  http.getData.mockRejectedValue(new Error('private'))
  click('Refresh test files')
  expect(await screen.findByText('Could not load test files.')).toBeVisible()
  expect(screen.queryByText(file.path)).toBeNull()
})

it.each([[true, false], [false, true]])('requires both scope and server permission (%s, %s)', async (writable, allowed) => {
  await show({ ...file, can_review: allowed }, writable)
  expect(screen.queryByText('Edit file')).toBeNull()
  expect(screen.queryByText('Reject file')).toBeNull()
  expect(screen.queryByText('Accept file')).toBeNull()
})

it('requires explicit consent for generation and never resends an uncertain request', async () => {
  http.getData.mockResolvedValueOnce([]).mockResolvedValueOnce({
    state: 'idle', token: 'review', fork: true, can_generate: true,
  })
  render(<GeneratedTestFiles caseId="abc" title="Total" writable />)
  click('Show generated tests')
  expect(await screen.findByText(/runs its code in isolation/)).toBeVisible()
  click('Draft pytest file')
  expect(screen.getByText(/\$0.50 each/)).toBeVisible()
  click('Cancel')
  expect(http.postData).not.toHaveBeenCalled()
  click('Draft pytest file')
  http.postData.mockRejectedValue(new Error('private'))
  click('Generate and check')
  expect(await screen.findByRole('alert')).toHaveTextContent('Refresh to check')
  expect(screen.queryByText('Draft pytest file')).toBeNull()
  expect(http.postData).toHaveBeenCalledExactlyOnceWith(path + '/job',
    { action: 'generate', token: 'review' }, expect.anything())
})

it('exposes a model-free recheck for the pending revision and blocks duplicate requests', async () => {
  http.getData.mockResolvedValueOnce([{ ...file, state: 'pending' }])
    .mockResolvedValueOnce({ state: 'idle', token: 'review', can_generate: false })
  render(<GeneratedTestFiles caseId="abc" title="Total" writable />)
  click('Show generated tests')
  expect(await screen.findByText('Recheck saved file')).toBeVisible()
  http.postData.mockResolvedValue({ state: 'queued', token: null })
  click('Recheck saved file')
  expect(await screen.findByText(/Queued for isolated checks/)).toBeVisible()
  expect(screen.queryByText('Recheck saved file')).toBeNull()
  expect(http.postData).toHaveBeenCalledExactlyOnceWith(path + '/job',
    { action: 'recheck', token: 'review', file_id: file.id, revision: file.revision }, expect.anything())
})

it('requires human confirmation and offers defect creation separately from file acceptance', async () => {
  const report = { base_result: 'passed', decision: null, defect_id: null }
  const bug = { ...file, state: 'possible_bug', base_sha: 'abcdef012345',
    intent: { kind: 'ticket', source: 'QA-5', first_line: 2, last_line: 2, excerpt: '<strong>Item total stays unchanged</strong>' },
    checks: { ...file.checks, stability: 'failed', mutation: 'not_checked', added_value: 'not_checked',
      caught: [], missed: [], additional: [], bug: report } }
  http.getData.mockResolvedValueOnce([bug]).mockResolvedValueOnce({ state: 'disabled' })
  render(<GeneratedTestFiles caseId="abc" title="Total" writable />)
  click('Show generated tests')
  expect(await screen.findByText('Possible bug found')).toBeVisible()
  expect(screen.getByText(/Base commit abcdef0123 · Passed/)).toBeVisible()
  expect(screen.getByText(bug.intent.excerpt)).toBeVisible()
  expect(screen.queryByText('Accept file')).toBeNull()
  click('Dismiss bug')
  click('Cancel')
  expect(http.postData).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('checkbox'))
  click('Confirm bug')
  http.postData.mockResolvedValueOnce({ ...bug, can_review: false, revision: 3,
    checks: { ...bug.checks, bug: { ...report, decision: 'confirmed', defect_id: 'D1' } } })
  click('Confirm report')
  expect(await screen.findByText('Defect created · D1')).toBeVisible()
  expect(screen.queryByText('Confirm bug')).toBeNull()
  expect(http.postData).toHaveBeenCalledExactlyOnceWith(path + '/one/review',
    { action: 'confirm_with_defect', revision: 2 }, expect.anything())
})

it('downloads only the accepted revision through the scoped endpoint', async () => {
  const download = vi.spyOn(await import('@/utils/download'), 'downloadBlob').mockImplementation(() => {})
  const patch = new Blob(['--- /dev/null\n+++ b/tests/test_total.py\n'])
  await show({ ...file, state: 'accepted', can_review: false })
  http.getData.mockResolvedValueOnce(patch)
  click('Download patch')
  await vi.waitFor(() => expect(download).toHaveBeenCalledWith(patch, 'testlookup-one.patch'))
  expect(http.getData).toHaveBeenLastCalledWith(path + '/one/patch', expect.objectContaining({
    params: { revision: 2 }, responseType: 'blob',
  }))
  download.mockRestore()
})

it('binds delivery authorization to the reviewed file list and never posts on cancel', async () => {
  await show({ ...file, state: 'accepted', can_review: false })
  http.getData.mockResolvedValue({ digest: 'reviewed', paths: ['tests/test_another.py'], message: 'Authorize these files?' })
  click('Review draft PR delivery')
  expect(await screen.findByText('tests/test_another.py')).toBeVisible()
  click('Cancel')
  expect(http.postData).not.toHaveBeenCalled()
  click('Review draft PR delivery')
  await screen.findByText('tests/test_another.py')
  http.postData.mockResolvedValue({ message: 'Operator approval expires soon.', approval_id: 'delivery-123' })
  click('Authorize delivery')
  expect(await screen.findByText('delivery-123')).toBeVisible()
  expect(http.postData).toHaveBeenCalledExactlyOnceWith(path + '/one/delivery',
    { revision: 2, digest: 'reviewed' }, expect.anything())
})
