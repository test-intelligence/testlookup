import { describe, expect, it } from 'vitest'
import { formatRetentionCutoff } from './formatters'

describe('TL-20 retention cutoff dates', () => {
  it('makes year and timezone explicit for multi-year retention', () => {
    expect(formatRetentionCutoff('2019-12-31T15:13:00-06:00')).toBe('2019-12-31 21:13:00 UTC')
    expect(formatRetentionCutoff('2025-12-29T21:13:00Z')).toBe('2025-12-29 21:13:00 UTC')
  })
  it('does not invent a date when absent or invalid', () => {
    expect(formatRetentionCutoff('not-a-date')).toBe(formatRetentionCutoff(null))
  })
})
