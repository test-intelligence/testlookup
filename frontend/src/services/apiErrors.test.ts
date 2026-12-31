import { describe, expect, it } from 'vitest'

import { extractErrorMessage, serverReason } from './apiErrors'
import { shouldToastError } from './apiErrorsCore'

describe('shouldToastError', () => {
  it('surfaces 422 validation errors (the silent "empty page" footgun)', () => {
    // Regression: 422 used to be suppressed alongside 401/404, so a strict
    // Pydantic enum over a String column failed with no toast and a blank page.
    expect(shouldToastError(422)).toBe(true)
  })

  it('stays quiet for 401 (handled by the refresh flow) and 404 (expected no-data)', () => {
    expect(shouldToastError(401)).toBe(false)
    expect(shouldToastError(404)).toBe(false)
  })

  it('surfaces other error statuses and network errors (undefined status)', () => {
    expect(shouldToastError(500)).toBe(true)
    expect(shouldToastError(400)).toBe(true)
    expect(shouldToastError(undefined)).toBe(true)
  })

  it('honours a per-request suppressToast opt-out (VIZ-107 chart requests)', () => {
    expect(shouldToastError(500, { suppressToast: true })).toBe(false)
    expect(shouldToastError(undefined, { suppressToast: true })).toBe(false)
  })

  it('keeps the old policy for a request that does not opt out', () => {
    for (const request of [undefined, null, {}, { suppressToast: false }]) {
      expect(shouldToastError(500, request)).toBe(true)
      expect(shouldToastError(422, request)).toBe(true)
      expect(shouldToastError(404, request)).toBe(false)
    }
  })
})

describe('extractErrorMessage', () => {
  it('uses a plain string detail as-is', () => {
    expect(extractErrorMessage('Project not found', 'fallback')).toBe('Project not found')
  })

  it('summarizes a FastAPI 422 array detail with field paths', () => {
    const detail = [
      { loc: ['body', 'status'], msg: 'value is not a valid enumeration member', type: 'enum' },
      { loc: ['body', 'days'], msg: 'ensure this value is greater than 0', type: 'value_error' },
    ]
    const out = extractErrorMessage(detail, 'fallback')
    expect(out).toContain('Validation error:')
    // Field path (minus the 'body' prefix) + message are both surfaced.
    expect(out).toContain('status — value is not a valid enumeration member')
    expect(out).toContain('days — ensure this value is greater than 0')
    // Never the raw "[object Object]".
    expect(out).not.toContain('[object Object]')
  })

  it('handles a 422 item without a loc', () => {
    expect(extractErrorMessage([{ msg: 'bad request' }], 'fallback')).toBe(
      'Validation error: bad request',
    )
  })

  it('surfaces a structured agent tier-gate refusal', () => {
    const detail = {
      verdict: 'fail',
      reason: 'candidate tier regressed on the paired evaluation',
      candidate_tier: 'slm',
      gate_run_id: 'gate-17',
    }
    const out = extractErrorMessage(detail, 'Request failed')
    expect(out).toContain('verdict: fail')
    expect(out).toContain('reason: candidate tier regressed')
    expect(out).toContain('candidate_tier: slm')
    expect(out).toContain('gate_run_id: gate-17')
  })

  it('reads a { code, message } refusal as its sentence, not "message: …"', () => {
    const sentence = 'The person who requested this run cannot review its act-mode proposals.'
    expect(extractErrorMessage({ code: 'separation_of_duties', message: sentence }, 'Request failed')).toBe(sentence)
    // With another reported field the key: value form stays, so nothing is dropped.
    expect(extractErrorMessage({ message: 'Refused', reason: 'stale' }, 'Request failed')).toBe(
      'message: Refused; reason: stale',
    )
  })

  it('reads a { blockers } refusal as its sentences (a held release, a cited run)', () => {
    expect(extractErrorMessage({ blockers: ['Held: Audit 2026-Q4'] }, 'Request failed with status code 409')).toBe(
      'Held: Audit 2026-Q4',
    )
    expect(extractErrorMessage(
      { run_id: 'r-1', blockers: ['Held: Litigation', 'linked to 1 release(s) — unlink the run first'] },
      'Request failed',
    )).toBe('Held: Litigation · linked to 1 release(s) — unlink the run first')
    // An empty or non-string list falls through to the old forms.
    expect(extractErrorMessage({ blockers: [] }, 'Request failed')).toBe('Request failed')
    expect(extractErrorMessage({ blockers: [3], run_id: 'r-1' }, 'Request failed')).toBe('run_id: r-1')
  })

  it('falls back when detail is empty, missing, or unusable', () => {
    expect(extractErrorMessage(undefined, 'Request failed')).toBe('Request failed')
    expect(extractErrorMessage('', 'Request failed')).toBe('Request failed')
    expect(extractErrorMessage([], 'Request failed')).toBe('Request failed')
    expect(extractErrorMessage([{ type: 'x' }], 'Request failed')).toBe('Request failed')
  })

  it('uses the generic default when even the fallback is empty', () => {
    expect(extractErrorMessage(undefined, '')).toBe('The request failed. Try again.')
  })
})

describe('serverReason', () => {
  const refused = (detail: unknown) => ({ response: { data: { detail } }, message: 'Request failed with status code 422' })

  it('is one text, also for the list that a 422 sends', () => {
    expect(serverReason(refused('Name is taken'))).toBe('Name is taken')
    expect(serverReason(refused([{ loc: ['body', 'name'], msg: 'Field required', type: 'missing' }]))).toBe(
      'Validation error: name — Field required',
    )
    expect(serverReason(refused({ code: 'held', message: 'The run is on hold.' }))).toBe('The run is on hold.')
  })

  it('is undefined when the server said nothing, so that the page can say it in its own words', () => {
    for (const error of [refused(undefined), refused(''), refused([]), refused([{ type: 'x' }]), refused({}), new Error('Network Error'), null, undefined, 'x']) {
      expect(serverReason(error)).toBeUndefined()
    }
  })
})
