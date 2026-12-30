/** TM-4 A1 / A2: the Audit tab's filters, what an entry says changed and opens, and the export copy. */
import { describe, expect, it } from 'vitest'
import type { CaseExportJob } from '@/services/caseExportJobService'
import type { AuditLogEntry } from '@/types/test-management'
import {
  AUDIT_ACTION_OPTIONS,
  AUDIT_MAX_ACTIONS,
  EMPTY_AUDIT_FILTERS,
  auditChanges,
  auditCredential,
  auditLink,
  auditQuery,
  auditSummary,
  auditTransition,
  auditValue,
  auditWord,
  checkpointLine,
  exportedLine,
  hasAuditFilters,
  jobManifest,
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

  it('says the same of a file that was written in the background', () => {
    const job = { row_count: 61210, manifest: { sha256: 'ab12', seal: { seq: 17, hash: 'cd34' } } } as CaseExportJob
    expect(jobManifest(job)).toEqual({ rows: 61210, sha256: 'ab12', sealSeq: '17', sealHash: 'cd34' })
    expect(checkpointLine(jobManifest({ ...job, manifest: { sha256: 'ab12', seal: null } }))).toBe('No signed checkpoint covers the audit table yet.')
  })
})

describe('an entry opened', () => {
  const ENTRY: AuditLogEntry = {
    id: 'a-1', entity_type: 'test_case', entity_id: 'c-1', project_id: 'p-1', action: 'updated', created_at: '2026-12-24T10:00:00Z',
  }

  it.each<[AuditLogEntry['link_kind'], string, string, boolean]>([
    ['case', 'c-1', 'tab=cases&case=c-1', false],
    ['plan', 'pl-1', 'tab=plans&plan=pl-1', false],
    ['run', 'r-1', 'tab=plans&planRun=r-1', false],
    ['suite', 'Checkout & pay', 'tab=suites&suite=Checkout%20%26%20pay', false],
    ['requirement', 'pay-1', 'tab=requirements&req=pay-1', true],
    ['shared_steps', 's-1', 'tab=shared-steps&shared=s-1', true],
    ['baseline', 'b-1', 'tab=baselines&baseline=b-1', true],
    ['folder', 'f-1', 'tab=cases&folder=f-1', true],
    ['strategy', 'st-1', 'tab=strategy', true],
  ])('a %s opens its own tab', (kind, id, query, oneProject) => {
    const entry = { ...ENTRY, link_kind: kind, link_id: id }
    expect(auditLink(entry, 'p-1')).toBe(`/test-management?${query}`)
    // Some tabs show one project only: with All Projects chosen the link would open an empty tab.
    expect(auditLink(entry, null)).toBe(oneProject ? null : `/test-management?${query}`)
  })

  it('has no link without a target', () => {
    expect(auditLink(ENTRY, 'p-1')).toBeNull()
    expect(auditLink({ ...ENTRY, link_kind: 'case', link_id: null }, 'p-1')).toBeNull()
    expect(auditLink({ ...ENTRY, link_kind: 'later' as never, link_id: 'x' }, 'p-1')).toBeNull()
  })

  it('reads a value as a person does', () => {
    expect([null, '', [], 0, true, false].map(auditValue)).toEqual(['(empty)', '(empty)', '(empty)', '0', 'Yes', 'No'])
    expect(auditValue(['smoke', 'pay'])).toBe('smoke, pay')
    expect(auditValue([{ action: 'Open' }])).toBe('[\n  {\n    "action": "Open"\n  }\n]')
  })

  it('lists the fields that differ, also one that only one side keeps', () => {
    expect(auditChanges({ ...ENTRY, old_values: { title: 'a', priority: 'high' }, new_values: { title: 'b', priority: 'high', tags: ['x'] } })).toEqual([
      { key: 'title', label: 'Title', before: 'a', after: 'b', long: false },
      { key: 'tags', label: 'Tags', before: undefined, after: 'x', long: false },
    ])
    expect(auditChanges({ ...ENTRY, old_values: { objective: 'x'.repeat(61) } })).toMatchObject([{ before: 'x'.repeat(61), after: undefined, long: true }])
    expect(auditChanges(ENTRY)).toEqual([])
  })

  it('words the change of status and the sign-in, and nothing where the entry does not say', () => {
    expect(auditTransition({ ...ENTRY, transition_from: 'review_requested', transition_to: 'active' })).toBe('Review requested to Active')
    expect(auditTransition({ ...ENTRY, transition_to: 'draft' })).toBe('Draft')
    expect(auditTransition({ ...ENTRY, transition_from: 'draft', transition_to: 'draft' })).toBeNull()
    expect([auditCredential('api_key'), auditCredential('session'), auditCredential(null)]).toEqual(['An API key', 'A signed-in session', null])
  })

  it('says in a row why, else what was noted, else which fields changed', () => {
    const values = { old_values: { title: 'A', is_automated: false }, new_values: { title: 'B', is_automated: false, feature_area: 'SSO' } }
    expect(auditSummary({ ...ENTRY, ...values, reason: 'Asked for', details: 'Edited' })).toBe('Asked for')
    expect(auditSummary({ ...ENTRY, ...values, reason: '', details: 'Edited' })).toBe('Edited')
    expect(auditSummary({ ...ENTRY, ...values, reason: null, details: undefined })).toBe('Changed fields: title, feature area')
    expect(auditSummary({ ...ENTRY, reason: null, details: undefined, old_values: { title: 'A' }, new_values: { title: 'A' } })).toBe('No change details recorded')
  })
})
