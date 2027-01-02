/** W13 TCL-04: the Import section's copy and helpers. */
import { describe, expect, it } from 'vitest'
import {
  IMPORT_TEMPLATE_HEADERS,
  OUTCOME_TONE,
  UTF8_BOM,
  applyLabel,
  changedFieldsLine,
  countedAs,
  duplicateTarget,
  filterRows,
  headerReportLines,
  isToolExport,
  IMPORT_ACCEPT,
  isArchive,
  isFeatureFile,
  numberedByLine,
  sourceLine,
  importToast,
  outcomeChips,
  outcomeLabel,
  resultLine,
  serverSentence,
  summaryLine,
  templateCsv,
} from './importCasesModel'

describe('importCasesModel', () => {
  it('words the dry-run summary with both plural forms', () => {
    expect(summaryLine({ rows: 20, create: 17, duplicate: 0, invalid: 3 })).toBe('20 rows: 17 to create · 0 duplicates · 3 invalid')
    expect(summaryLine({ rows: 1, create: 0, duplicate: 1, invalid: 0 })).toBe('1 row: 0 to create · 1 duplicate · 0 invalid')
    expect(summaryLine({ rows: 2000, create: 2000, duplicate: 0, invalid: 0 })).toBe('2,000 rows: 2,000 to create · 0 duplicates · 0 invalid')
  })

  it('words the result line, the toast and the apply button', () => {
    expect(resultLine({ rows: 20, create: 17, duplicate: 0, invalid: 3, created: 17 })).toBe('17 cases imported as Draft. 3 rows were not imported.')
    expect(resultLine({ rows: 2, create: 2, duplicate: 0, invalid: 0, created: 1 })).toBe('1 case imported as Draft. 1 row was not imported.')
    expect(resultLine({ rows: 3, create: 3, duplicate: 0, invalid: 0, created: 3 })).toBe('3 cases imported as Draft.')
    expect(resultLine({ rows: 3, create: 3, duplicate: 0, invalid: 0, created: 3 }, 'create', true)).toBe('3 cases imported.')
    expect(importToast(17)).toBe('17 test cases imported')
    expect(importToast(1)).toBe('1 test case imported')
    expect(applyLabel(17)).toBe('Import 17 cases')
    expect(applyLabel(1)).toBe('Import 1 case')
  })

  it('labels outcomes and builds the chips in order with counts', () => {
    expect(['create', 'duplicate', 'invalid', 'created', 'other'].map(outcomeLabel)).toEqual(['Create', 'Duplicate', 'Invalid', 'Created', 'other'])
    const rows = [
      { row: 2, outcome: 'create' }, { row: 3, outcome: 'invalid' }, { row: 4, outcome: 'create' },
    ]
    expect(outcomeChips(rows, false)).toEqual([
      { id: 'all', label: 'All', count: 3 }, { id: 'create', label: 'Create', count: 2 },
      { id: 'duplicate', label: 'Duplicate', count: 0 }, { id: 'invalid', label: 'Invalid', count: 1 },
    ])
    expect(outcomeChips(rows, true).map((chip) => chip.id)).toEqual(['all', 'created', 'duplicate', 'invalid'])
    expect(filterRows(rows, 'invalid').map((r) => r.row)).toEqual([3])
    expect(filterRows(rows, 'all')).toHaveLength(3)
  })

  it('reports ignored and unknown headers, and names a duplicate target', () => {
    expect(headerReportLines({ recognised: ['Title'], ignored: ['Status', 'Version'], unknown: ['Owner'] })).toEqual({
      ignored: 'Ignored columns: Status, Version', unknown: 'Unknown columns: Owner',
    })
    expect(headerReportLines({ recognised: ['Title'], ignored: [], unknown: [] })).toEqual({ ignored: null, unknown: null })
    expect(duplicateTarget({ case_id: '1a2b3c4d-1111-2222-3333-444455556666', title: 'Login works' })).toBe('TC-1a2b3c Login works')
    expect(duplicateTarget({ row: 7 })).toBe('row 7')
    expect(duplicateTarget(null)).toBeNull()
  })

  it('counts scenarios and names lines for a feature file', () => {
    expect(summaryLine({ rows: 1, create: 1, duplicate: 0, invalid: 0 }, 'create', 'gherkin')).toBe('1 scenario: 1 to create · 0 duplicates · 0 invalid')
    const counts = { rows: 6, create: 1, created: 1, updated: 0, unchanged: 2, duplicate: 3, invalid: 0 }
    expect(resultLine(counts, 'upsert', false, 'gherkin')).toBe('1 case imported as Draft. 0 cases updated. 2 scenarios had no changes. 3 scenarios were not applied.')
    expect(resultLine(counts, 'create', false, 'gherkin')).toBe('1 case imported as Draft. 5 scenarios were not imported.')
    expect(headerReportLines({ recognised: ['Feature'], ignored: ['Comments'], unknown: [] }, 'gherkin')).toEqual({ ignored: 'Not imported: Comments', unknown: null })
    expect(duplicateTarget({ row: 7 }, 'gherkin')).toBe('line 7')
    expect([isFeatureFile('a.Feature'), isFeatureFile('feature.csv'), isFeatureFile(undefined)]).toEqual([true, false, false])
  })

  it('counts rows and names files for several feature files', () => {
    expect(IMPORT_ACCEPT).toBe('.csv,.xlsx,.xml,.feature,.zip')
    expect([isArchive('Features.ZIP'), isArchive('a.feature'), isArchive(undefined)]).toEqual([true, false, false])
    expect(isFeatureFile('features.zip')).toBe(true)
    // A row of an archive can be a whole file that was not read: the counts are of rows.
    expect([countedAs('gherkin', 'features.zip'), countedAs('gherkin', 'a.feature'), countedAs('csv', 'a.csv')]).toEqual([undefined, 'gherkin', 'csv'])
    expect([numberedByLine('gherkin'), numberedByLine('gherkin', true), numberedByLine('csv')]).toEqual([true, false, false])
    expect(duplicateTarget({ row: 7 }, 'gherkin', true)).toBe('row 7')
    expect(sourceLine({ source_file: 'shop/pay.feature', source_line: 12 })).toBe('shop/pay.feature, line 12')
    expect(sourceLine({ source_file: 'broken.feature', source_line: null })).toBe('broken.feature')
    expect([sourceLine({}), sourceLine({ source_file: null, source_line: 4 })]).toEqual([null, null])
  })

  it('builds the template from the one header list (the server parity test reads it)', () => {
    expect(UTF8_BOM.charCodeAt(0)).toBe(0xfeff)
    expect(templateCsv()).toBe(`${UTF8_BOM}${IMPORT_TEMPLATE_HEADERS.join(',')}\r\n`)
    expect(IMPORT_TEMPLATE_HEADERS).toHaveLength(15)
    expect(IMPORT_TEMPLATE_HEADERS[0]).toBe('Title')
  })

  it('reads the server sentence of a failed write', () => {
    const err = (detail: unknown) => ({ response: { status: 422, data: { detail } } })
    expect(serverSentence(err('The file is larger than 5 MB.'), 'fallback')).toBe('The file is larger than 5 MB.')
    expect(serverSentence(err([{ loc: ['body'], msg: "The saved view's statuses is not valid.", type: 'saved_case_view' }]), 'fallback'))
      .toBe("The saved view's statuses is not valid.")
    expect(serverSentence(err([{ loc: ['body', 'x'], msg: 'Value error, Bad thing', type: 'value_error' }]), 'fallback')).toBe('Bad thing')
    expect(serverSentence(err({ message: 'Stale' }), 'fallback')).toBe('Stale')
    expect(serverSentence(new Error('network'), 'fallback')).toBe('fallback')
    expect(serverSentence(err([]), 'fallback')).toBe('fallback')
  })
  it("names what a TestRail export holds beside its columns, and its columns that were not imported (TM-1 I5)", () => {
    expect(headerReportLines({ recognised: ['Title'], ignored: ['Section descriptions'], unknown: ['Estimate', 'Field: Browsers'] }, 'xml')).toEqual({
      ignored: 'Not imported: Section descriptions', unknown: 'Columns not imported: Estimate, Field: Browsers',
    })
    expect(headerReportLines({ recognised: ['Title'], ignored: [], unknown: [] }, 'xml')).toEqual({ ignored: null, unknown: null })
    // Its rows are the export's cases, numbered in the order of the file: they are counted and named as rows.
    expect(summaryLine({ rows: 6, create: 6, duplicate: 0, invalid: 0 }, 'create', countedAs('xml', 'master.xml'))).toBe('6 rows: 6 to create · 0 duplicates · 0 invalid')
    expect(duplicateTarget({ row: 3 }, 'xml')).toBe('row 3')
    expect([isToolExport('Master.XML'), isToolExport('cases.xml.csv'), isToolExport('a.feature'), isToolExport(undefined)]).toEqual([true, false, false, false])
    // A workbook is a tool's export when its check named the tool (qTest); its name says nothing.
    expect([isToolExport('Test Cases.xlsx', 'qTest'), isToolExport('Test Cases.xlsx', null), isToolExport('Test Cases.xlsx', ''), isToolExport('Test Cases.xlsx')]).toEqual([true, false, false, false])
    expect(headerReportLines({ recognised: ['Name'], ignored: ['Status', 'Test Step Attachment'], unknown: ['Assigned To'] }, 'xlsx', 'qTest')).toEqual({
      ignored: 'Not imported: Status, Test Step Attachment', unknown: 'Columns not imported: Assigned To',
    })
    for (const none of [undefined, null, '']) {
      expect(headerReportLines({ recognised: ['Title'], ignored: ['Status'], unknown: ['Reviewer'] }, 'xlsx', none)).toEqual({
        ignored: 'Ignored columns: Status', unknown: 'Unknown columns: Reviewer',
      })
    }
    expect(sourceLine({ source_file: 'MD-2 Homepage, row 5', source_line: null })).toBe('MD-2 Homepage, row 5')
    expect(isFeatureFile('master.xml')).toBe(false)
  })

  describe('update mode (TM-1 I1)', () => {
    const summary = { rows: 20, create: 3, duplicate: 0, invalid: 2, created: 3, update: 12, unchanged: 2, conflict: 1, updated: 12 }

    it('adds the update outcomes to the summary only in upsert mode', () => {
      expect(summaryLine(summary, 'upsert')).toBe('20 rows: 3 to create · 12 to update · 2 unchanged · 1 conflict · 0 duplicates · 2 invalid')
      expect(summaryLine(summary)).toBe('20 rows: 3 to create · 0 duplicates · 2 invalid')
      expect(summaryLine({ rows: 1, create: 0, duplicate: 0, invalid: 0 }, 'upsert')).toBe('1 row: 0 to create · 0 to update · 0 unchanged · 0 conflicts · 0 duplicates · 0 invalid')
    })

    it('words the result: what was added, what was updated, what had no changes and what was not applied', () => {
      expect(resultLine(summary, 'upsert')).toBe('3 cases imported as Draft. 12 cases updated. 2 rows had no changes. 3 rows were not applied.')
      expect(resultLine({ rows: 1, create: 0, duplicate: 0, invalid: 0, created: 0, updated: 1 }, 'upsert')).toBe('0 cases imported as Draft. 1 case updated.')
      // An unchanged row is not a failure: it is never counted as "not applied".
      expect(resultLine({ rows: 2, create: 0, duplicate: 0, invalid: 0, created: 0, updated: 0, unchanged: 2 }, 'upsert')).toBe('0 cases imported as Draft. 0 cases updated. 2 rows had no changes.')
    })

    it('names the button and the toast by what will happen', () => {
      expect(applyLabel(3, 12)).toBe('Update 12 and add 3 cases')
      expect(applyLabel(0, 1)).toBe('Update 1 case')
      expect(applyLabel(1, 0)).toBe('Import 1 case')
      expect(importToast(3, 12)).toBe('3 test cases imported, 12 updated')
      expect(importToast(0, 1)).toBe('1 test case updated')
      expect(importToast(2)).toBe('2 test cases imported')
    })

    it('orders the chips with the update outcomes after the creates', () => {
      const rows = [{ row: 2, outcome: 'update' }, { row: 3, outcome: 'conflict' }, { row: 4, outcome: 'create' }]
      expect(outcomeChips(rows, false, 'upsert').map((chip) => `${chip.label} ${chip.count}`)).toEqual([
        'All 3', 'Create 1', 'Update 1', 'Unchanged 0', 'Conflict 1', 'Duplicate 0', 'Invalid 0',
      ])
      expect(outcomeChips(rows, true, 'upsert').map((chip) => chip.id)).toEqual(['all', 'created', 'updated', 'unchanged', 'conflict', 'duplicate', 'invalid'])
      expect(outcomeChips(rows, false).map((chip) => chip.id)).toEqual(['all', 'create', 'duplicate', 'invalid'])
      for (const outcome of ['update', 'unchanged', 'conflict', 'updated']) expect(outcomeLabel(outcome)).not.toBe(outcome)
      for (const outcome of ['update', 'conflict', 'updated']) expect(OUTCOME_TONE[outcome]).toContain('--ui-')
    })

    it('names changed fields as the page does, an unknown one as the API does', () => {
      expect(changedFieldsLine(['title', 'steps', 'feature_area', 'is_automated'])).toBe('Changes: Title, Steps, Feature area, Automated')
      expect(changedFieldsLine(['external_ref', 'owner', 'requirement_links', 'status'])).toBe('Changes: External ref, Owner, Requirements, Status')
      expect(changedFieldsLine(['custom_field'])).toBe('Changes: custom_field')
      expect(changedFieldsLine([])).toBeNull()
      expect(changedFieldsLine(undefined)).toBeNull()
    })
  })
})
