import { describe, expect, it } from 'vitest'
import {
  INITIAL_SOURCE, NOTHING_TO_FREEZE, count, previewLine, sinceThen, sourceOf, sourceText, toFieldChanges, versionsText,
} from './baselinesModel'

describe('what the form asks the server to freeze', () => {
  it('sends the filters that are chosen, and only those', () => {
    expect(sourceOf(INITIAL_SOURCE)).toEqual({ kind: 'filter', status: ['approved', 'active'] })
    expect(sourceOf({ ...INITIAL_SOURCE, statuses: [], priorities: ['high'], types: ['api'], automation: 'automated' }))
      .toEqual({ kind: 'filter', priority: ['high'], test_type: ['api'], automation: 'automated' })
    expect(sourceOf({ ...INITIAL_SOURCE, statuses: [], customFields: ['browser:Chrome', 'browser:Safari'] }))
      .toEqual({ kind: 'filter', custom_field: ['browser:Chrome', 'browser:Safari'] })
  })
  it('waits for the suite, and keeps the filters with it', () => {
    expect(sourceOf({ ...INITIAL_SOURCE, kind: 'suite' })).toBeNull()
    expect(sourceOf({ ...INITIAL_SOURCE, kind: 'suite', suite: 'Checkout' }))
      .toEqual({ kind: 'suite', suite_name: 'Checkout', status: ['approved', 'active'] })
  })
  it('sends a plan alone: the plan already says which cases, so no filter goes with it', () => {
    expect(sourceOf({ ...INITIAL_SOURCE, kind: 'plan' })).toBeNull()
    expect(sourceOf({ ...INITIAL_SOURCE, kind: 'plan', planId: 'pl-1', suite: 'Checkout', customFields: ['browser:Chrome'] })).toEqual({ kind: 'plan', plan_id: 'pl-1' })
  })
})

describe('the words', () => {
  it('counts one and many', () => {
    expect(count(1, 'test case')).toBe('1 test case')
    expect(count(1200, 'test case')).toBe('1,200 test cases')
    expect(previewLine({ count: 1, by_status: { approved: 1 }, source_label: '' })).toBe('1 test case will be frozen: 1 approved.')
    expect(previewLine({ count: 5, by_status: { active: 1, in_review: 1, approved: 3 }, source_label: '' }))
      .toBe('5 test cases will be frozen: 3 approved, 1 active, 1 in review.')
    expect(previewLine({ count: 0, by_status: {}, source_label: '' })).toBe(NOTHING_TO_FREEZE)
  })
  it('names what a baseline was taken from', () => {
    expect(sourceText({ source_kind: 'plan', source_label: 'Sprint 12', source_plan_version: 4 })).toBe('Plan Sprint 12 (v4)')
    expect(sourceText({ source_kind: 'suite', source_label: 'Checkout' })).toBe('Suite Checkout')
    expect(sourceText({ source_kind: 'filter', source_label: 'Status: approved' })).toBe('Status: approved')
  })
  it('says what became of a frozen case', () => {
    expect(sinceThen({ state: 'unchanged', case_version: 2, current_version: 2 })).toBe('Unchanged')
    expect(sinceThen({ state: 'changed', case_version: 2, current_version: 5 })).toBe('v5 now')
    expect(sinceThen({ state: 'retired', case_version: 2, current_version: 3, current_status: 'deprecated' })).toBe('Deprecated, v3 now')
    expect(sinceThen({ state: 'retired', case_version: 2, current_version: 2, current_status: 'archived' })).toBe('Archived')
    expect(sinceThen({ state: 'missing', case_version: 2 })).toBe('No longer in the project')
  })
  it('names both versions only when they differ', () => {
    expect(versionsText({ from_version: 1, to_version: 3 })).toBe('v1 → v3')
    expect(versionsText({ from_version: 2, to_version: 2 })).toBe('v2')
    expect(versionsText({ to_version: 4 })).toBe('v4')
    expect(versionsText({ from_version: 1, to_version: null })).toBe('v1')
  })
})

describe("the server's difference as the History tab's rows", () => {
  it('writes values as the History tab does', () => {
    const [status, owner, minutes, tags, automated, objective] = toFieldChanges([
      { field: 'status', label: 'Status', before: 'in_review', after: 'approved' },
      { field: 'assignee_id', label: 'Owner', before: null, after: '12345678-aaaa-4000-8000-000000000000' },
      { field: 'estimated_duration_minutes', label: 'Estimated time', before: 5, after: null },
      { field: 'tags', label: 'Tags', before: [], after: ['smoke', 'card'] },
      { field: 'is_automated', label: 'Automated', before: false, after: true },
      { field: 'objective', label: 'Objective', before: 'Short', after: 'x'.repeat(61) },
    ])
    expect(status).toMatchObject({ before: 'In review', after: 'Approved' })
    expect(status).not.toHaveProperty('long')
    expect(owner).toMatchObject({ before: 'Unassigned', after: 'user 12345678' })
    expect(minutes).toMatchObject({ before: '5 min', after: '—' })
    expect(tags).toMatchObject({ before: '—', after: 'smoke, card' })
    expect(automated).toMatchObject({ before: 'No', after: 'Yes' })
    expect(objective).toMatchObject({ long: true })
  })
  it('keeps steps, parameters and requirement links as rows of their own', () => {
    const [steps, parameters, links] = toFieldChanges([
      { field: 'steps', label: 'Steps', steps: [
        { position: 1, kind: 'changed', part: 'expected_result', before: 'Paid', after: 'Paid once' },
        { position: 2, kind: 'added', before: null, after: 'Open the receipt' },
      ] },
      { field: 'parameters', label: 'Parameters', parameters: [{ name: 'card', kind: 'removed', before: 'visa', after: null }] },
      { field: 'requirement_links', label: 'Requirements', requirement_links: [
        { requirement_key: 'SHOP-41', kind: 'added', before: null, after: 'verifies' },
      ] },
    ])
    expect(steps.steps).toEqual([
      { position: 1, kind: 'changed', part: 'expected', before: 'Paid', after: 'Paid once' },
      { position: 2, kind: 'added', before: '—', after: 'Open the receipt' },
    ])
    expect(parameters.parameters).toEqual([{ name: 'card', kind: 'removed', before: 'visa', after: '—' }])
    expect(links.requirements).toEqual([{ requirement: 'SHOP-41', kind: 'added', before: undefined, after: 'verifies' }])
  })
  it("shows the project's own fields by name, with their values", () => {
    const [fields] = toFieldChanges([{ field: 'custom_fields', label: 'Custom fields', custom_fields: [
      { key: 'browser', name: 'Web browser', before: 'Chrome', after: 'Safari' },
      { key: 'risk', name: 'Risk', before: null, after: '3' },
    ] }])
    expect(fields.customFields).toEqual([
      { key: 'browser', name: 'Web browser', before: 'Chrome', after: 'Safari' }, { key: 'risk', name: 'Risk', before: '—', after: '3' },
    ])
  })
})
