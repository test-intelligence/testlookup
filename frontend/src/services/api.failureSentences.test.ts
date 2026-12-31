/**
 * Issue 983: a failed request reads as a sentence with the reason and a next step, never as the HTTP library's
 * own text ("Request failed with status code 502", "Network Error", "timeout of 120000ms exceeded").
 *
 * The real `api` instance and its interceptor, with the transport replaced: the cases are the issue's list
 * (no server, 401, 403, 404, 422, 429, 500), each with and without a reason from the server.
 */
import { AxiosError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { toastError } = vi.hoisted(() => ({ toastError: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: { error: toastError, success: vi.fn() } }))
vi.mock('@/store/authStore', () => ({
  useAuthStore: { getState: () => ({ token: 'jwt', refreshAccessToken: vi.fn(), logout: vi.fn() }) },
}))

import { api } from './api'
import { extractErrorMessage, failureMessage, plainFailure } from './apiErrors'

/** What may never reach a reader. */
const LIBRARY_TEXT = /Request failed with status code|Network Error|timeout of \d+ms exceeded|\[object Object\]/

function answer(status: number, data: unknown, headers: Record<string, string> = {}): AxiosAdapter {
  return (config: InternalAxiosRequestConfig) => {
    const response = { status, statusText: '', data, headers, config } as AxiosResponse
    throw new AxiosError(`Request failed with status code ${status}`, status >= 500 ? 'ERR_BAD_RESPONSE' : 'ERR_BAD_REQUEST', config, {}, response)
  }
}
const noServer: AxiosAdapter = (config) => { throw new AxiosError('Network Error', 'ERR_NETWORK', config, {}) }
const timedOut: AxiosAdapter = (config) => { throw new AxiosError('timeout of 120000ms exceeded', 'ECONNABORTED', config, {}) }

async function toastFor(adapter: AxiosAdapter): Promise<string | undefined> {
  toastError.mockClear()
  // POST: a write is toasted whatever its status (a GET 404 is "no data yet" and stays quiet).
  await api.post('/api/v1/anything', {}, { adapter }).catch(() => undefined)
  return toastError.mock.calls[0]?.[0] as string | undefined
}

beforeEach(() => toastError.mockReset())

describe('the shared error toast (issue 983)', () => {
  it.each([
    ['no server', noServer, /Cannot reach the TestLookup server\. Check your connection/],
    ['a timeout', timedOut, /did not answer in time\. Try again/],
    ['403', answer(403, {}), /do not have permission.*Ask an administrator/],
    ['409', answer(409, {}), /Reload the page and try again/],
    ['422', answer(422, {}), /did not accept the request\. Check the values/],
    ['429', answer(429, {}, { 'retry-after': '30' }), /Too many requests\. Wait 30 seconds, then try again\./],
    ['500', answer(500, {}), /The server had an error \(HTTP 500\)\. Try again in a moment/],
    ['502 from a proxy (an HTML body)', answer(502, '<html>Bad Gateway</html>'), /The server had an error \(HTTP 502\)/],
  ])('%s with no reason from the server: what happened and the next step', async (_name, adapter, sentence) => {
    const text = await toastFor(adapter)
    expect(text).toMatch(sentence)
    expect(text).not.toMatch(LIBRARY_TEXT)
  })

  it.each([
    ['403', answer(403, { detail: 'API key lacks required scope: project:write' }), 'API key lacks required scope: project:write'],
    ['422', answer(422, { detail: [{ loc: ['query', 'status'], msg: "Input should be 'open' or 'closed'", type: 'enum' }] }), "Validation error: status — Input should be 'open' or 'closed'"],
    ['429', answer(429, { detail: 'Rate limit exceeded' }, { 'retry-after': '12' }), 'Rate limit exceeded Wait 12 seconds, then try again.'],
    ['500', answer(500, { detail: 'The export worker is not running' }, { 'x-request-id': 'req-77' }), 'The export worker is not running (Reference ID: req-77)'],
  ])('%s with a reason: the server\'s own words', async (_name, adapter, expected) => {
    expect(await toastFor(adapter)).toBe(expected)
  })

  it('a 500 with no reason still carries the reference ID to quote', async () => {
    const text = await toastFor(answer(500, {}, { 'x-request-id': 'req-9' }))
    expect(text).toMatch(/give the reference ID to whoever runs TestLookup\. \(Reference ID: req-9\)$/)
  })

  it('401 and 404 stay quiet here: a 401 is refreshed or sent to sign in, and a page words its own "not found"', async () => {
    expect(await toastFor(answer(401, {}))).toBeUndefined()
    expect(await toastFor(answer(404, { detail: 'Run not found' }))).toBeUndefined()
    // ...and a page that does word it reads the same sentences.
    expect(failureMessage({ response: { status: 404, data: {} } })).toMatch(/was not found/)
    expect(failureMessage({ response: { status: 404, data: { detail: 'Run not found' } } })).toBe('Run not found')
  })
})

describe('callers that pass the library text as their fallback', () => {
  it('extractErrorMessage translates it, so no caller can show it', () => {
    expect(extractErrorMessage(undefined, 'Request failed with status code 502')).toMatch(/The server had an error \(HTTP 502\)/)
    expect(extractErrorMessage(undefined, 'Network Error')).toMatch(/Cannot reach the TestLookup server/)
    expect(extractErrorMessage(undefined, 'timeout of 120000ms exceeded')).toMatch(/did not answer in time/)
    expect(extractErrorMessage(undefined, 'Request failed with status code 403')).not.toMatch(LIBRARY_TEXT)
  })

  it("a caller's own fallback sentence is kept, and a reason from the server wins", () => {
    expect(extractErrorMessage(undefined, 'The sync failed.')).toBe('The sync failed.')
    expect(extractErrorMessage('Held: Audit 2026-Q4', 'Request failed with status code 409')).toBe('Held: Audit 2026-Q4')
    expect(extractErrorMessage(undefined, '')).toBe('The request failed. Try again.')
  })

  it('failureMessage reads a thrown error of any shape', () => {
    expect(failureMessage(new Error('Request failed with status code 404'))).toMatch(/was not found/)
    expect(failureMessage(new Error('The file is empty.'))).toBe('The file is empty.')
    expect(failureMessage(undefined)).toBe('The request failed. Try again.')
    expect(failureMessage({ response: { status: 429, data: {}, headers: { 'retry-after': 'soon' } } })).toBe('Too many requests. Wait a moment, then try again.')
  })

  it('every status has a sentence of its own, and none is the library text', () => {
    for (const status of [undefined, 400, 401, 403, 404, 409, 413, 418, 422, 429, 500, 502, 503, 504]) {
      const text = plainFailure(status)
      expect(text, String(status)).not.toMatch(LIBRARY_TEXT)
      expect(text.split('. ').length, `${status}: what happened, then the next step`).toBeGreaterThanOrEqual(2)
    }
  })
})
