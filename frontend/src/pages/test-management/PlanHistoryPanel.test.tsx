/**
 * TM-3 V1: a plan's History tab. What each version card says, the version's
 * test cases on request, and the restore: asked in the card with what it adds
 * and removes (read first, nothing sent), saved as a new version, and each
 * refusal shown as a sentence.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import toast from 'react-hot-toast'
import type { TestPlan, TestPlanItem, TestPlanVersion, TestPlanVersionDetail } from '@/types/test-management'

const usePlanHistory = vi.fn()
vi.mock('@/hooks/useTestManagement', () => ({
  usePlanHistory: (...args: unknown[]) => usePlanHistory(...args),
}))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({
  testManagementService: { getPlanVersion: vi.fn(), getPlanItems: vi.fn(), restorePlan: vi.fn() },
}))

import { testManagementService } from '@/services/testManagementService'
import PlanHistoryPanel, { PLAN_HISTORY_EMPTY_TEXT, PLAN_HISTORY_FAILED } from './PlanHistoryPanel'

const service = vi.mocked(testManagementService)

const PLAN: TestPlan = {
  id: 'pl-1', project_id: 'pr-1', name: 'Renamed plan', status: 'in_progress', ai_generated: false,
  total_cases: 2, executed_cases: 1, passed_cases: 0, failed_cases: 1, blocked_cases: 0,
  created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-03T10:00:00Z', version: 4,
}

function version(n: number, over: Partial<TestPlanVersion> = {}): TestPlanVersion {
  return {
    id: `pv-${n}`, plan_id: 'pl-1', version: n, name: 'Release 4.2 regression', status: 'draft', tags: [], item_count: 0,
    change_type: 'updated', changed_fields: [], changed_by_name: 'Tess Tester', source: 'person',
    created_at: `2026-12-0${n}T10:00:00Z`, ...over,
  }
}

const VERSIONS: TestPlanVersion[] = [
  version(4, {
    name: 'Renamed plan', status: 'in_progress', item_count: 2, change_type: 'repinned',
    item_changes: { repinned: { count: 1, items: [{ test_case_id: 'refund', test_case_title: 'Refund', from_version: 1, to_version: 3 }] } },
  }),
  version(3, {
    name: 'Renamed plan', status: 'in_progress', item_count: 2, change_type: 'updated', changed_fields: ['name', 'status'],
    change_summary: 'Scope widened after the audit',
  }),
  version(2, {
    item_count: 2, change_type: 'items_added', source: 'ai', changed_by_name: null,
    item_changes: { added: { count: 2, items: [
      { test_case_id: 'refund', test_case_title: 'Refund', pinned_case_version: 1 },
      { test_case_id: 'login', test_case_title: 'Log in', pinned_case_version: 1 },
    ] } },
  }),
  version(1, { change_type: 'created' }),
]

const V2_DETAIL: TestPlanVersionDetail = {
  ...VERSIONS[2],
  items: [
    { test_case_id: 'refund', test_case_title: 'Refund', pinned_case_version: 1, case_version: 3, order_index: 0 },
    { test_case_id: 'login', test_case_title: null, pinned_case_version: 1, case_version: null, order_index: 1 },
  ],
}

function planItem(caseId: string, over: Partial<TestPlanItem> = {}): TestPlanItem {
  return {
    id: `it-${caseId}`, plan_id: 'pl-1', test_case_id: caseId, order_index: 0, execution_status: 'not_run', created_at: 't',
    test_case_title: caseId, ...over,
  }
}

const mutate = vi.fn()

function show(over: { data?: unknown; error?: unknown; isLoading?: boolean; canRestore?: boolean; plan?: TestPlan } = {}) {
  usePlanHistory.mockReturnValue({
    data: 'data' in over ? over.data : VERSIONS, error: over.error, isLoading: over.isLoading ?? false, mutate,
  })
  const onChanged = vi.fn()
  render(<PlanHistoryPanel plan={over.plan ?? PLAN} canRestore={over.canRestore ?? true} onChanged={onChanged} />)
  return { onChanged }
}

const card = (n: number) => document.querySelector(`[data-plan-history-version="${n}"]`) as HTMLElement

beforeEach(() => {
  vi.clearAllMocks()
  mutate.mockResolvedValue(undefined)
  service.getPlanVersion.mockResolvedValue(V2_DETAIL)
  service.getPlanItems.mockResolvedValue([
    planItem('refund', { pinned_case_version: 3 }),
    planItem('void', { test_case_title: 'Void a payment', execution_status: 'failed' }),
  ])
})

describe('PlanHistoryPanel: reading', () => {
  it('reads the history of this plan; newest first, with who, what and how many test cases', () => {
    show()
    expect(usePlanHistory).toHaveBeenCalledWith('pl-1')
    expect([...document.querySelectorAll('[data-plan-history-version]')].map((c) => c.getAttribute('data-plan-history-version'))).toEqual(['4', '3', '2', '1'])
    expect(card(4)).toHaveTextContent('v4 — updated to latest')
    expect(card(4)).toHaveTextContent('by Tess Tester')
    expect(card(4)).toHaveTextContent('2 test cases')
    expect(card(4)).toHaveTextContent('current')
    expect(card(3)).not.toHaveTextContent('current')
    expect(card(4)).toHaveTextContent('Moved 1 test case to another case version: Refund: v1 → v3')
  })

  it('an edit shows each field before → after, and the summary its author gave', () => {
    show()
    const changes = within(card(3)).getByTestId('plan-history-changes-v3')
    expect([...changes.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      'Name: Release 4.2 regression → Renamed plan',
      'Status: Draft → In progress',
    ])
    expect(card(3)).toHaveTextContent('Scope widened after the audit')
  })

  it('added test cases are named with the version they were pinned to; an AI change carries its chip', () => {
    show()
    expect(card(2)).toHaveTextContent('Added 2 test cases: Refund (v1), Log in (v1)')
    expect(card(2).querySelector('[data-history-source="ai"]')).toHaveTextContent('AI')
    expect(card(2)).not.toHaveTextContent('by ')
    expect(card(1).querySelector('[data-history-changes]')).toBeNull()      // a creation changed nothing before it
  })

  it('more than eight named cases: eight, and the rest counted (also what the server did not name)', () => {
    const items = Array.from({ length: 10 }, (_, i) => ({ test_case_id: `c${i}`, test_case_title: `Case ${i}`, pinned_case_version: 1 }))
    show({ data: [version(2, { change_type: 'items_added', item_count: 300, item_changes: { added: { count: 300, items } } }), version(1)] })
    const line = card(2).querySelector('[data-plan-history-change="added"]') as HTMLElement
    expect(line.textContent).toBe(`Added 300 test cases: ${Array.from({ length: 8 }, (_, i) => `Case ${i} (v1)`).join(', ')} and 292 more`)
  })

  it('the oldest listed version has nothing to compare with: it names the fields it changed', () => {
    show({ data: [version(102, { changed_fields: ['tags', 'name'] })], plan: { ...PLAN, version: 102 } })
    expect(card(102)).toHaveTextContent('Changed: Name, Tags')
    // and the list says that older versions exist: it never reads as the whole history
    expect(document.querySelector('[data-plan-history-older]')).toHaveTextContent('The newest 1 version is listed. v1 to v101 are not.')
  })

  it('a history that reaches v1 carries no such line', () => {
    show()
    expect(document.querySelector('[data-plan-history-older]')).toBeNull()
  })

  it('a plan from before plan history says so, and a failed read says so: never an empty list', () => {
    show({ data: [] })
    expect(screen.getByText(PLAN_HISTORY_EMPTY_TEXT)).toBeInTheDocument()
  })

  it('a failed read is an alert', () => {
    show({ data: undefined, error: new Error('down') })
    expect(screen.getByRole('alert')).toHaveTextContent(PLAN_HISTORY_FAILED)
  })

  it('Show test cases reads that version once and lists its cases with their pins; a case that is gone says so', async () => {
    show()
    const toggle = within(card(2)).getByRole('button', { name: 'Show test cases' })
    expect(service.getPlanVersion).not.toHaveBeenCalled()                    // nothing read until asked
    fireEvent.click(toggle)
    const box = await waitFor(() => {
      const found = card(2).querySelector('[data-plan-version-items="2"]') as HTMLElement
      expect(found.querySelectorAll('[data-plan-version-item]')).toHaveLength(2)
      return found
    })
    expect([...box.querySelectorAll('[data-plan-version-item]')].map((li) => li.textContent)).toEqual([
      '#1 Refund · pinned v1',
      '#2 Deleted test case · pinned v1 · no longer in the project',
    ])
    expect(service.getPlanVersion.mock.calls).toEqual([['pl-1', 2]])
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Hide test cases' }))
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Show test cases' }))
    expect(service.getPlanVersion).toHaveBeenCalledTimes(1)
  })

  it('a version whose test cases cannot be read says so', async () => {
    service.getPlanVersion.mockRejectedValue(new Error('down'))
    show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Show test cases' }))
    expect(await within(card(2)).findByText('The test cases of v2 could not be read')).toBeInTheDocument()
  })
})

describe('PlanHistoryPanel: restore', () => {
  it('only an older version offers it, and only to someone who may change the plan', () => {
    show()
    expect(within(card(4)).queryByRole('button', { name: 'Restore this version' })).toBeNull()
    expect(within(card(2)).getByRole('button', { name: 'Restore this version' })).toBeEnabled()
  })

  it('a viewer reads the history and is offered no restore', () => {
    show({ canRestore: false })
    expect(screen.queryByRole('button', { name: 'Restore this version' })).toBeNull()
    expect(within(card(2)).getByRole('button', { name: 'Show test cases' })).toBeInTheDocument()
  })

  it('asks first, saying what comes back and what goes with its result; the question sends nothing', async () => {
    show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    const confirm = await within(card(2)).findByTestId('plan-restore-confirm')
    expect([...confirm.querySelectorAll('p span')].map((s) => s.textContent)).toEqual([
      "Restore v2 as a new version? The plan's name, description, objective, planned dates, owner and tags go back to v2; its status stays In progress.",
      '1 test case is removed (Void a payment) and 1 test case goes back to the case version pinned in v2.',
      'One removed test case has a recorded result, which is deleted with it.',
      '1 test case of v2 is no longer in the project and is left out.',
    ])
    expect(service.getPlanVersion.mock.calls).toEqual([['pl-1', 2]])
    expect(service.getPlanItems.mock.calls).toEqual([['pl-1']])
    expect(service.restorePlan).not.toHaveBeenCalled()

    fireEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(within(card(2)).queryByTestId('plan-restore-confirm')).toBeNull()
    expect(service.restorePlan).not.toHaveBeenCalled()
  })

  it('Restore sends the version and the plan version it was made on, then re-reads and says the new version', async () => {
    service.restorePlan.mockResolvedValue({
      plan: { ...PLAN, version: 5 }, from_version: 2, restored: true, items_added: 0, items_removed: 1, items_skipped: 1,
    })
    const { onChanged } = show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(await within(card(2)).findByTestId('plan-restore-confirm')).getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      'Restored v2 as v5. 1 test case no longer in the project was left out.',
    ))
    expect(service.restorePlan.mock.calls).toEqual([['pl-1', { version: 2, expected_version: 4 }]])
    expect(mutate).toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalledTimes(1)
    expect(within(card(2)).queryByTestId('plan-restore-confirm')).toBeNull()
  })

  it('the history is ahead of the plan row: the restore is made on the newest version', async () => {
    service.restorePlan.mockResolvedValue({ plan: { ...PLAN, version: 5 }, from_version: 2, restored: true, items_added: 0, items_removed: 0, items_skipped: 0 })
    show({ plan: { ...PLAN, version: 3 } })
    expect(card(4)).toHaveTextContent('current')
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(await within(card(2)).findByTestId('plan-restore-confirm')).getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(service.restorePlan).toHaveBeenCalledWith('pl-1', { version: 2, expected_version: 4 }))
  })

  it('a version that reads as the plan does now: says so, no toast, nothing re-read', async () => {
    service.restorePlan.mockResolvedValue({ plan: PLAN, from_version: 2, restored: false, items_added: 0, items_removed: 0, items_skipped: 0 })
    const { onChanged } = show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(await within(card(2)).findByTestId('plan-restore-confirm')).getByRole('button', { name: 'Restore' }))
    expect(await within(card(2)).findByRole('status')).toHaveTextContent('v2 matches the plan as it is now: nothing to restore.')
    expect(toast.success).not.toHaveBeenCalled()
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('a stale restore (409) says the plan changed and offers Reload, which re-reads the plan and its history', async () => {
    service.restorePlan.mockRejectedValue({ response: { status: 409, data: { detail: { current_version: 6, expected_version: 4, message: 'Test plan changed; refresh before saving edits' } } } })
    const { onChanged } = show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(await within(card(2)).findByTestId('plan-restore-confirm')).getByRole('button', { name: 'Restore' }))
    const alert = await within(card(2)).findByRole('alert')
    expect(alert).toHaveTextContent('This plan changed since you opened it.')
    expect(onChanged).not.toHaveBeenCalled()
    fireEvent.click(within(alert).getByRole('button', { name: 'Reload' }))
    expect(mutate).toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalledTimes(1)
    expect(within(card(2)).queryByRole('alert')).toBeNull()
  })

  it('any other refusal shows the server sentence (a viewer whose role changed, a version that is gone)', async () => {
    service.restorePlan.mockRejectedValue({ response: { status: 403, data: { detail: 'Requires TESTER or above' } } })
    show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(await within(card(2)).findByTestId('plan-restore-confirm')).getByRole('button', { name: 'Restore' }))
    expect(await within(card(2)).findByRole('status')).toHaveTextContent('Requires TESTER or above')
  })

  it('the old version cannot be read: says so and asks nothing', async () => {
    service.getPlanVersion.mockRejectedValue(new Error('down'))
    show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    expect(await within(card(2)).findByRole('status')).toHaveTextContent('v2 could not be read, so it cannot be restored now.')
    expect(within(card(2)).queryByTestId('plan-restore-confirm')).toBeNull()
    expect(service.restorePlan).not.toHaveBeenCalled()
  })

  it("the plan's test cases cannot be read: says so and asks nothing", async () => {
    service.getPlanItems.mockRejectedValue(new Error('down'))
    show()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    expect(await within(card(2)).findByRole('status')).toHaveTextContent("The plan's test cases could not be read, so nothing was restored.")
    expect(service.restorePlan).not.toHaveBeenCalled()
  })
})
