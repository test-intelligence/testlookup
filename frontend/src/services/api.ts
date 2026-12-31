import axios, { AxiosError, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import toast from 'react-hot-toast'
import { useAuthStore } from '../store/authStore'
import {
  isDemoReadOnly,
  isPasswordChangeRequired,
  noteFailedRequest,
  referenceIdOf,
  shouldToastError,
  withReferenceId,
} from './apiErrorsCore'

/**
 * The sentence a failed request is shown as (issue 983: the server's reason, else what happened and the next step).
 *
 * The sentences are in `apiErrors.ts`, which is not in the bundle every route loads first: it is fetched when a
 * request first fails, and `main.tsx` fetches it just after the first render so it is there before one does. If
 * the file itself cannot be fetched, the failure is still said in a sentence, never in the HTTP library's words.
 */
export const failureSentence = (error: unknown): Promise<string> =>
  import('./apiErrors').then(
    (sentences) => sentences.failureMessage(error),
    () => 'The request failed. Check your connection, then try again.',
  )

/** Toast id for the public demo's write refusal: a second refusal replaces the first. */
export const DEMO_READ_ONLY_TOAST_ID = 'demo-read-only'

declare module 'axios' {
  interface AxiosRequestConfig {
    /**
     * Do not raise the global error toast for this request: the caller renders
     * the failure itself (chart frames, VIZ-107). Omitted = today's behaviour.
     */
    suppressToast?: boolean
  }
}

// When VITE_API_BASE_URL is unset, use same-origin relative URLs. This makes
// the production bundle deploy-target agnostic — it works behind any ingress
// (k8s/k3s/gcp/aws) over both http and https without mixed-content or CORS
// issues. In Vite dev mode, vite.config.ts proxies /api to localhost:8000.
const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

// Resolve the backend origin once so the request interceptor can cheaply
// check whether an outbound call is same-origin before attaching the JWT.
// Empty BASE_URL → same-origin as the page.
const BACKEND_ORIGIN: string = (() => {
  if (!BASE_URL) return window.location.origin
  try { return new URL(BASE_URL, window.location.origin).origin } catch { return window.location.origin }
})()

/**
 * Absolute URL for a backend path, resolved exactly the way the axios client
 * resolves its requests: `VITE_API_BASE_URL` when set, otherwise same-origin as
 * the page. Copy-paste command snippets (e.g. the first-run guide's ingest
 * `curl`) use this so they target the same backend the running UI already
 * reaches — not a hardcoded `localhost:8000` that only works in local dev and
 * is unreachable on any self-host served behind an ingress.
 */
export function backendUrl(path: string): string {
  const p = path.startsWith('/') ? path : `/${path}`
  try {
    return new URL(`${BASE_URL}${p}`, window.location.origin).href
  } catch {
    return `${window.location.origin}${p}`
  }
}

function isSameOriginRequest(config: InternalAxiosRequestConfig): boolean {
  const url = config.url ?? ''
  // Relative path → always same-origin with BASE_URL
  if (!/^https?:\/\//i.test(url)) return true
  try {
    return new URL(url).origin === BACKEND_ORIGIN
  } catch {
    return false
  }
}

export const api = axios.create({
  baseURL: BASE_URL,
  timeout: 120_000,
  headers: { 'Content-Type': 'application/json' },
  // Serialize array params as `?a=1&a=2`, NOT axios's default `?a[]=1&a[]=2`.
  //
  // Every endpoint in this app is FastAPI, and FastAPI reads a
  // `list[str] = Query(None)` from REPEATED bare keys. It does not recognise
  // the bracketed form, so it silently drops the parameter — no error, no 422,
  // the filter simply does nothing. Reported on /activity: choosing a category
  // changed neither the URL's effect nor the rows.
  //
  // Fixed on the shared instance rather than at one call site because the
  // default is wrong for every endpoint here, and the failure is invisible:
  // the next person to pass an array would hit exactly the same silence.
  // `searchService` already dodges it by joining to a comma string, which is
  // why nothing else has surfaced it.
  paramsSerializer: { indexes: null },
})

// Request interceptor: attach the access token only for requests bound for
// the TestLookup backend. Any call to a foreign origin (e.g. a misconfigured
// integration URL) must NOT receive the Authorization header — that would
// leak the JWT to third parties.
api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token
  // A request that names its own bearer keeps it: a sign-in fetches the new account's user with the new token while
  // the store still holds the previous session's (D-0019: the tab kept the new token with the old user). The
  // refresh-and-retry paths below set the new token explicitly too.
  if (token && isSameOriginRequest(config) && !config.headers.Authorization) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// ── 401-refresh exclusions ───────────────────────────────────────────────────
// A 401 normally means "the access token expired" — refresh once and retry.
// On the authentication endpoints a 401 means something completely different:
// bad credentials, a wrong TOTP code, or an expired/already-spent MFA
// challenge. Those must be handed straight back to the caller.
//
// The MFA endpoints are the sharp edge. `/auth/mfa/verify` answers a wrong or
// stale code with 401, and it is called from the LOGIN screen where there is
// no valid session at all — so the refresh would fail, `refreshAccessToken`
// would call `logout()`, and a simple typo would look like a broken feature.
// The whole `/auth/mfa/` prefix is excluded rather than just `verify`:
// `enroll/start` and `enroll/confirm` are equally reachable pre-session (they
// authenticate with an `enrollment_token`, not a Bearer).
//
// Trade-off worth stating: `/auth/mfa/status` is a plain authenticated read,
// so excluding it means a genuinely expired session there surfaces as an SWR
// error instead of silently refreshing. Every other read on the page still
// drives the refresh, so the session recovers anyway — and keeping the rule a
// single unambiguous prefix is worth more than that edge.
const NO_REFRESH_PATHS = new Set([
  '/api/v1/auth/login',
  '/api/v1/auth/refresh',
  '/api/v1/auth/register',
  '/api/v1/auth/dev-login',
  '/api/v1/auth/logout',
])

const NO_REFRESH_PREFIXES = ['/api/v1/auth/mfa/']

/**
 * Whether a 401 from `url` should trigger the silent refresh-and-retry.
 * Exported so the policy is unit-testable without driving axios.
 */
export function shouldAttemptTokenRefresh(url: string | undefined): boolean {
  const raw = url ?? ''
  let path = raw
  if (/^https?:\/\//i.test(raw)) {
    try {
      path = new URL(raw).pathname
    } catch {
      path = raw
    }
  }
  path = path.split('?')[0].split('#')[0]
  if (NO_REFRESH_PATHS.has(path)) return false
  return !NO_REFRESH_PREFIXES.some((prefix) => path.startsWith(prefix))
}

// Track whether a refresh is already in flight to prevent parallel refresh calls
let isRefreshing = false
let failedQueue: Array<{
  resolve: (token: string) => void
  reject: (err: unknown) => void
}> = []

function processQueue(error: unknown, token: string | null) {
  failedQueue.forEach((p) => (token ? p.resolve(token) : p.reject(error)))
  failedQueue = []
}

/** A refused download: its request asked for a file, so the API's JSON refusal arrives as one. Read it as JSON. */
async function readRefusedDownload(response: AxiosResponse | undefined): Promise<void> {
  if (!(response?.data instanceof Blob)) return
  try {
    response.data = JSON.parse(await response.data.text())
  } catch {
    // Not the API's answer (a gateway's page): there is no reason to read.
  }
}

// Response interceptor: on 401 try to refresh once, then retry original request
api.interceptors.response.use(
  (res) => res,
  async (error: AxiosError<{ detail?: unknown }>) => {
    const originalRequest = error.config as InternalAxiosRequestConfig & { _retry?: boolean }
    await readRefusedDownload(error.response)

    if (
      error.response?.status === 401 &&
      !originalRequest._retry &&
      shouldAttemptTokenRefresh(originalRequest.url)
    ) {
      if (isRefreshing) {
        // Queue additional requests until the in-flight refresh resolves
        return new Promise((resolve, reject) => {
          failedQueue.push({
            resolve: (token) => {
              originalRequest.headers.Authorization = `Bearer ${token}`
              resolve(api(originalRequest))
            },
            reject,
          })
        })
      }

      originalRequest._retry = true
      isRefreshing = true

      try {
        const newToken = await useAuthStore.getState().refreshAccessToken()
        if (!newToken) {
          processQueue(error, null)
          return Promise.reject(error)
        }
        processQueue(null, newToken)
        originalRequest.headers.Authorization = `Bearer ${newToken}`
        return api(originalRequest)
      } catch (refreshError) {
        processQueue(refreshError, null)
        return Promise.reject(refreshError)
      } finally {
        isRefreshing = false
      }
    }

    // The server names every request (`X-Request-ID`, and `request_id` in an error body). Keep the id of a failed
    // one for the next error report, toast or no toast; 401 (a routine expiry) and 404 (often "no data yet") are
    // not failures worth carrying.
    const status = error.response?.status
    const requestId = referenceIdOf(error.response)
    if (status !== 401 && status !== 404) noteFailedRequest(requestId)

    // A session on a temporary password: the API refuses it until the
    // password is changed. Send the reader to the change form rather than
    // toasting a refusal on every call the page makes.
    if (error.response?.status === 403 && isPasswordChangeRequired(error.response?.data?.detail)) {
      if (typeof window !== 'undefined' && window.location.pathname !== '/reset-password') {
        window.location.assign('/reset-password')
      }
      return Promise.reject(error)
    }

    // The public read-only demo refused a write. One toast, reused by id, so a
    // page that saves several things at once does not stack identical toasts.
    if (error.response?.status === 403 && isDemoReadOnly(error.response?.data?.detail)) {
      if (shouldToastError(403, originalRequest)) {
        toast.error(await failureSentence(error), {
          id: DEMO_READ_ONLY_TOAST_ID,
        })
      }
      return Promise.reject(error)
    }

    // For non-401 errors or exhausted retries, surface a toast. 422 is now
    // surfaced (was silently swallowed — the "empty page, no error" footgun);
    // 401/404 stay quiet. See services/apiErrors.
    if (shouldToastError(status, originalRequest)) {
      toast.error(withReferenceId(await failureSentence(error), status, requestId))
    }
    return Promise.reject(error)
  }
)
