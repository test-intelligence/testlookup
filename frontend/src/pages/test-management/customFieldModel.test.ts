/** TM-6 L3: what a form holds and sends for a project's own fields, how a value reads, and the list's filter. */
import { describe, expect, it } from 'vitest'
import { ALL_FIELDS, BROWSER, DUE, FIELD_LIST, NOTES, OLD_ZONE, PLATFORMS, PRICE, PRIYA, SIGNED_BY, caseField } from '@/test/caseFieldFixtures'
import {
  FIELD_FILTER_MAX, GONE_PERSON, activeFields, changedValues, draftOf, draftsOf, fieldFilter, fieldFilterText, fieldProblem, fieldTypeLabel,
  optionsFor, rangeValue, readFieldFilters, shownValue, splitFieldFilter, usableDrafts, usableFieldFilters, valueOf, valuesFrom,
} from './customFieldModel'

const must = caseField('must', { required: true })

it('the forms show the fields in use, in their order', () => {
  expect(activeFields(FIELD_LIST.items)).toEqual(ALL_FIELDS)
  expect(activeFields([OLD_ZONE])).toEqual([])
  expect(activeFields(undefined)).toBe(activeFields([]))
  expect(fieldTypeLabel('user')).toBe('Person')
  expect(fieldTypeLabel('later')).toBe('later')
})

describe('from the controls to values', () => {
  it('each type gives its own value; blank and nothing chosen are no value', () => {
    expect(valueOf(NOTES, '  two words ')).toBe('two words')
    expect(valueOf(NOTES, '   ')).toBeNull()
    expect(valueOf(BROWSER, 'Chrome')).toBe('Chrome')
    expect(valueOf(PLATFORMS, ['Web', 'iOS'])).toEqual(['Web', 'iOS'])
    expect(valueOf(PLATFORMS, [])).toBeNull()
    expect(valueOf(PLATFORMS, '')).toBeNull()
    expect(valueOf(DUE, '2026-03-01')).toBe('2026-03-01')
    expect(valueOf(NOTES, undefined)).toBeNull()
  })

  it.each([['12', 12], ['-1.5', -1.5], ['.5', 0.5], ['1e3', 1000], ['0', 0], ['12 euros', '12 euros'], ['1,5', '1,5'], ['0x10', '0x10'], ['Infinity', 'Infinity']])(
    'a number typed as %s is %s', (typed, value) => expect(valueOf(PRICE, typed)).toBe(value),
  )

  it('a new case sends only the fields that have a value, a zero too', () => {
    expect(valuesFrom(ALL_FIELDS, { browser: 'Safari', price: '0', notes: ' ', platforms: [], gone: 'x' })).toEqual({ browser: 'Safari', price: 0 })
  })

  it('stored values fill the controls and are no change again', () => {
    const stored = { browser: 'Chrome', platforms: ['Web', 'Android'], price: 12.5, due: '2026-03-01', signed_by: PRIYA }
    expect(draftsOf(stored)).toEqual({ ...stored, price: '12.5' })
    expect(draftsOf(null)).toEqual({})
    expect(draftOf(null)).toBe('')
    expect(changedValues(ALL_FIELDS, draftsOf(stored), stored)).toEqual({})
  })

  it('an edit sends what differs, and null for a field that was emptied', () => {
    const stored = { browser: 'Chrome', platforms: ['Web', 'Android'], price: 5, zone: 'A' }
    const drafts = { ...draftsOf(stored), browser: 'Firefox', price: '', notes: 'New' }
    expect(changedValues(ALL_FIELDS, drafts, stored)).toEqual({ browser: 'Firefox', price: null, notes: 'New' })
    expect(changedValues(ALL_FIELDS, { platforms: ['Android', 'Web'] }, { platforms: ['Web', 'Android'] })).toEqual({})
    expect(changedValues(ALL_FIELDS, { platforms: ['Android'] }, { platforms: ['Web', 'Android'] })).toEqual({ platforms: ['Android'] })
    expect(changedValues(ALL_FIELDS, {}, undefined)).toEqual({})
  })
})

describe('what the server would refuse', () => {
  it('a number that is none, before anything that is missing', () => {
    expect(fieldProblem(ALL_FIELDS, { price: 'five' })).toBe('Price must be a number.')
    // Sent as it is, it would arrive as null and the test case would be saved without it.
    for (const price of ['9'.repeat(400), '-1e16', '1e999']) {
      expect(fieldProblem(ALL_FIELDS, { price })).toBe('Price: this number is too large.')
    }
    expect(fieldProblem(ALL_FIELDS, { price: '1e15', browser: 'Chrome' })).toBeNull()
  })

  it('a new case needs every required field', () => {
    expect(fieldProblem(ALL_FIELDS, {})).toBe('Browser is required.')
    expect(fieldProblem([BROWSER, must], {})).toBe('These fields are required: Browser, Must.')
    expect(fieldProblem([BROWSER, must], { browser: 'Chrome', must: ' ' })).toBe('Must is required.')
    expect(fieldProblem(ALL_FIELDS, { browser: 'Chrome' })).toBeNull()
  })

  it('an edited case may stay without a value it never had, but cannot be emptied', () => {
    expect(fieldProblem([must], {}, null)).toBeNull()
    expect(fieldProblem([must], {}, { browser: 'Chrome' })).toBeNull()
    expect(fieldProblem([must], { must: '' }, { must: 'was' })).toBe('Must is required.')
  })
})

