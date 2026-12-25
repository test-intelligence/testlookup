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
          ? item.loc.filter((p) => p !== 'body').join('.')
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
  return readableDetail(detail) ?? (fallback || 'Request failed')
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
