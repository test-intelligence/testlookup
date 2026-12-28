/**
 * TM-4 A5 "electronic signatures" hermetic answers: the world `tests/ci-e2e/test-signatures.spec.ts` and
 * `prod-signatures.visual.spec.ts` open. It WRAPS another test management world (never edits it): the project asks for
 * a signature on every decision, and each decision goes on to that world only with a right one.
 *
 * As the server does: no signature is 403 `signature_required`, a wrong password is 400 and nothing is saved, and a run
 * whose results changed since they were read is 409. What was signed is listed from then on.
 *
 * Not a spec file.
 */
import { respond, type ApiHandlers, type ApiRequest } from '../../lib/production-pages'
import { isoAgo, PROJECT_ID, PROJECTS, USER } from './fixtures'
import { bodyOf, delegate } from './fixtures-in-page'
import type { FixtureUser } from './fixtures-test-case-editing'

type Row = Record<string, unknown>

/** What the reader types to sign, and what the server refuses. */
export const RIGHT = 'the right one'
export const WRONG = 'the wrong one'
export const NOT_CORRECT = 'The password is not correct. Nothing was signed.'
export const RESULTS_CHANGED = 'Results were recorded after you opened this form. Check them, then sign again. The run is still open.'
const NEEDED = 'This project requires an electronic signature for this. Choose what your signature means and enter your password or authenticator code.'

const TM = '/api/v1/test-management'
export const SIGNATURES = new RegExp(`^${TM}/(cases|strategies|baselines|plan-runs)/[^/]+/signatures$`)

export interface SignaturesOptions {
  user?: FixtureUser
  /** The project does not ask for signatures. */
  off?: boolean
  /** Items that are signed already, by id. */
  signed?: Record<string, Row[]>
  /** The first close finds a result that was recorded after the form was opened. */
  resultMeanwhile?: boolean
}

let next = 0
export const signature = (over: Row): Row => ({
  id: `9f600000-0000-4000-8000-${String(++next).padStart(12, '0')}`, entity_type: 'test_case', entity_id: '', entity_label: '', entity_version: null,
  action: 'approve', meaning: 'approved', method: 'password', content_digest: '5e'.repeat(32), signer_id: USER.id, signer_name: USER.full_name,
  signed_at: isoAgo(0), content_matches: true, ...over,
})

export function signaturesWorld<T extends { handlers: ApiHandlers }>(base: T, options: SignaturesOptions = {}) {
  const actor = options.user ?? USER
  const signed: Record<string, Row[]> = { ...options.signed }
  /** Every signature that was sent, right or wrong. */
  const sent: unknown[] = []
  let stale = options.resultMeanwhile ?? false
  const idOf = (request: ApiRequest) => request.path.split('/')[5]

  const decide = (action: string, isDecision: (body: Row) => boolean = () => true) => async (request: ApiRequest) => {
    const body = (bodyOf(request) ?? {}) as Row
    const given = body.signature as Row | undefined
    if (!isDecision(body) || (options.off && !given)) return delegate(base.handlers, request)
    if (!given) return respond(403, { detail: { code: 'signature_required', message: NEEDED } })
    sent.push(given)
    if (given.proof !== RIGHT) return respond(400, { detail: NOT_CORRECT })
    if (action === 'close' && stale) {
      stale = false
      return respond(409, { detail: RESULTS_CHANGED })
    }
    const answer = (await delegate(base.handlers, request)) as Row
    const id = String(answer.id ?? idOf(request))
    signed[id] = [
      signature({
        entity_id: id, entity_version: action === 'close' ? null : answer.version, action: action === 'decide' ? body.action : action,
        meaning: given.meaning, method: given.method, signer_id: actor.id, signer_name: actor.full_name,
      }),
      ...(signed[id] ?? []),
    ]
    return answer
  }

  const handlers: ApiHandlers = [
    ['/api/v1/projects', () => PROJECTS.map((project) => (project.id === PROJECT_ID ? { ...project, require_electronic_signatures: !options.off } : project))],
    ['/api/v1/auth/mfa/status', () => ({
      enabled: false, enrolled_at: null, recovery_codes_remaining: 0, required_by_policy: false, sso_managed: false, secret_unreadable: false,
    })],
    [SIGNATURES, (request) => signed[idOf(request)] ?? []],
    [new RegExp(`^${TM}/cases/[^/]+/transition$`), decide('decide', (body) => body.action === 'approve' || body.action === 'reject'), 'POST'],
    [new RegExp(`^${TM}/strategies/[^/]+$`), decide('approve', (body) => body.status === 'approved'), 'PUT'],
    [new RegExp(`^${TM}/plan-runs/[^/]+/sign-off$`), async (request) => {
      const run = (await delegate(base.handlers, { ...request, path: request.path.replace(/\/sign-off$/, '') })) as { counts: Row }
      return { ...run.counts, content_digest: (stale ? 'a1' : 'b2').repeat(32) }
    }],
    [new RegExp(`^${TM}/plan-runs/[^/]+/close$`), decide('close'), 'POST'],
    ...base.handlers,
  ]
  return { ...base, handlers, signed, sent }
}
