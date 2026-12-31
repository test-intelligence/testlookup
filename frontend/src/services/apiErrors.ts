// Pure helpers for the shared Axios error interceptor (services/api.ts).
// Extracted so the toast-visibility policy + message extraction are unit-tested
// without wrangling the module-level axios instance / auth store.

/** A FastAPI/Pydantic 422 validation-error item: ``{ loc, msg, type }``. */
interface ValidationErrorItem {
  msg?: unknown
  loc?: unknown
}

/**
 * Whether the response interceptor should surface a toast for this status.
 *
 * Suppresses only:
 *   - 401 — handled by the single-flight token-refresh flow (a toast here would
 *     be noise during a normal expiry/refresh).
 *   - 404 — frequently an EXPECTED "no data yet" from optional reads.
 *
 * Notably 422 is now surfaced. A silent 422 (typically a strict Pydantic enum
 * over a ``String(N)`` column) was the documented "empty page, no error toast"
 * footgun — the request failed, SWR yielded ``undefined``, and the page rendered
 * a blank state with zero feedback. Surfacing it makes the failure diagnosable.
 *
 * ``request.suppressToast`` (the axios request config, see ``services/api.ts``)
 * silences the toast for that one request — its caller owns the message.
 */
export function shouldToastError(
  status: number | undefined,
  request?: { suppressToast?: boolean } | null,
): boolean {
  // A caller that renders the failure itself (a chart frame: VIZ-107) opts out
  // per request, so six failing charts do not raise six toasts. Every request
  // that does not set the flag keeps exactly the policy below.
  if (request?.suppressToast === true) return false
  return status !== 401 && status !== 404
}

/**
 * Whether a 403 is the API refusing a session on a temporary password
 * (``password_change_required``, enforced server-side since 2026-10-10).
 */
export function isPasswordChangeRequired(detail: unknown): boolean {
  return !!detail && typeof detail === 'object'
    && (detail as { code?: unknown }).code === 'password_change_required'
}

/**
 * Whether a 403 is the public demo refusing a write (``demo_read_only``,
 * server-side ``DEMO_MODE``). Every save button on the demo hits it, so the
 * client shows it as one reused toast rather than a stack of identical ones.
 */
export function isDemoReadOnly(detail: unknown): boolean {
  return !!detail && typeof detail === 'object'
    && (detail as { code?: unknown }).code === 'demo_read_only'
}

function readableDetail(detail: unknown): string | undefined {
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (Array.isArray(detail)) {
    const parts = (detail as ValidationErrorItem[])
      .map((item) => {
        if (!item || typeof item !== 'object') return ''
        const msg = 'msg' in item && item.msg != null ? String(item.msg) : ''
        if (!msg) return ''
        const loc = Array.isArray(item.loc)
          ? item.loc.filter((p, i) => !(i === 0 && (p === 'body' || p === 'query' || p === 'path'))).join('.')
          : ''
        return loc ? `${loc} — ${msg}` : msg
      })
      .filter(Boolean)
    if (parts.length) return `Validation error: ${parts.join('; ')}`
  }
  if (detail && typeof detail === 'object') {
    const report = detail as Record<string, unknown>
    // A `{ blockers: [...] }` refusal (a held entity — "Held: Audit 2026-Q4" — a cited run, a pack still in its
    // retention window) reads as its sentences: the list is not a scalar, so the key: value form below dropped it
    // and the toast said only "Request failed with status code 409".
    if (Array.isArray(report.blockers)) {
      const sentences = report.blockers.filter((b): b is string => typeof b === 'string' && b.trim() !== '')
      if (sentences.length) return sentences.join(' · ')
    }
    // A `{ code, message }` refusal reads as its sentence — "The person who requested this run cannot
    // review its act-mode proposals." — not "message: The person …". Any other field keeps the
    // key: value form below (a tier-gate report needs every one of its fields).
    const message = typeof report.message === 'string' ? report.message.trim() : ''
    const otherFields = ['reason', 'verdict', 'candidate_tier', 'gate_run_id']
      .some((key) => report[key] != null && report[key] !== '')
    if (message && !otherFields) return message
    const preferred = ['message', 'reason', 'verdict', 'candidate_tier', 'gate_run_id']
      .flatMap((key) => {
        const value = report[key]
        return value == null || value === '' ? [] : [`${key}: ${String(value)}`]
      })
    if (preferred.length) return preferred.join('; ')
    const bounded = Object.entries(report)
      .filter(([, value]) => ['string', 'number', 'boolean'].includes(typeof value))
      .slice(0, 6)
      .map(([key, value]) => `${key}: ${String(value)}`)
    if (bounded.length) return bounded.join('; ')
  }
  return undefined
}

/**
 * Best-effort human-readable message from a FastAPI error ``detail``.
 *
 * ``detail`` may be a plain string (``HTTPException(detail="…")``) OR, for a 422,
 * an ARRAY of ``{ loc, msg, type }`` validation items — in which case naively
 * doing ``detail || message`` renders "[object Object]". Joins the item ``msg``s
 * (with their field path) so a validation error reads like
 * "Validation error: body.status — value is not a valid enumeration member".
 */
export function extractErrorMessage(detail: unknown, fallback: string): string {
  return readableDetail(detail) ?? (plainLibraryText(fallback) || 'The request failed. Try again.')
}

/**
 * Issue 983: what a failed request reads as when the server gave no reason, by what happened.
 *
 * The toast used to fall back to the HTTP library's own text: "Network Error", "timeout of 120000ms exceeded",
 * "Request failed with status code 502". Each sentence here says what happened and what to do next.
 */
