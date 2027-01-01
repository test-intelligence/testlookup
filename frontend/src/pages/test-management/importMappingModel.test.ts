/** TM-1 I4: the pure side of the mapping step: what each select offers and shows, and what is sent and saved. */
import { describe, expect, it } from 'vitest'
import type { ImportMapping, ImportMappingReport } from '@/types/test-library'
import {
  EMPTY_MAPPING, LEAVE_OUT, columnRows, headerKey, isEmptyMapping, mappedLines, mappingArgument, mappingFilters, needsMapping, readAsLines,
  readUnderAnotherName, refusedReport, sameMapping, savedMapping, valueRows, withColumn, withValue,
} from './importMappingModel'
import {
  FEATURE_TEXT, FEATURE_TEXT_UPSERT, ofTool, TESTRAIL_TEXT, TESTRAIL_TEXT_UPSERT, toolText, ZEPHYR_SCALE_TEXT, ZEPHYR_SCALE_TEXT_UPSERT,
} from './importCasesModel'

const column = (name: string, state: string, reads_as: string | null = null) => ({ name, state, reads_as })
const value = (name: string, text: string, reads_as: string | null, mapped = false, rows = 1) => ({ column: name, value: text, rows, mapped, reads_as })
const REPORT: ImportMappingReport = {
  columns: [column('Title', 'read', 'Title'), column('Summary', 'unknown'), column('priority', 'read', 'Priority'), column('Created By', 'ignored')],
  targets: ['Title', 'Type', 'Priority', 'Field: Browser'],
  values: [value('Priority', 'P1', 'high'), value('Priority', 'Must have', null), value('Type', 'E2E', 'e2e')],
}
const mapping = (columns: ImportMapping['columns'], values: ImportMapping['values'] = {}): ImportMapping => ({ columns, values })
const row = (draft: ImportMapping, name: string) => {
  const found = columnRows(REPORT, draft).find((one) => one.name === name)
  if (!found) throw new Error(`no row for ${name}`)
  return found
}
const labels = (options: { label: string }[]) => options.map((option) => option.label)

describe('columns', () => {
  it('a column with a TestLookup name is imported as it, or not at all', () => {
    expect(row(EMPTY_MAPPING, 'priority')).toMatchObject({ choice: '', attention: false })
    expect(labels(row(EMPTY_MAPPING, 'priority').options)).toEqual(['Priority', 'Not imported', 'Title', 'Type', 'Field: Browser'])
    expect(row(mapping({ Priority: null }), 'priority')).toMatchObject({ choice: LEAVE_OUT, attention: true })
  })

  it('an unknown column needs a choice, an export-only one does not', () => {
    expect(row(EMPTY_MAPPING, 'Summary')).toMatchObject({ choice: '', attention: true })
    expect(labels(row(EMPTY_MAPPING, 'Summary').options)).toEqual(['Not imported', 'Title', 'Type', 'Priority', 'Field: Browser'])
    expect(row(EMPTY_MAPPING, 'Created By').attention).toBe(false)
    // A saved mapping that leaves it out shows the one "Not imported", not two.
    const left = row(mapping({ summary: null }), 'Summary')
    expect(left.choice).toBe(LEAVE_OUT)
    expect(left.options.filter((option) => option.label === 'Not imported')).toEqual([{ value: LEAVE_OUT, label: 'Not imported' }])
  })

  it('a column whose name another column took is not imported, and can take it back', () => {
    const draft = withColumn(EMPTY_MAPPING, 'Summary', 'Title')
    expect(draft).toEqual(mapping({ Summary: 'Title' }))
    expect(row(draft, 'Summary').choice).toBe('Title')
    expect(row(draft, 'Title')).toMatchObject({ choice: '', attention: true })
    expect(labels(row(draft, 'Title').options)[0]).toBe('Not imported')
    expect(withColumn(draft, 'Title', 'Title')).toEqual(mapping({ Title: 'Title' }))
  })

  it('one column of the file fills a column: the last one chosen', () => {
    const draft = withColumn(mapping({ Summary: 'Type', priority: null }), 'Created By', 'Type')
    expect(draft).toEqual(mapping({ priority: null, 'Created By': 'Type' }))
    expect(withColumn(draft, 'PRIORITY', '')).toEqual(mapping({ 'Created By': 'Type' }))
    expect(withColumn(draft, 'Summary', LEAVE_OUT)).toEqual(mapping({ priority: null, 'Created By': 'Type', Summary: null }))
  })

  it('shows a repeated column once', () => {
    const twice = { ...REPORT, columns: [...REPORT.columns, column('title', 'unknown')] }
    expect(columnRows(twice, EMPTY_MAPPING).map((one) => one.name)).toEqual(['Title', 'Summary', 'priority', 'Created By'])
  })
})

