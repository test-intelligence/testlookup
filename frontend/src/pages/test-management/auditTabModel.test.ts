/** TM-4 A1 / A2: the Audit tab's filters and export copy. */
import { describe, expect, it } from 'vitest'
import {
  AUDIT_ACTION_OPTIONS,
  AUDIT_MAX_ACTIONS,
  EMPTY_AUDIT_FILTERS,
  auditQuery,
  auditWord,
  checkpointLine,
  exportedLine,
  hasAuditFilters,
  rangeIsInvalid,
} from './auditTabModel'

describe('auditTabModel', () => {
  it('words a stored value for the page', () => {
    expect(auditWord('request_review')).toBe('Request review')
    expect(auditWord('test_plan_item')).toBe('Test plan item')
    expect(auditWord('created')).toBe('Created')
    expect(AUDIT_ACTION_OPTIONS.find((option) => option.value === 'ai_generated')?.label).toBe('Ai generated')
    expect(new Set(AUDIT_ACTION_OPTIONS.map((option) => option.value)).size).toBe(AUDIT_ACTION_OPTIONS.length)
    expect(AUDIT_MAX_ACTIONS).toBe(20)
  })

  it('sends only the filters that are set', () => {
    expect(auditQuery(EMPTY_AUDIT_FILTERS)).toEqual({})
    expect(hasAuditFilters(EMPTY_AUDIT_FILTERS)).toBe(false)
    const state = { ...EMPTY_AUDIT_FILTERS, entityType: 'test_case', actions: ['created', 'updated'], actorId: 'user-1' }
    expect(auditQuery(state)).toEqual({ entity_type: 'test_case', action: ['created', 'updated'], actor_id: 'user-1' })
    expect(hasAuditFilters(state)).toBe(true)
    expect(hasAuditFilters({ ...EMPTY_AUDIT_FILTERS, toDate: '2026-12-24' })).toBe(true)
  })

  it('reads both days as whole local days: From inclusive, To including its own day', () => {
    const query = auditQuery({ ...EMPTY_AUDIT_FILTERS, fromDate: '2026-12-01', toDate: '2026-12-24' })
    expect(query.from).toBe(new Date(2026, 11, 1).toISOString())
    // The API's `to` is exclusive: the start of the 25th keeps every entry of the 24th.
    expect(query.to).toBe(new Date(2026, 11, 25).toISOString())
    // One day chosen twice is that whole day, and it crosses a month end correctly.
    const oneDay = auditQuery({ ...EMPTY_AUDIT_FILTERS, fromDate: '2026-12-31', toDate: '2026-12-31' })
    expect(oneDay).toEqual({ from: new Date(2026, 11, 31).toISOString(), to: new Date(2027, 0, 1).toISOString() })
    expect(new Date(oneDay.to as string).getTime()).toBeGreaterThan(new Date(oneDay.from as string).getTime())
    // Text a date input would not write is no bound.
    expect(auditQuery({ ...EMPTY_AUDIT_FILTERS, fromDate: 'yesterday' })).toEqual({})
  })

  it('knows a range the server would refuse', () => {
    expect(rangeIsInvalid({ ...EMPTY_AUDIT_FILTERS, fromDate: '2026-12-25', toDate: '2026-12-24' })).toBe(true)
    expect(rangeIsInvalid({ ...EMPTY_AUDIT_FILTERS, fromDate: '2026-12-24', toDate: '2026-12-24' })).toBe(false)
    expect(rangeIsInvalid({ ...EMPTY_AUDIT_FILTERS, fromDate: '2026-12-25' })).toBe(false)
  })

  it('states what the export wrote, and never invents what it could not read', () => {
    const full = { rows: 1204, sha256: 'ab12', sealSeq: '17', sealHash: 'cd34' }
    expect(exportedLine(full, 'test-management-audit.csv')).toBe('1,204 entries exported to test-management-audit.csv.')
    expect(exportedLine({ ...full, rows: 1 }, 'a.json')).toBe('1 entry exported to a.json.')
    expect(exportedLine({ ...full, rows: 0 }, 'a.json')).toBe('0 entries exported to a.json.')
    expect(checkpointLine(full)).toBe('Newest signed checkpoint: 17 (cd34)')
    expect(checkpointLine({ ...full, sealSeq: null, sealHash: null })).toBe('No signed checkpoint covers the audit table yet.')
    const unread = { rows: null, sha256: null, sealSeq: null, sealHash: null }
    expect(exportedLine(unread, 'a.csv')).toBe('The audit trail was exported to a.csv.')
    // No digest was readable, so "no checkpoint" would be a guess: say nothing.
    expect(checkpointLine(unread)).toBeNull()
  })
})
