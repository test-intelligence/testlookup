/**
 * LifecyclePanel when things go wrong: a refused move, a list of moves that
 * cannot be read, a form that is left (`LifecyclePanel.test.tsx` covers the
 * moves that work and the refresh that fails after one).
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { testManagementService } from '@/services/testManagementService'
import type { AllowedTestCaseTransition, ManagedTestCase } from '@/types/test-management'
import LifecyclePanel from './LifecyclePanel'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(),
  testManagementService: { getAllowedTransitions: vi.fn(), transitionCase: vi.fn() },
}))
const service = vi.mocked(testManagementService)

const CASE: ManagedTestCase = {
  id: 'c-1', project_id: 'project-1', title: 'Verify refund email', test_type: 'functional', priority: 'high', severity: 'major',
  test_suite_id: null, status: 'under_review', version: 4, is_automated: false, automation_status: 'not_automated', ai_generated: false,
  created_at: '2026-10-01T15:00:00Z', updated_at: '2026-10-05T15:00:00Z',
}
const moves = (...actions: string[]) => actions.map((action) => ({ action, allowed: true })) as AllowedTestCaseTransition[]
const refused = (detail: unknown) => ({ response: { status: 409, data: { detail } } })

function open(caseItem: Partial<ManagedTestCase> = {}) {
  const onChanged = vi.fn()
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <LifecyclePanel caseItem={{ ...CASE, ...caseItem }} onChanged={onChanged} />
    </SWRConfig>,
  )
  return onChanged
}
const move = (name: string) => screen.findByRole('button', { name })
const form = (name: string) => screen.getByRole('region', { name })

beforeEach(() => {
  vi.resetAllMocks()
  service.getAllowedTransitions.mockResolvedValue(moves('unclaim', 'reject'))
})

describe('LifecyclePanel: a move the server refuses', () => {
  it.each([
    ['its own words', 'Only the reviewer can unclaim it', 'Only the reviewer can unclaim it'],
    ['the state it is in now', { current_state: 'needs_update', attempted_action: 'unclaim' }, 'Unclaim review is no longer allowed from needs update.'],
    ['a plain sentence', undefined, 'The lifecycle action could not be completed.'],
  ])('says why in %s and offers the moves that are allowed now', async (_what, detail, sentence) => {
    service.transitionCase.mockRejectedValueOnce(refused(detail))
    const onChanged = open()
    await move('Unclaim review')
    service.getAllowedTransitions.mockResolvedValue(moves('approve'))
    fireEvent.click(await move('Unclaim review'))
    expect(await screen.findByRole('alert')).toHaveTextContent(sentence)
    expect(await move('Approve')).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Unclaim review' })).toBeNull()
    expect(onChanged).not.toHaveBeenCalled()
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('keeps the notes for another try, and the next try takes the old error away', async () => {
    const rejected = { ...CASE, status: 'rejected', version: 5 } as ManagedTestCase
    service.transitionCase.mockRejectedValueOnce(refused('Locked')).mockResolvedValueOnce(rejected)
    const onChanged = open()
    fireEvent.click(await move('Reject'))
    fireEvent.change(within(form('Reject')).getByRole('textbox'), { target: { value: 'Duplicate' } })
    fireEvent.click(within(form('Reject')).getByRole('button', { name: 'Reject' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Locked')
    expect(within(form('Reject')).getByRole('textbox')).toHaveValue('Duplicate')

    fireEvent.click(within(form('Reject')).getByRole('button', { name: 'Reject' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(rejected))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByRole('region', { name: 'Reject' })).toBeNull()
    expect(service.transitionCase.mock.calls).toEqual(Array(2).fill(['c-1', { action: 'reject', expected_version: 4, notes: 'Duplicate' }]))
  })

  it('Cancel leaves the form and sends nothing', async () => {
    open()
    fireEvent.click(await move('Reject'))
    fireEvent.change(within(form('Reject')).getByRole('textbox'), { target: { value: 'Duplicate' } })
    fireEvent.click(within(form('Reject')).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name: 'Reject' })).toBeNull()
    expect(service.transitionCase).not.toHaveBeenCalled()
  })
})

describe('LifecyclePanel: the list of moves', () => {
  it('cannot be read: nothing is offered from what the case row says; Retry reads it again', async () => {
    service.getAllowedTransitions.mockRejectedValueOnce(new Error('503'))
    open({ allowed_actions: ['unclaim'] })
    const retry = await move('Retry lifecycle actions')
    expect(screen.queryByRole('button', { name: 'Unclaim review' })).toBeNull()
    fireEvent.click(retry)
    expect(await move('Unclaim review')).toBeEnabled()
    expect(service.getAllowedTransitions.mock.calls).toEqual([['c-1'], ['c-1']])
    expect(screen.queryByRole('button', { name: 'Retry lifecycle actions' })).toBeNull()
  })

  it('is empty: it says so', async () => {
    service.getAllowedTransitions.mockResolvedValue([])
    open()
    expect(await screen.findByText('No lifecycle actions are available.')).toBeInTheDocument()
  })

  it('says why a case needs an update', async () => {
    open({ status: 'needs_update', needs_update_reason: 'linked_test_failing', lifecycle_state_changed_at: '2026-10-05T15:00:00Z' })
    expect(screen.getByText('Needs update: linked test failing')).toBeInTheDocument()
    expect(screen.getByText('needs update')).toBeInTheDocument()
    expect(screen.getByText('since Oct 5, 10:00')).toBeInTheDocument()
    await move('Unclaim review')
  })
})