describe('values', () => {
  it('offers what a word is read as first, and the others', () => {
    const [p1, must, e2e] = valueRows(REPORT, EMPTY_MAPPING)
    expect([p1.attention, must.attention, e2e.attention]).toEqual([false, true, false])
    expect(labels(p1.options)).toEqual(['High', 'Critical', 'Medium', 'Low'])
    expect(labels(must.options)).toEqual(['Choose a value', 'Critical', 'High', 'Medium', 'Low'])
    expect(labels(e2e.options).slice(0, 3)).toEqual(['E2e', 'Functional', 'Integration'])
  })

  it('keeps one entry for a word, and none without a choice', () => {
    const draft = withValue(EMPTY_MAPPING, 'Priority', 'Must have', 'high')
    expect(draft.values).toEqual({ Priority: { 'Must have': 'high' } })
    expect(valueRows(REPORT, draft)[1]).toMatchObject({ choice: 'high', attention: true })
    expect(withValue(draft, 'Priority', 'must  HAVE', 'low').values).toEqual({ Priority: { 'must  HAVE': 'low' } })
    expect(isEmptyMapping(withValue(draft, 'Priority', 'Must have', ''))).toBe(true)
  })

  it('shows a type of a saved mapping that is not a common one', () => {
    const [found] = valueRows({ ...REPORT, values: [value('Type', 'UI', 'visual', true)] }, mapping({}, { Type: { UI: 'visual' } }))
    expect(found.choice).toBe('visual')
    expect(labels(found.options)).toContain('Visual')
    expect(found.options[0].label).toBe('As written')
    // A mapped word stays in view after its choice was taken back, until the next check.
    expect(valueRows({ ...REPORT, values: [value('Priority', 'P1', 'high', true)] }, EMPTY_MAPPING)[0].attention).toBe(true)
  })
})

it('opens by itself for a file without titles, or with a word nobody knows', () => {
  expect(needsMapping(REPORT)).toBe(true)
  expect(needsMapping({ ...REPORT, values: [REPORT.values[0]] })).toBe(false)
  expect(needsMapping({ ...REPORT, columns: [column('Summary', 'unknown')], values: [] })).toBe(true)
  expect(needsMapping({ columns: [], targets: [], values: [] })).toBe(false)
})

it('says what was mapped, up to twelve names', () => {
  expect(mappedLines(REPORT)).toEqual([])
  expect(mappedLines(null)).toEqual([])
  expect(mappedLines({
    ...REPORT, columns: [column('Summary', 'mapped', 'Title'), column('Old', 'left_out')], values: [value('Priority', 'Must have', 'high', true)],
  })).toEqual(['Mapped columns: Summary as Title', 'Mapped values: Must have as High'])
  const many = Array.from({ length: 14 }, (_, n) => value('Type', `T${n}`, 'e2e', true))
  expect(mappedLines({ ...REPORT, values: many })[0]).toMatch(/T11 as E2e and 2 more$/)
})

it('compares mappings as the server does', () => {
  expect(headerKey('  Case   Name ')).toBe('case name')
  expect(sameMapping(mapping({ 'Case Name': 'Title', B: null }), mapping({ b: null, 'case  name': 'Title' }))).toBe(true)
  expect(sameMapping(mapping({ A: 'Title' }), mapping({ A: null }))).toBe(false)
  expect(sameMapping(mapping({}, { Type: { UI: 'e2e' } }), mapping({}, { Priority: { UI: 'e2e' } }))).toBe(false)
})

it('sends nothing for an empty mapping', () => {
  expect(mappingArgument(EMPTY_MAPPING)).toEqual([])
  expect(mappingArgument(mapping({ A: null }))).toEqual([mapping({ A: null })])
})

it('reads a saved mapping back, and drops what is malformed', () => {
  const kept = mapping({ A: 'Title', B: null }, { Priority: { Must: 'high' } })
  expect(savedMapping({ filters: mappingFilters(kept) })).toEqual(kept)
  expect(savedMapping({ filters: { columns: { A: 1, B: 'Title' }, values: { Priority: 'x', Type: { UI: 4 }, Other: { a: 'b' } } } })).toEqual(mapping({ B: 'Title' }))
  expect(savedMapping({ filters: { columns: ['Title'] } })).toEqual(EMPTY_MAPPING)
})

it('finds the columns in a refusal', () => {
  const refusal = (detail: unknown) => ({ response: { data: { detail } } })
  expect(refusedReport(refusal({ code: 'import_no_title_column', mapping_report: REPORT }))).toBe(REPORT)
  for (const none of [refusal('a sentence'), refusal({ code: 'x' }), refusal({ mapping_report: { columns: [] } }), null, new Error('x')]) {
    expect(refusedReport(none)).toBeNull()
  }
})

