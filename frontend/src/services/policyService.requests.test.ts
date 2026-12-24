/**
 * policyService: which route each call goes to, what it carries, and which
 * refusals keep the shared interceptor quiet (the page shows those itself).
 * Real shared axios instance; only the send is replaced.
 */
import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from './api'
import {
  createPolicy, deactivatePolicy, deletePolicy, getEffectivePolicy, getPolicy, getPolicyHistory, getSystemPolicyHistory, listPolicies,
  type PolicyDocument, publishPolicy, simulatePolicy, updatePolicy,
} from './policyService'

const send = { get: vi.spyOn(api, 'get'), post: vi.spyOn(api, 'post'), patch: vi.spyOn(api, 'patch'), delete: vi.spyOn(api, 'delete') }
const BASE = '/api/v1/release-gate-policies'
const DOC = { schema_version: 1, rules: [] } as unknown as PolicyDocument
/** Every request so far: the verb, the address with its query, the body, and whether the shared toast is off. */
const requests = () => (Object.keys(send) as (keyof typeof send)[]).flatMap((verb) => send[verb].mock.calls.map((call) => {
  const withBody = verb === 'post' || verb === 'patch'
  const config = (withBody ? call[2] : call[1]) as { params?: object; suppressToast?: boolean } | undefined
  return [
    verb, api.getUri({ url: call[0], params: config?.params }).replace(/^https?:\/\/[^/]+/, ''),
    ...(withBody && call[1] !== undefined ? [call[1]] : []), ...(config?.suppressToast ? ['quiet'] : []),
  ]
}))

beforeEach(() => {
  vi.clearAllMocks()
  for (const verb of Object.values(send)) verb.mockResolvedValue({ data: 'answer' })
})
afterAll(() => { vi.restoreAllMocks() })

describe('policyService requests', () => {
  it.each([
    { name: 'listPolicies, every policy', call: () => listPolicies(), is: ['get', BASE] },
    { name: 'listPolicies, one project\'s active one', call: () => listPolicies({ project_id: 'p1', is_active: true }), is: ['get', `${BASE}?project_id=p1&is_active=true`] },
    { name: 'getPolicy', call: () => getPolicy('pol-1'), is: ['get', `${BASE}/pol-1`] },
    { name: 'getEffectivePolicy', call: () => getEffectivePolicy('p1'), is: ['get', `${BASE}/effective/p1`] },
    { name: 'getPolicyHistory', call: () => getPolicyHistory('p1'), is: ['get', `${BASE}/history/p1`] },
    { name: 'getSystemPolicyHistory', call: () => getSystemPolicyHistory(), is: ['get', `${BASE}/system-history`] },
    { name: 'createPolicy', call: () => createPolicy({ project_id: null, name: 'Gate', rules: DOC }), is: ['post', BASE, { project_id: null, name: 'Gate', rules: DOC }, 'quiet'] },
    { name: 'updatePolicy', call: () => updatePolicy('pol-1', { name: 'Gate', rules: DOC }), is: ['patch', `${BASE}/pol-1`, { name: 'Gate', rules: DOC }, 'quiet'] },
    { name: 'deactivatePolicy', call: () => deactivatePolicy('pol-1'), is: ['post', `${BASE}/pol-1/deactivate`, 'quiet'] },
    { name: 'simulatePolicy', call: () => simulatePolicy('run-1', DOC), is: ['post', `${BASE}/simulate`, { run_id: 'run-1', policy_document: DOC }] },
    // The page toasts these two refusals itself: a second toast from the interceptor is off.
    { name: 'publishPolicy', call: () => publishPolicy('pol-1'), is: ['post', `${BASE}/pol-1/publish`, 'quiet'] },
  ])('$name', async ({ call, is }) => {
    expect(await call()).toBe('answer')
    expect(requests()).toEqual([is])
  })

  it('deletePolicy sends no body, keeps the shared toast off and hands back nothing', async () => {
    expect(await deletePolicy('pol-1')).toBeUndefined()
    expect(requests()).toEqual([['delete', `${BASE}/pol-1`, 'quiet']])
  })

  it('no active policy is null, not a policy', async () => {
    send.get.mockResolvedValueOnce({ data: null })
    expect(await getEffectivePolicy('p1')).toBeNull()
  })
})
