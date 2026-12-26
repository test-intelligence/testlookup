/** TM-3 V1 / V4: what the plan History tab says, and what a restore is said to do before it is sent. */
import { describe, expect, it } from 'vitest'
import type { TestPlanItem, TestPlanVersion, TestPlanVersionDetail } from '@/types/test-management'
import {
  diffPlanFields,
  itemChangeLines,
  itemsBehind,
  planChangeLabel,
  planFieldLabels,
  restorePreview,
  olderVersionsNote,
  restoredToast,
  restoreSentences,
} from './planHistoryModel'

function version(n: number, over: Partial<TestPlanVersion> = {}): TestPlanVersion {
  return {
    id: `pv-${n}`, plan_id: 'pl-1', version: n, name: 'Release 4.2 regression', status: 'draft', tags: [], item_count: 0,
    change_type: 'updated', changed_fields: [], created_at: '2026-12-01T10:00:00Z', ...over,
  }
}

function item(caseId: string, over: Partial<TestPlanItem> = {}): TestPlanItem {
  return {
    id: `it-${caseId}`, plan_id: 'pl-1', test_case_id: caseId, order_index: 0, execution_status: 'not_run', created_at: 't',
    test_case_title: `Case ${caseId}`, ...over,
  }
}

describe('diffPlanFields', () => {
  it('names each field that differs, in reading order, with — for an empty side', () => {
    const before = version(1, { objective: null, tags: [], assigned_to_id: null })
    const after = version(2, {
      name: 'Release 4.2 full regression', objective: 'Card payments', status: 'in_progress', tags: ['payments', 'smoke'],
      assigned_to_id: 'u-1', assigned_to_name: 'Tess Tester',
    })
    expect(diffPlanFields(before, after).map((c) => [c.label, c.before, c.after])).toEqual([
      ['Name', 'Release 4.2 regression', 'Release 4.2 full regression'],
      ['Objective', '—', 'Card payments'],
      ['Status', 'Draft', 'In progress'],
      ['Owner', '—', 'Tess Tester'],
      ['Tags', '—', 'payments, smoke'],
    ])
  })

  it('null, an empty string and a missing value are the same nothing', () => {
    expect(diffPlanFields(version(1, { description: null }), version(2, { description: '' }))).toEqual([])
    expect(diffPlanFields(version(1), version(2, { tags: [] }))).toEqual([])
  })

  it('an owner whose account is gone is said so, never shown as an id', () => {
    const [change] = diffPlanFields(version(1, { assigned_to_id: 'u-9', assigned_to_name: null }), version(2))
    expect([change.before, change.after]).toEqual(['a removed user', '—'])
  })

  it('a long description is shown on its own lines; a short one inline', () => {
    const long = 'x'.repeat(61)
    expect(diffPlanFields(version(1, { description: 'short' }), version(2, { description: long }))[0].long).toBe(true)
    expect(diffPlanFields(version(1, { description: 'short' }), version(2, { description: 'other' }))[0].long).toBe(false)
    expect(diffPlanFields(version(1, { name: long }), version(2))[0].long).toBe(false)
  })
})

describe('labels', () => {
  it('a change type in words; an unknown one as sent, without underscores', () => {
    expect(['created', 'updated', 'items_added', 'items_removed', 'repinned', 'restored', 'baseline'].map(planChangeLabel)).toEqual([
      'created', 'edited', 'test cases added', 'test cases removed', 'updated to latest', 'restored', 'history began',
    ])
    expect(planChangeLabel('signed_off')).toBe('signed off')
  })

  it('changed_fields in reading order, an unknown name kept', () => {
    expect(planFieldLabels(['tags', 'name', 'risk'])).toEqual(['Name', 'Tags', 'risk'])
    expect(planFieldLabels(null)).toEqual([])
  })
})

describe('itemChangeLines', () => {
  it('says what was added, removed, moved and reordered, naming the cases', () => {
    const lines = itemChangeLines({
      added: { count: 2, items: [{ test_case_id: 'a', test_case_title: 'Log in', pinned_case_version: 1 }, { test_case_id: 'b', test_case_title: null }] },
      removed: { count: 1, items: [{ test_case_id: 'c', test_case_title: 'Void a payment', pinned_case_version: null }] },
      repinned: { count: 2, items: [
        { test_case_id: 'd', test_case_title: 'Refund', from_version: 1, to_version: 3 },
        { test_case_id: 'e', test_case_title: 'Old item', from_version: null, to_version: 2 },
      ] },
      reordered: 3,
    })
    expect(lines.map((line) => [line.label, line.entries])).toEqual([
      ['Added 2 test cases', ['Log in (v1)', 'Deleted test case']],
      ['Removed 1 test case', ['Void a payment']],
      ['Moved 2 test cases to another case version', ['Refund: v1 → v3', 'Old item: not pinned → v2']],
      ['Reordered 3 test cases', []],
    ])
  })

  it('counts what the server did not name', () => {
    const [line] = itemChangeLines({ added: { count: 450, items: [{ test_case_id: 'a', test_case_title: 'Log in', pinned_case_version: 1 }] } })
    expect([line.label, line.more]).toEqual(['Added 450 test cases', 449])
  })

  it('nothing for a version that changed no item', () => {
    expect(itemChangeLines(null)).toEqual([])
    expect(itemChangeLines({ added: null, reordered: 0 })).toEqual([])
  })
})

