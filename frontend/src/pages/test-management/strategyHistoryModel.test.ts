/** TM-3 V2: what a strategy's header and its History say. */
import { describe, expect, it } from 'vitest'
import type { TestStrategy, TestStrategyVersion } from '@/types/test-management'
import {
  STRATEGY_FIELDS, approvalLine, diffStrategyVersions, entryText, strategyChangeLabel, strategyDocument, strategyFieldLabels,
} from './strategyHistoryModel'

const version = (n: number, over: Partial<TestStrategyVersion> = {}): TestStrategyVersion => ({
  id: `sv-${n}`, strategy_id: 's-1', version: n, name: 'Checkout strategy', version_label: '1.0', status: 'draft',
  objective: 'Ship checkout safely', scope: null, exit_criteria: ['No open critical defect'],
  change_type: 'updated', changed_fields: [], created_at: '2026-12-01T10:00:00Z', ...over,
})
const strategy = (over: Partial<TestStrategy> = {}): TestStrategy => ({
  id: 's-1', project_id: 'p-1', name: 'Checkout strategy', version_label: '1.0', status: 'draft', ai_generated: false,
  created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-01T10:00:00Z', version: 4, approved_version: null, ...over,
})

describe('diffStrategyVersions', () => {
  it('nothing differs → no change; null, "" and [] are the same nothing', () => {
    expect(diffStrategyVersions(version(1), version(2))).toEqual([])
    expect(diffStrategyVersions(version(1, { scope: null, environments: null }), version(2, { scope: '', environments: [] }))).toEqual([])
  })

  it('texts before → after, in reading order', () => {
    expect(diffStrategyVersions(version(1), version(2, { scope: 'Web checkout', status: 'approved', version_label: '' }))).toEqual([
      { key: 'version_label', label: 'Label', before: '1.0', after: '—', long: false },
      { key: 'status', label: 'Status', before: 'Draft', after: 'Approved', long: false },
      { key: 'scope', label: 'In scope', before: '—', after: 'Web checkout', long: true },
    ])
  })

  it('a list names only the entries that one side has', () => {
    const [change] = diffStrategyVersions(
      version(1, { exit_criteria: ['A', 'B'] }), version(2, { exit_criteria: ['B', 'C'] }),
    )
    expect(change).toEqual({ key: 'exit_criteria', label: 'Exit criteria', added: ['C'], removed: ['A'] })
  })

  it('a repeated entry that was dropped is not lost, and a new order is a change with no entries', () => {
    expect(diffStrategyVersions(version(1, { exit_criteria: ['A', 'A'] }), version(2, { exit_criteria: ['A'] })))
      .toEqual([{ key: 'exit_criteria', label: 'Exit criteria', added: [], removed: ['A'] }])
    expect(diffStrategyVersions(version(1, { exit_criteria: ['A', 'B'] }), version(2, { exit_criteria: ['B', 'A'] })))
      .toEqual([{ key: 'exit_criteria', label: 'Exit criteria', added: [], removed: [] }])
  })

  it('every field a version stores is compared', () => {
    const lists = ['test_types', 'risk_assessment', 'entry_criteria', 'exit_criteria', 'environments']
    for (const { key } of STRATEGY_FIELDS) {
      const value = lists.includes(key) ? ['something new'] : 'something new'
      expect(diffStrategyVersions(version(1), version(2, { [key]: value })).map((c) => c.key)).toEqual([key])
    }
    expect(STRATEGY_FIELDS).toHaveLength(14)
  })
})

describe('entryText', () => {
  it.each([
    ['exit_criteria', 'No open critical defect', 'No open critical defect'],
    ['risk_assessment', { risk: 'Payment outage', likelihood: 'low', impact: 'high', mitigation: 'Sandbox' }, 'Payment outage · likelihood low · impact high · mitigation: Sandbox'],
    ['test_types', { type: 'api', priority: 'high', tools: ['pytest', 'k6'], coverage_target_pct: 0 }, 'api · high priority · pytest, k6 · coverage target 0%'],
    ['environments', { name: 'Staging', type: 'staging', purpose: 'Release checks' }, 'Staging · staging · Release checks'],
    ['environments', { host: 'x' }, '{"host":"x"}'],
    ['exit_criteria', null, ''],
  ])('%s %j', (key, entry, text) => {
    expect(entryText(key, entry)).toBe(text)
  })
})

describe('the words', () => {
  it('names a change, and shows a kind it does not know as sent', () => {
    expect(strategyChangeLabel('approved')).toBe('approved')
    expect(strategyChangeLabel('baseline')).toBe('history began')
    expect(strategyChangeLabel('signed_off')).toBe('signed off')
    expect(strategyFieldLabels(['scope', 'name', 'later_field'])).toEqual(['Name', 'In scope', 'later_field'])
    expect(strategyFieldLabels(null)).toEqual([])
  })

  it('the document leaves out empty parts, the status and the label', () => {
    expect(strategyDocument(version(1)).map((part) => part.label)).toEqual(['Name', 'Objective', 'Exit criteria'])
  })
})

describe('approvalLine', () => {
  it('nobody approved it: no line', () => {
    expect(approvalLine(strategy())).toBeNull()
  })

  it('names the version, the person and the day', () => {
    const line = approvalLine(strategy({ approved_version: 3, approved_by_name: 'Lena Lead', approved_at: '2026-12-20T10:00:00Z' }))
    expect(line?.text).toMatch(/^Version 3 approved by Lena Lead on .*2026/)
    expect(line?.changedSince).toBeNull()
  })

  it('a text that moved on says so; an approver whose account is gone has no name', () => {
    const line = approvalLine(strategy({ approved_version: 3, approved_by_name: null, changed_since_approval: true }))
    expect(line).toEqual({ text: 'Version 3 approved by a removed user', changedSince: 'The text has changed since' })
  })

  it('imported from a project archive: who and when, and no version', () => {
    const line = approvalLine(strategy({ approved_by_name: 'Lena Lead', approved_at: '2026-12-20T10:00:00Z' }))
    expect(line?.text).toMatch(/^Approved by Lena Lead on .*2026; which version was not recorded$/)
  })

  it('approved before approvals were recorded', () => {
    expect(approvalLine(strategy({ status: 'approved' }))?.text).toBe('Approved; who approved it and when was not recorded')
  })
})
