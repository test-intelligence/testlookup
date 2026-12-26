/**
 * An assistant's sign-in request, as it arrives in the address of `/oauth/authorize`.
 *
 * The page passes it to the API unchanged, and the API decides. What is here is only what the browser has to do itself:
 * read the address, keep the request while the person signs in elsewhere, and leave for the address the API answers with.
 */

export const AUTHORIZE_PATH = '/oauth/authorize'

export interface AuthorizationRequest {
  client_id: string
  redirect_uri: string
  response_type?: string
  code_challenge?: string
  code_challenge_method?: string
  scope?: string
  resource?: string
  state?: string
}

const PARAMETERS = [
  'client_id', 'redirect_uri', 'response_type', 'code_challenge', 'code_challenge_method', 'scope', 'resource', 'state',
] as const

/**
 * The request in a query string, or null when it is not one: no client, no address to answer to, or a parameter sent
 * twice (RFC 6749 section 3.1 forbids it, and two readers could then disagree about which one counts).
 */
export function readAuthorizationRequest(search: string): AuthorizationRequest | null {
  const query = new URLSearchParams(search)
  const request: Partial<AuthorizationRequest> = {}
  for (const name of PARAMETERS) {
    const values = query.getAll(name)
    if (values.length > 1) return null
    if (values.length === 1) request[name] = values[0]
  }
  return request.client_id && request.redirect_uri ? (request as AuthorizationRequest) : null
}

// ── Across a single sign-on ──────────────────────────────────────────────────
//
// The way back from an identity provider carries a path of 512 characters at most, and passes through the provider.
// An assistant's request can be longer, so this tab keeps it and only the page's path makes the trip.

const KEPT_KEY = 'oauth:request'
/** Long enough to sign in with a second factor; an assistant gives up sooner than this. */
const KEPT_FOR_MS = 15 * 60_000

/** Where to come back to after signing in at an identity provider, from the path the person opened. */
export function pathAcrossSingleSignOn(from: string): string {
  if (!from.startsWith(`${AUTHORIZE_PATH}?`)) return from
  try {
    sessionStorage.setItem(KEPT_KEY, JSON.stringify({ search: from.slice(AUTHORIZE_PATH.length), at: Date.now() }))
    return AUTHORIZE_PATH
  } catch {
    return from // No storage: a short request still makes the trip.
  }
}

/** The query this tab kept, when it is recent. It is left in place: reloading the page shows the same request. */
export function keptSearch(): string {
  try {
    const kept = JSON.parse(sessionStorage.getItem(KEPT_KEY) ?? 'null') as { search?: unknown; at?: unknown } | null
    if (typeof kept?.search !== 'string' || typeof kept.at !== 'number') return ''
    return Date.now() - kept.at < KEPT_FOR_MS ? kept.search : ''
  } catch {
    return ''
  }
}

export function forgetKeptRequest(): void {
  try {
    sessionStorage.removeItem(KEPT_KEY)
  } catch {
    // Nothing was kept.
  }
}

// ── Leaving ──────────────────────────────────────────────────────────────────

const LOOPBACK = /^(localhost|127(\.\d{1,3}){3}|\[::1\])$/

/**
 * Whether the browser may be sent to `url`: https, or http on this computer (a command-line assistant listens there).
 * The API answers only with an address it checked; this keeps a `javascript:` address out whatever it answers.
 */
export function isAnswerAddress(url: unknown): url is string {
  // eslint-disable-next-line no-control-regex
  if (typeof url !== 'string' || /[\s\u0000-\u001F\u007F\\]/.test(url)) return false
  try {
    const { protocol, hostname } = new URL(url)
    return protocol === 'https:' || (protocol === 'http:' && LOOPBACK.test(hostname))
  } catch {
    return false
  }
}

/** Send the browser to the assistant. Replaces this page, so Back does not return to a request that was answered. */
export function leaveFor(url: string): void {
  forgetKeptRequest()
  window.location.replace(url)
}
