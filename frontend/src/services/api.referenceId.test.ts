/**
 * The reference id of a failed request, driven through the REAL response
 * interceptor via a stubbed axios adapter.
 *
 * The API names every request (`X-Request-ID`, and `request_id` in an error
 * body) and logs under that name. Until this change only chart frames showed
 * it: an ordinary error toast gave the reader nothing to quote, so a report of
 * "it said Internal Server Error" could not be matched to a log line.
 */
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const toastError = vi.hoisted(() => vi.fn())

vi.mock('@/store/authStore', () => ({
  useAuthStore: { getState: () => ({ token: 'access-token', refreshAccessToken: vi.fn(async () => null) }) },
}))
vi.mock('react-hot-toast', () => ({ default: { error: toastError, success: vi.fn() } }))

const { api } = await import('./api')
const { noteFailedRequest, recentFailedRequestIds, referenceIdOf, withReferenceId } = await import('./apiErrorsCore')
const { requestIdOf } = await import('./chartHeaders')

interface Failure {
  status: number
  headers?: Record<string, string>
  data?: unknown
}

function stub({ status, headers = {}, data = { detail: 'Server exploded' } }: Failure) {
  api.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    const response = { status, statusText: 'Error', data, headers, config } as AxiosResponse
    throw new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_RESPONSE', config, {}, response)
  }
}

/** Empty the module's list of recent failures: it lives for the life of the page. */
function forgetFailures() {
  for (let i = 0; i < 5; i += 1) noteFailedRequest(`filler-${i}`)
}

const fail = (path = '/api/v1/x', config = {}) => api.get(path, config).catch(() => undefined)

describe('the toast names the request', () => {
  beforeEach(() => toastError.mockReset())
  afterEach(() => {
    api.defaults.adapter = undefined
  })

  it.each([500, 502, 503])('a %s carries the id from the response header', async (status) => {
    stub({ status, headers: { 'x-request-id': 'req-abc' } })
    await fail()
    expect(toastError).toHaveBeenCalledWith('Server exploded (Reference ID: req-abc)')
  })

  it('falls back to request_id in the error body', async () => {
    stub({ status: 500, data: { detail: 'Server exploded', request_id: 'req-body' } })
    await fail()
    expect(toastError).toHaveBeenCalledWith('Server exploded (Reference ID: req-body)')
  })

  it.each([400, 403, 409, 422, 429])('a %s reads as before: its message already says what to change', async (status) => {
    stub({ status, headers: { 'x-request-id': 'req-abc' } })
    await fail()
    expect(toastError).toHaveBeenCalledWith('Server exploded')
  })

  it('a 500 with no id reads as before', async () => {
    stub({ status: 500 })
    await fail()
    expect(toastError).toHaveBeenCalledWith('Server exploded')
  })

  it.each([
    ['a bidi override', 'req\u202Eabc'],
    ['markup', '<b>req</b>'],
    ['a space', 'req abc'],
    ['an over-long value', 'a'.repeat(129)],
  ])('an id with %s is not shown', async (_what, id) => {
    stub({ status: 500, data: { detail: 'Server exploded', request_id: id } })
    await fail()
    expect(toastError).toHaveBeenCalledWith('Server exploded')
  })
})

describe('recent failed requests are kept for the error report', () => {
  beforeEach(() => {
    toastError.mockReset()
    forgetFailures()
  })
  afterEach(() => {
    api.defaults.adapter = undefined
  })

  it('remembers a failed request, whatever its status class', async () => {
    stub({ status: 500, headers: { 'x-request-id': 'req-500' } })
    await fail()
    stub({ status: 422, headers: { 'x-request-id': 'req-422' } })
    await fail()
    expect(recentFailedRequestIds().slice(-2)).toEqual(['req-500', 'req-422'])
  })

  it('remembers a failure whose toast the caller suppressed', async () => {
    stub({ status: 500, headers: { 'x-request-id': 'req-quiet' } })
    await fail('/api/v1/x', { suppressToast: true })
    expect(toastError).not.toHaveBeenCalled()
    expect(recentFailedRequestIds()).toContain('req-quiet')
  })

  it.each([401, 404])('does not remember a %s', async (status) => {
    stub({ status, headers: { 'x-request-id': 'req-routine' } })
    await fail('/api/v1/auth/login')
    expect(recentFailedRequestIds()).not.toContain('req-routine')
  })

  it('keeps the newest five, oldest first', () => {
    for (let i = 1; i <= 7; i += 1) noteFailedRequest(`req-${i}`)
    expect(recentFailedRequestIds()).toEqual(['req-3', 'req-4', 'req-5', 'req-6', 'req-7'])
  })

  it('ignores a response with no id', () => {
    const before = recentFailedRequestIds()
    noteFailedRequest(null)
    expect(recentFailedRequestIds()).toEqual(before)
  })

  it('hands out a copy, not its own list', () => {
    recentFailedRequestIds().push('intruder')
    expect(recentFailedRequestIds()).not.toContain('intruder')
  })
})

describe('withReferenceId', () => {
  it('leaves a failure with no response (network error) alone', () => {
    expect(withReferenceId('Network Error', undefined, 'req-1')).toBe('Network Error')
  })
})

describe('referenceIdOf reads a response the way the chart frames do', () => {
  // Two readers of one rule: `apiErrorsCore.referenceIdOf` (in the bundle every route loads first) and
  // `chartHeaders.requestIdOf` (in the chart chunk). A response must give both the same id, or a chart's
  // "Request ID" and a toast's "Reference ID" could name different things for the same request.
  const responses: Array<[string, { headers?: unknown; data?: unknown } | null | undefined]> = [
    ['a header', { headers: { 'x-request-id': 'req-1' } }],
    ['a padded header', { headers: { 'x-request-id': '  req-1  ' } }],
    ['a uuid', { headers: { 'x-request-id': '0b9f6f0e-6c1d-4a51-9d3e-2f1c7c2a9e10' } }],
    ['every allowed character', { headers: { 'x-request-id': 'Az09._:-' } }],
    ['a body id', { data: { request_id: 'req-body' } }],
    ['a header and a body id', { headers: { 'x-request-id': 'req-h' }, data: { request_id: 'req-b' } }],
    ['a malformed header and a good body id', { headers: { 'x-request-id': 'bad id' }, data: { request_id: 'req-b' } }],
    ['an empty header and a good body id', { headers: { 'x-request-id': '' }, data: { request_id: 'req-b' } }],
    ['128 characters', { headers: { 'x-request-id': 'a'.repeat(128) } }],
    ['129 characters', { headers: { 'x-request-id': 'a'.repeat(129) } }],
    ['a bidi override', { headers: { 'x-request-id': 'req\u202Eabc' } }],
    ['markup', { data: { request_id: '<img src=x>' } }],
    ['a line break', { headers: { 'x-request-id': 'req\nabc' } }],
    ['a number', { data: { request_id: 42 } }],
    ['a text body', { data: 'Bad Gateway' }],
    ['a null body', { data: null }],
    ['no headers and no body', {}],
    ['no response', undefined],
    ['a null response', null],
  ]

  it.each(responses)('%s', (_what, response) => {
    expect(referenceIdOf(response)).toBe(requestIdOf(response))
  })

  it('the table holds both ids and refusals, so agreement is not two readers both returning null', () => {
    const answers = responses.map(([, response]) => referenceIdOf(response))
    expect(answers.filter((id) => id !== null).length).toBeGreaterThanOrEqual(8)
    expect(answers.filter((id) => id === null).length).toBeGreaterThanOrEqual(8)
  })
})
