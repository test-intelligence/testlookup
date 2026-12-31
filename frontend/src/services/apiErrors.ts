// What a failed request is shown as: the server's reason, or a sentence for what happened (issue 983).
// Pure, so it is unit-tested without the module-level axios instance or the auth store.
//
// This module is NOT in the bundle every route loads first: the shared interceptor (services/api.ts) fetches it
// when it needs a sentence (`failureSentence`), and `main.tsx` fetches it just after the first render. What the
// interceptor needs before anything has failed (the toast rule, the two quiet refusals, the reference id) is in
// `apiErrorsCore.ts`. Do not import this module from the app shell: that would put every sentence back in the
// eager bundle (`scripts/check-bundle-budget.mjs`).

/** A FastAPI/Pydantic 422 validation-error item: ``{ loc, msg, type }``. */
interface ValidationErrorItem {
  msg?: unknown
  loc?: unknown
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
