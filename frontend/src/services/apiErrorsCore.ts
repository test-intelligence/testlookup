// The part of the failed-request handling that the shared Axios interceptor (services/api.ts) and `main.tsx` need
// before anything has failed: whether a failure is toasted, the two refusals handled without a toast, and the
// reference id. It is in the bundle every route loads first, so it holds no sentences: those are in
// `apiErrors.ts`, which the interceptor fetches when it first needs one (`failureSentence` in `api.ts`).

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
