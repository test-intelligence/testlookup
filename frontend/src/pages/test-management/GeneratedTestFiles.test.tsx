import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import GeneratedTestFiles from './GeneratedTestFiles'

const http = vi.hoisted(() => ({ getData: vi.fn(), postData: vi.fn() }))
vi.mock('@/services/http', () => http)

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