export function plainFailure(status: number | undefined, code?: string, retryAfter?: unknown): string {
  if (status === undefined) {
    if (code === 'ECONNABORTED' || code === 'ETIMEDOUT') {
      return 'The server did not answer in time. Try again; if it happens again, choose a shorter time window or fewer filters.'
    }
    return 'Cannot reach the TestLookup server. Check your connection, then try again.'
  }
  if (status === 401) return 'Your session has ended. Sign in again.'
  if (status === 403) return 'You do not have permission for this. Ask an administrator of the project for access.'
  if (status === 404) return 'That was not found. It may have been deleted, or the link is out of date.'
  if (status === 409) return 'This conflicts with a change made in the meantime. Reload the page and try again.'
  if (status === 413) return 'That is too large for the server to accept. Send a smaller file or fewer items.'
  if (status === 422 || status === 400) return 'The server did not accept the request. Check the values and try again.'
  if (status === 429) return `Too many requests. ${waitSentence(retryAfter)}`
  if (status >= 500) {
    return `The server had an error (HTTP ${status}). Try again in a moment; if it happens again, give the reference ID to whoever runs TestLookup.`
  }
  return `The request failed (HTTP ${status}). Try again.`
}

/** "Wait 30 seconds, then try again." from a `Retry-After` header in seconds; a plain sentence without one. */
function waitSentence(retryAfter: unknown): string {
  return timedWait(retryAfter) ?? 'Wait a moment, then try again.'
}

function timedWait(retryAfter: unknown): string | undefined {
  const seconds = typeof retryAfter === 'string' || typeof retryAfter === 'number' ? Number(retryAfter) : Number.NaN
  if (!Number.isFinite(seconds) || seconds <= 0 || seconds > 3600) return undefined
  const n = Math.ceil(seconds)
  return `Wait ${n} second${n === 1 ? '' : 's'}, then try again.`
}

/** The HTTP library's own failure texts, as the sentences above; any other text is returned as it came. */
function plainLibraryText(text: string): string {
  const message = (text ?? '').trim()
  const status = /^Request failed with status code (\d{3})$/.exec(message)
  if (status) return plainFailure(Number(status[1]))
  if (message === 'Network Error') return plainFailure(undefined)
  if (/^timeout of \d+ms exceeded$/.test(message)) return plainFailure(undefined, 'ECONNABORTED')
  return message
}

/**
 * The one sentence for a failed request: the server's reason when it gave one (a 429 adds how long to wait),
 * else what happened and the next step. Never the HTTP library's text.
 */
export function failureMessage(err: unknown): string {
  const error = (err ?? {}) as {
    message?: string
    code?: string
    response?: { status?: number; data?: { detail?: unknown }; headers?: unknown }
  }
  const status = error.response?.status
  const retryAfter = (error.response?.headers as Record<string, unknown> | undefined)?.['retry-after']
  const reason = readableDetail(error.response?.data?.detail)
  if (reason) {
    // The server's words say what to change; a 429 adds how long to wait when the server said how long.
    const wait = status === 429 ? timedWait(retryAfter) : undefined
    return wait ? `${reason} ${wait}` : reason
  }
  if (error.response || error.code) return plainFailure(status, error.code, retryAfter)
  return plainLibraryText(error.message ?? '') || 'The request failed. Try again.'
}

/**
 * The server's name for a response's request: the `X-Request-ID` header, else `request_id` in an error body.
 *
 * The same rule as `requestIdOf` in `chartHeaders.ts`, restated here because this module is in the bundle every route
 * loads first and that one is not; `api.referenceId.test.ts` holds the two to the same answers. Only an id made of
 * `A-Z a-z 0-9 . _ : -` (at most 128) is one: the text is shown to the reader and pasted into a ticket, and a proxy
 * in front of the API controls it.
 */
export function referenceIdOf(
  response: { headers?: unknown; data?: unknown } | undefined | null,
): string | null {
  const clean = (value: unknown): string | null => {
    const id = typeof value === 'string' ? value.trim() : ''
    return /^[A-Za-z0-9._:-]{1,128}$/.test(id) ? id : null
  }
  return (
    clean((response?.headers as Record<string, unknown> | undefined)?.['x-request-id']) ??
    clean((response?.data as { request_id?: unknown } | null | undefined)?.request_id)
  )
}

/**
 * The toast text for a failed request, with the server's request id when the failure is the server's (5xx).
 *
 * The id is what a person quotes to whoever runs the deployment: it finds the request's log lines and trace. A 4xx
 * is the request's own fault and its message already says what to change, so it stays as it was.
 */
export function withReferenceId(message: string, status: number | undefined, requestId: string | null): string {
  return requestId && status !== undefined && status >= 500 ? `${message} (Reference ID: ${requestId})` : message
}

/** How many failed requests' ids are kept for the next error report. */
const MAX_RECENT_FAILURES = 5
const recentFailures: string[] = []

/** Remember a failed request's id, oldest dropped first. `null` (no id on the response) is ignored. */
export function noteFailedRequest(requestId: string | null): void {
  if (!requestId) return
  recentFailures.push(requestId)
  if (recentFailures.length > MAX_RECENT_FAILURES) recentFailures.shift()
}

/** The ids of the most recent failed requests, oldest first. `main.tsx` hands them to the error reporter. */
export function recentFailedRequestIds(): string[] {
  return [...recentFailures]
}

/**
 * What the server said about a failed request, as one text; undefined when it said nothing.
 *
 * Read a refusal with this, not with ``err.response.data.detail``: a 422 sends a LIST there, and showing a list of
 * objects takes the whole page down.
 */
export function serverReason(err: unknown): string | undefined {
  return readableDetail(
    (err as { response?: { data?: { detail?: unknown } } } | null | undefined)?.response?.data?.detail,
  )
}