describe('what a file was read as (TM-1 I5)', () => {
  const TESTRAIL: ImportMappingReport = {
    tool: 'TestRail',
    columns: [
      column('TestRail ID', 'read', 'External Ref'), column('Title', 'read', 'Title'), column('Section', 'read', 'Folder path'),
      column('priority', 'read', 'Priority'), column('Assigned To', 'mapped', 'Owner'), column('Estimate', 'unknown'),
      column('Steps', 'read', 'Steps JSON'),
    ],
    targets: ['Title', 'Priority', 'Owner'],
    values: [value('Priority', 'Urgent', 'critical', true)],
  }

  it('names the columns that were read under another name, and not the ones read by their own', () => {
    expect(readUnderAnotherName(TESTRAIL)).toEqual(['Read: TestRail ID as External Ref, Section as Folder path, Steps as Steps JSON'])
    // A spreadsheet's columns are read by their own names, whatever their capitals and spaces: nothing to say.
    expect(readUnderAnotherName(REPORT)).toEqual([])
    expect(readUnderAnotherName({ ...REPORT, columns: [column('  feature   AREA ', 'read', 'Feature Area')] })).toEqual([])
    expect([readUnderAnotherName(null), readUnderAnotherName(undefined)]).toEqual([[], []])
    const many = Array.from({ length: 14 }, (_, n) => column(`C${n}`, 'read', `T${n}`))
    expect(readUnderAnotherName({ ...REPORT, columns: many })[0]).toMatch(/C11 as T11 and 2 more$/)
  })

  it('says how a TestRail export is read before the import, by the mode, and only the mapping after it', () => {
    const lines = ['Read: TestRail ID as External Ref, Section as Folder path, Steps as Steps JSON', 'Mapped columns: Assigned To as Owner', 'Mapped values: Urgent as Critical']
    expect(readAsLines({ format: 'xml', mode: 'create', mapping_report: TESTRAIL }, false)).toEqual([TESTRAIL_TEXT, ...lines])
    expect(readAsLines({ format: 'xml', mode: 'upsert', mapping_report: TESTRAIL }, false)).toEqual([TESTRAIL_TEXT_UPSERT, ...lines])
    expect(readAsLines({ format: 'xml', mapping_report: TESTRAIL }, false)[0]).toBe(TESTRAIL_TEXT)
    expect(readAsLines({ format: 'xml', mode: 'upsert', mapping_report: TESTRAIL }, true)).toEqual(lines.slice(1))
  })

  const ZEPHYR: ImportMappingReport = {
    tool: 'Zephyr Scale',
    columns: [column('Key', 'read', 'External Ref'), column('Name', 'read', 'Title'), column('Priority', 'read', 'Priority'), column('Owner (Zephyr Scale)', 'unknown')],
    targets: ['Title', 'Priority', 'Owner'],
    values: [
      value('Priority', 'High', 'high'), value('Priority', 'Normal', 'medium', false, 2), value('Priority', 'Blocker', null),
      value('Priority', 'Minor', 'low', true), value('Type', 'Smoke & Sanity', 'smoke and sanity'),
    ],
  }

  it('says whose export the file is, and how a case of that tool is found again', () => {
    expect(TESTRAIL_TEXT).toBe('Each case of the TestRail export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.')
    expect(TESTRAIL_TEXT_UPSERT).toBe('Each case of the TestRail export is one row, in the order of the file. A case that was imported before updates its test case, found by its TestRail ID, in the columns the file has. The rest of the test case stays.')
    expect(ZEPHYR_SCALE_TEXT).toBe('Each case of the Zephyr Scale export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.')
    expect(ZEPHYR_SCALE_TEXT_UPSERT).toBe('Each case of the Zephyr Scale export is one row, in the order of the file. A case that was imported before updates its test case, found by its Zephyr Scale key, in the columns the file has. The rest of the test case stays.')
    expect(readAsLines({ format: 'xml', mode: 'create', mapping_report: ZEPHYR }, false)[0]).toBe(ZEPHYR_SCALE_TEXT)
    expect(readAsLines({ format: 'xml', mode: 'upsert', mapping_report: ZEPHYR }, false)[0]).toBe(ZEPHYR_SCALE_TEXT_UPSERT)
    // A check that was stored before the server named the tool, and a tool this page has never heard of, name no ID of a tool.
    for (const none of [null, undefined, { ...TESTRAIL, tool: undefined }, { ...TESTRAIL, tool: null }, { ...TESTRAIL, tool: '' }]) {
      expect(readAsLines({ format: 'xml', mode: 'create', mapping_report: none }, false)[0])
        .toBe('Each case of the export is one row, in the order of the file. A case that was imported before is left as it is: choose Update existing cases to update its test case.')
      expect(readAsLines({ format: 'xml', mode: 'upsert', mapping_report: none }, false)[0])
        .toBe('Each case of the export is one row, in the order of the file. A case that was imported before updates its test case, found by its ID in the tool that exported it, in the columns the file has. The rest of the test case stays.')
    }
    expect(toolText('PractiTest', true)).toContain('Each case of the PractiTest export is one row')
    expect(toolText('PractiTest', true)).toContain('found by its ID in the tool that exported it,')
    // A test of Xray or of Zephyr Squad is a Jira issue, whichever name the file is given.
    for (const tool of ['Xray', 'Zephyr Squad', 'Jira']) {
      expect(toolText(tool, true)).toBe(`Each case of the ${tool} export is one row, in the order of the file. A case that was imported before updates its test case, found by its Jira key, in the columns the file has. The rest of the test case stays.`)
    }
    expect(toolText('qTest', true)).toContain('found by its qTest ID,')
    // A qTest export is a workbook: the tool the server names is what says that it is one.
    expect(readAsLines({ format: 'xlsx', mode: 'create', mapping_report: { ...REPORT, tool: 'qTest' } }, false)[0]).toBe(toolText('qTest', false))
    expect(readAsLines({ format: 'xlsx', mode: 'upsert', mapping_report: { ...REPORT, tool: 'qTest' } }, false)[0]).toBe(toolText('qTest', true))
    expect(readAsLines({ format: 'xlsx', mode: 'upsert', mapping_report: { ...REPORT, tool: 'qTest' } }, true).filter((line) => line.startsWith('Each case'))).toEqual([])
    // A spreadsheet that names no tool is never said to be a tool's export.
    for (const none of [REPORT, { ...REPORT, tool: null }, { ...REPORT, tool: '' }, null]) {
      for (const format of ['csv', 'xlsx']) {
        expect(readAsLines({ format, mode: 'upsert', mapping_report: none }, false).filter((line) => line.startsWith('Each case'))).toEqual([])
      }
    }
    expect([ofTool('xml', null), ofTool('xlsx', 'qTest'), ofTool('xlsx', null), ofTool('xlsx', ''), ofTool('csv', undefined), ofTool(undefined, undefined)]).toEqual([true, true, false, false, false, false])
  })

  it("names a tool's own word for a priority that was read as another one", () => {
    // Not the word that is TestLookup's own, not the one nothing was made of, not a mapped one (said as mapped), no type.
    expect(readUnderAnotherName(ZEPHYR)).toEqual(['Read: Key as External Ref, Name as Title', 'Read values: Normal as Medium'])
    expect(readAsLines({ format: 'xml', mode: 'create', mapping_report: ZEPHYR }, false)).toEqual([
      ZEPHYR_SCALE_TEXT, 'Read: Key as External Ref, Name as Title', 'Read values: Normal as Medium', 'Mapped values: Minor as Low',
    ])
    // The same values in a spreadsheet are read by the words anybody writes: "P1" needs no line of its own.
    const sheet = { ...REPORT, values: [value('Priority', 'P1', 'high'), value('Priority', 'Normal', 'medium')] }
    expect(readUnderAnotherName(sheet)).toEqual([])
    expect(readUnderAnotherName({ ...ZEPHYR, values: [value('Priority', 'normal', 'Normal'), value('Priority', ' MEDIUM ', 'medium')] }))
      .toEqual(['Read: Key as External Ref, Name as Title'])
  })

  it('leaves a spreadsheet and a feature file as they were', () => {
    expect(readAsLines({ format: 'csv', mode: 'upsert', mapping_report: REPORT }, false)).toEqual([])
    const mapped = { ...REPORT, columns: [column('Summary', 'mapped', 'Title')] }
    expect(readAsLines({ format: 'xlsx', mapping_report: mapped }, false)).toEqual(['Mapped columns: Summary as Title'])
    expect(readAsLines({ format: 'xlsx', mapping_report: mapped }, true)).toEqual(['Mapped columns: Summary as Title'])
    expect(readAsLines({ format: 'gherkin', mode: 'create', mapping_report: TESTRAIL }, false)).toEqual([FEATURE_TEXT])
    expect(readAsLines({ format: 'gherkin', mode: 'upsert', mapping_report: null }, false)).toEqual([FEATURE_TEXT_UPSERT])
    expect(readAsLines({ format: 'gherkin', mode: 'upsert', mapping_report: null }, true)).toEqual([])
  })
})