describe('options', () => {
  it('a case keeps an option that was taken out of the list since', () => {
    expect(optionsFor(BROWSER, 'Opera')).toEqual(['Chrome', 'Firefox', 'Safari', 'Opera'])
    expect(optionsFor(BROWSER, 'Chrome')).toEqual(['Chrome', 'Firefox', 'Safari'])
    expect(optionsFor(PLATFORMS, ['Web', 'TV'])).toEqual(['Web', 'iOS', 'Android', 'TV'])
    expect(optionsFor(NOTES, 'free text')).toEqual([])
  })

  it('a template fills in only what a new case can have', () => {
    expect(usableDrafts(ALL_FIELDS, { browser: 'Opera', platforms: ['TV', 'iOS'], price: 5, zone: 'A' })).toEqual({ platforms: ['iOS'], price: '5' })
    expect(usableDrafts(ALL_FIELDS, { platforms: ['TV'], browser: 'Safari' })).toEqual({ browser: 'Safari' })
    expect(usableDrafts(ALL_FIELDS, null)).toEqual({})
  })
})

it('a value in words', () => {
  expect(shownValue(PLATFORMS, ['Web', 'iOS'], null)).toBe('Web, iOS')
  expect(shownValue(PRICE, 0, null)).toBe('0')
  expect(shownValue(DUE, '2026-03-01', null)).toBe('Mar 1, 2026')
  expect(shownValue(SIGNED_BY, PRIYA, { [PRIYA]: 'Priya Shah' })).toBe('Priya Shah')
  expect(shownValue(SIGNED_BY, PRIYA, {})).toBe(GONE_PERSON)
  expect(shownValue(NOTES, 'a\nb', undefined)).toBe('a\nb')
})

describe('the filter', () => {
  it('is written as the server reads it, the value whole', () => {
    expect(fieldFilter(BROWSER, ' Chrome ')).toBe('browser:Chrome')
    expect(splitFieldFilter('notes: a:b ')).toEqual({ key: 'notes', value: 'a:b' })
    expect(splitFieldFilter('notes')).toBeNull()
    expect(splitFieldFilter(':x')).toBeNull()
    expect(splitFieldFilter(`notes:${'x'.repeat(201)}`)).toBeNull()
  })

  it('an address is read once each, at most twenty', () => {
    expect(readFieldFilters(['browser:Chrome', 'browser: Chrome', 'nonsense', 7, 'due:'])).toEqual(['browser:Chrome', 'due:'])
    expect(readFieldFilters(Array.from({ length: 30 }, (_, i) => `price:${i}`))).toHaveLength(FIELD_FILTER_MAX)
  })

  it('only what this project can answer is asked for', () => {
    const good = [
      'browser:Chrome', 'browser:Opera', 'browser:', 'price:5', 'price:1..', 'price:..9', 'price:-1..1.5', 'due:2026-03-01',
      'due:2026-03-01..2026-04-01', `signed_by:${PRIYA}`, 'notes:any thing',
    ]
    const bad = ['zone:A', 'other:1', 'price:five', 'price:..', 'price:1..x', 'price:1e999', 'due:2026-02-30', 'due:March', 'signed_by:priya']
    expect(usableFieldFilters(ALL_FIELDS, [...good, ...bad])).toEqual(good)
  })

  it('from and to make one value or a range', () => {
    expect([rangeValue('1', '5'), rangeValue('1', ''), rangeValue('', '5'), rangeValue(' 3 ', '3'), rangeValue('', ' ')])
      .toEqual(['1..5', '1..', '..5', '3', ''])
    expect([rangeValue('9', '10'), rangeValue('10', '9'), rangeValue('-1', '-5'), rangeValue('2026-03-31', '2026-01-01')])
      .toEqual(['9..10', '9..10', '-5..-1', '2026-01-01..2026-03-31'])
  })

  it('reads in words', () => {
    const words = (text: string) => fieldFilterText(ALL_FIELDS, text, (id) => (id === PRIYA ? 'Priya Shah' : undefined))
    expect(words('browser:Firefox')).toBe('Browser: Firefox')
    expect(words('browser:')).toBe('Browser: no value')
    expect(words('price:1..5')).toBe('Price: 1 to 5')
    expect(words('price:3')).toBe('Price: 3')
    expect(words('due:2026-03-01..')).toBe('Due: from Mar 1, 2026')
    expect(words('due:..2026-03-01')).toBe('Due: up to Mar 1, 2026')
    expect(words(`signed_by:${PRIYA}`)).toBe('Signed by: Priya Shah')
    expect(words('signed_by:22222222-2222-4222-8222-222222222222')).toBe('Signed by: a person')
    expect(words('zone:A')).toBe('zone:A')
  })
})
