import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  forgetKeptRequest,
  isAnswerAddress,
  keptSearch,
  pathAcrossSingleSignOn,
  readAuthorizationRequest,
} from './oauthRequest'

const SEARCH =
  '?response_type=code&client_id=https%3A%2F%2Fassistant.example%2Fclient.json&redirect_uri=https%3A%2F%2Fassistant.example%2Fcallback' +
  '&code_challenge=abc&code_challenge_method=S256&scope=project%3Aread+ai&resource=https%3A%2F%2Fmcp.example.com%2Fmcp&state=s%2B1&utm=x'

describe("reading an assistant's request", () => {
  it('passes on every OAuth parameter as it arrived, and nothing else', () => {
    expect(readAuthorizationRequest(SEARCH)).toEqual({
      response_type: 'code',
      client_id: 'https://assistant.example/client.json',
      redirect_uri: 'https://assistant.example/callback',
      code_challenge: 'abc',
      code_challenge_method: 'S256',
      scope: 'project:read ai',
      resource: 'https://mcp.example.com/mcp',
      state: 's+1',
    })
  })

  it.each([
    ['', 'an empty address'],
    ['?client_id=a', 'no address to answer to'],
    ['?redirect_uri=https://assistant.example/callback', 'no client'],
    [`${SEARCH}&redirect_uri=https%3A%2F%2Fevil.example%2F`, 'a second address to answer to'],
    [`${SEARCH}&scope=ai`, 'any other parameter sent twice'],
  ])('is not a request: %s (%s)', (search) => {
    expect(readAuthorizationRequest(search)).toBeNull()
  })
})

describe('across a single sign-on', () => {
  beforeEach(() => {
    vi.useRealTimers()
    sessionStorage.clear()
  })

  it('keeps the request in this tab and sends only the short path through the provider', () => {
    expect(pathAcrossSingleSignOn(`/oauth/authorize${SEARCH}`)).toBe('/oauth/authorize')
    expect(keptSearch()).toBe(SEARCH)
    forgetKeptRequest()
    expect(keptSearch()).toBe('')
  })

  it.each(['/overview', '/runs/r1?tab=analysis', '/oauth/authorize', '/oauth/authorized?x=1'])('leaves %s alone', (path) => {
    expect(pathAcrossSingleSignOn(path)).toBe(path)
    expect(keptSearch()).toBe('')
  })

  it('does not bring back a request from earlier in the day', () => {
    vi.useFakeTimers({ now: new Date('2026-12-25T10:00:00Z') })
    pathAcrossSingleSignOn(`/oauth/authorize${SEARCH}`)
    vi.setSystemTime(new Date('2026-12-25T10:14:00Z'))
    expect(keptSearch()).toBe(SEARCH)
    vi.setSystemTime(new Date('2026-12-25T10:16:00Z'))
    expect(keptSearch()).toBe('')
  })

  it.each(['not json', '7', '{"search":1,"at":1}', '{"search":"?a=1"}'])('ignores a stored value it did not write: %s', (value) => {
    sessionStorage.setItem('oauth:request', value)
    expect(keptSearch()).toBe('')
  })
})

describe('where the browser may be sent', () => {
  it.each([
    'https://chatgpt.com/connector/oauth/abc?code=x&state=y',
    'http://localhost:33418/callback?code=x',
    'http://127.0.0.1:5000/callback',
    'http://[::1]:5000/callback',
  ])('may go to %s', (url) => {
    expect(isAnswerAddress(url)).toBe(true)
  })

  it.each([
    'javascript:alert(1)',
    'data:text/html,x',
    'http://assistant.example/callback',
    'http://localhost.evil.example/callback',
    'http://127.0.0.1.evil.example/callback',
    'java\nscript:alert(1)',
    'https://assistant.example/\\evil',
    '/overview',
    '',
    null,
    undefined,
  ])('may not go to %s', (url) => {
    expect(isAnswerAddress(url)).toBe(false)
  })
})