describe('restore', () => {
  const detail: TestPlanVersionDetail = {
    ...version(2),
    items: [
      { test_case_id: 'refund', test_case_title: 'Refund', pinned_case_version: 1, case_version: 3, order_index: 0 },
      { test_case_id: 'login', test_case_title: 'Log in', pinned_case_version: 1, case_version: 1, order_index: 1 },
      { test_case_id: 'gone', test_case_title: null, pinned_case_version: 1, case_version: null, order_index: 2 },
    ],
  }
  const current = [
    item('refund', { pinned_case_version: 3 }),
    item('void', { test_case_title: 'Void a payment', execution_status: 'failed' }),
    item('chargeback', { test_case_title: 'Chargeback' }),
  ]

  it('counts what comes back, what goes (and whether it has a result), what is re-pinned and what is gone', () => {
    expect(restorePreview(detail, current)).toEqual({
      toAdd: 1,
      toRemove: [{ title: 'Void a payment', hasResult: true }, { title: 'Chargeback', hasResult: false }],
      toRepin: 1,
      gone: 1,
    })
  })

  it('says it before it is done, naming the removed cases and the results that go with them', () => {
    expect(restoreSentences(restorePreview(detail, current), 2, 'in_progress')).toEqual([
      "Restore v2 as a new version? The plan's name, description, objective, planned dates, owner and tags go back to v2; its status stays In progress.",
      '1 test case is added, 2 test cases are removed (Void a payment, Chargeback) and 1 test case goes back to the case version pinned in v2.',
      'One removed test case has a recorded result, which is deleted with it.',
      '1 test case of v2 is no longer in the project and is left out.',
    ])
  })

  it('with test plan runs on, a removed test case\'s result stays in its run', () => {
    expect(restoreSentences(restorePreview(detail, current), 2, 'in_progress', true)[2]).toBe('One removed test case has a recorded result, which stays in its run.')
  })

  it('the same items: says they stay; more than five removed: names five and counts the rest', () => {
    const same = restorePreview({ ...detail, items: detail.items.slice(0, 1) }, [item('refund', { pinned_case_version: 1 })])
    expect(restoreSentences(same, 2, 'draft')[1]).toBe('Its test cases stay as they are.')
    const many = restorePreview({ ...detail, items: [] }, Array.from({ length: 7 }, (_, i) => item(`c${i}`, { execution_status: 'passed' })))
    const sentences = restoreSentences(many, 1, 'draft')
    expect(sentences[1]).toBe('7 test cases are removed (Case c0, Case c1, Case c2, Case c3, Case c4 and 2 more).')
    expect(sentences[2]).toBe('7 removed test cases have a recorded result, which is deleted with them.')
  })

  it('a case that is gone but still held by the plan is not counted as left out', () => {
    expect(restorePreview(detail, [item('gone', { test_case_title: null })]).gone).toBe(0)
  })

  it('the toast names the versions and what was left out', () => {
    expect(restoredToast(2, 8, 0)).toBe('Restored v2 as v8')
    // a cut list says which versions it leaves out; a whole one says nothing
    expect(olderVersionsNote([])).toBeNull()
    expect(olderVersionsNote([{ version: 3 }, { version: 2 }, { version: 1 }])).toBeNull()
    expect(olderVersionsNote([{ version: 3 }, { version: 2 }])).toBe('The newest 2 versions are listed. v1 is not.')
    expect(olderVersionsNote([{ version: 102 }])).toBe('The newest 1 version is listed. v1 to v101 are not.')
    expect(olderVersionsNote(Array.from({ length: 100 }, (_, i) => ({ version: 137 - i }))))
      .toBe('The newest 100 versions are listed. v1 to v37 are not.')
    expect(restoredToast(2, 8, 1)).toBe('Restored v2 as v8. 1 test case no longer in the project was left out.')
    expect(restoredToast(2, 8, 0, true))
      .toBe("Restored v2 as v8. The owner was not changed: v2's owner can no longer be assigned this plan.")
    expect(restoredToast(2, 8, 3, true)).toBe(
      "Restored v2 as v8. 3 test cases no longer in the project were left out. The owner was not changed: v2's owner can no longer be assigned this plan.",
    )
  })
})

describe('itemsBehind', () => {
  it('a pinned item whose case moved on; never an unpinned one, nor one whose case version is unknown', () => {
    const behind = itemsBehind([
      item('a', { pinned_case_version: 1, case_version: 3 }),
      item('b', { pinned_case_version: 2, case_version: 2 }),
      item('c', { pinned_case_version: null, case_version: 5 }),
      item('d', { pinned_case_version: 1, case_version: null }),
    ])
    expect(behind.map((i) => i.test_case_id)).toEqual(['a'])
  })
})
