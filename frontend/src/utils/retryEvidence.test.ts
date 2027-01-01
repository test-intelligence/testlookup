import { describe, expect, it } from 'vitest'
import { retryAttempts, wasRetried } from './retryEvidence'

describe('retry evidence', () => {
  it.each([
    ['no retries', { retry_count: 0, is_flaky_run: false }, 1],
    ['two retries', { retry_count: 2, is_flaky_run: false }, 3],
    ['two retries and the flag', { retry_count: 2, is_flaky_run: true }, 3],
    ['only the flaky flag', { retry_count: null, is_flaky_run: true }, 2],
    ['the flag beside a zero count', { retry_count: 0, is_flaky_run: true }, 2],
    ['nulls', { retry_count: null, is_flaky_run: null }, 1],
    ['nothing at all', {}, 1],
  ])('%s', (_what, evidence, attempts) => {
    expect(retryAttempts(evidence)).toBe(attempts)
    expect(wasRetried(evidence)).toBe(attempts > 1)
  })
})
