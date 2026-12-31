/**
 * TestLookup Reporter — JavaScript / TypeScript Client SDK
 * =========================================================
 * Streams test execution events to a TestLookup server in real-time.
 * Works in Node.js 18+ (native fetch) and browsers.
 *
 * Quick start (TypeScript / ESM)
 * --------------------------------
 *   import { TestLookupReporter } from './testlookup-reporter'
 *
 *   const reporter = new TestLookupReporter({
 *     baseUrl: 'http://localhost:8000',
 *     apiKey: 'qai_...',          // or token: '<jwt>'
 *     projectId: '<uuid or name>',
 *   })
 *
 *   const session = await reporter.startSession({ buildNumber: 'build-42' })
 *   await session.record('login test', 'PASSED', 120)
 *   await session.record('checkout test', 'FAILED', 340, {
 *     error: 'AssertionError: expected 200, got 500',
 *   })
 *   await session.close()
 *   await reporter.closeSession(session.sessionId)
 *
 * Login helper (obtain JWT)
 * -------------------------
 *   const token = await TestLookupReporter.login(
 *     'http://localhost:8000', '<username>', '<password>'
 *   )
 */

import * as os from 'os'

import { resolveCiContext } from './ci-context'

// ── Constants ──────────────────────────────────────────────────────────────────
const BATCH_SIZE         = 50        // flush when buffer reaches this count
const BATCH_INTERVAL_MS  = 100       // flush at most every N ms
const MAX_BATCH_SIZE     = 1_000     // hard cap per HTTP call
const MAX_RETRIES        = 5
const RETRY_BASE_DELAY_MS = 500
const DEFAULT_TIMEOUT_MS  = 30_000
// Closing a session answers 409 + Retry-After while a batch is still being admitted.
const CLOSE_ATTEMPTS        = 10
const CLOSE_RETRY_DELAY_MS  = 1_000
const CLOSE_MAX_DELAY_MS    = 5_000

// ── Public Types ───────────────────────────────────────────────────────────────

export type TestStatus = 'PASSED' | 'FAILED' | 'SKIPPED' | 'BROKEN'
export type LogLevel   = 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR'

export interface ReporterConfig {
  /** TestLookup server URL, e.g. "http://localhost:8000" */
  baseUrl: string
  /**
   * JWT access token (from /api/v1/auth/login), sent as `Authorization:
   * Bearer`. A value with the `qai_` API-key prefix is sent as an API key.
   */
  token?: string
  /**
   * API key from Admin → Project → Streaming API keys, sent as `X-API-Key`.
   * Wins over `token` when both are set. One of the two is required.
   */
  apiKey?: string
  /** Target project UUID or name */
  projectId: string
  /** Human-readable label for this machine (default: os.hostname()) */
  clientName?: string
  /** Test framework name, e.g. "jest", "mocha", "vitest" (default: "javascript") */
  framework?: string
  /**
   * Default run-level suite identifier. Applied to every record() call that
   * doesn't supply its own suiteName. Pair with the matching config keys —
   * testlookup.suite (preferred) or testlookup.launch (fallback).
   */
  suiteName?: string
  /**
   * Default release this test run belongs to. Pair with testlookup.release /
   * TESTLOOKUP_RELEASE. When blank the server falls back to the project's
   * default release on session create.
   */
  releaseName?: string
  batchSize?: number
  batchIntervalMs?: number
  timeoutMs?: number
  /**
   * @deprecated Has no effect: Node's built-in fetch has no per-request TLS
   * switch. Start Node with `NODE_EXTRA_CA_CERTS=/path/ca.pem` to trust a
   * self-signed server (preferred), or `NODE_TLS_REJECT_UNAUTHORIZED=0` to
   * skip verification. Passing `false` logs a warning saying so.
   */
  verifySsl?: boolean
}

/**
 * Every key minted by Admin → Project → Streaming API keys starts with this. The server reads
 * API keys only from `X-API-Key`; sent as `Authorization: Bearer` a key is
 * decoded as a JWT and refused with 401.
 */
export const API_KEY_PREFIX = 'qai_'

/** The auth header for a credential pair: API key first, as in every SDK. */
export function authHeaders(token?: string, apiKey?: string): Record<string, string> {
  if (apiKey) return { 'X-API-Key': apiKey }
  if (token?.startsWith(API_KEY_PREFIX)) return { 'X-API-Key': token }
  if (token) return { Authorization: `Bearer ${token}` }
  return {}
}

// ── Redirects ─────────────────────────────────────────────────────────────────

const MAX_REDIRECTS = 5
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308])

type SdkRequest = Omit<RequestInit, 'headers'> & { headers?: Record<string, string> }

function redirectRefused(message: string): Error {
  const error = new Error(`[TestLookup] ${message} Set the TestLookup URL to the final URL of the server.`)
  error.name = 'TestLookupRedirectError'
  return error
}

/**
 * `fetch` that follows a redirect only when its target has the same scheme,
 * host and port as the configured endpoint, so a path or trailing-slash
 * redirect keeps working and the API key, the session token and the login form
 * never leave the configured server. Left to itself, fetch follows a redirect
 * to any host and re-sends custom headers (`X-API-Key`, `X-Session-Token`)
 * and, on a 307 / 308, the body.
 *
 * A redirect anywhere else throws, naming the other host. A runtime that hides
 * the target of a manual redirect (a browser: an opaque response with no
 * `Location`) throws too: it cannot be checked, so it is not followed.
 */
async function fetchSameOrigin(url: string, init: SdkRequest): Promise<Response> {
  const origin = new URL(url).origin
  let current = url
  let request: SdkRequest = { ...init, redirect: 'manual' }
  for (let hop = 0; ; hop++) {
    const resp = await fetch(current, request)
    if (resp.type === 'opaqueredirect') {
      throw redirectRefused(`${origin} answered with a redirect that this runtime does not let the SDK inspect, so it was not followed.`)
    }
    if (!REDIRECT_STATUSES.has(resp.status)) return resp
    const location = resp.headers?.get('Location')
    if (!location) return resp
    let target: URL
    try {
      target = new URL(location, current)
    } catch {
      throw redirectRefused(`${origin} answered with a redirect to an address that cannot be read, so it was not followed.`)
    }
    if (target.origin !== origin) {
      const where = target.origin === 'null' ? target.protocol : target.origin
      throw redirectRefused(
        `${origin} answered with a redirect to another host (${where}); the request and its credentials were not sent there.`,
      )
    }
    if (hop >= MAX_REDIRECTS) {
      throw redirectRefused(`${origin} answered with more than ${MAX_REDIRECTS} redirects in a row.`)
    }
    await resp.body?.cancel().catch(() => undefined)
    // What fetch itself does: a 303 (and a 301 / 302 answer to a POST) continues as a GET without the body.
    const method = (request.method ?? 'GET').toUpperCase()
    const becomesGet = resp.status === 303
      ? method !== 'GET' && method !== 'HEAD'
      : (resp.status === 301 || resp.status === 302) && method === 'POST'
    if (becomesGet) {
      const headers = { ...(request.headers ?? {}) }
      for (const name of Object.keys(headers)) {
        if (name.toLowerCase() === 'content-type') delete headers[name]
      }
      request = { ...request, method: 'GET', body: undefined, headers }
    }
    current = target.href
  }
}

export interface SessionOptions {
  buildNumber?: string
  runId?: string
  branch?: string
  commitHash?: string
  totalTests?: number
  machineId?: string
  /** Human-readable launch label (analogous to ReportPortal's rp.launch). */
  launchName?: string
  /** Per-session suite override (beats ReporterConfig.suiteName). */
  suiteName?: string
  /** Per-session release override (beats ReporterConfig.releaseName). */
  releaseName?: string
  /**
   * CI context (US-4.3b). Auto-detected from standard CI env vars (GitHub
   * Actions, GitLab CI, Jenkins, Azure DevOps, CircleCI) when omitted;
   * explicit values here — or TESTLOOKUP_CI_* env overrides — always win.
   */
  ciProvider?: string
  /** Repository as "org/name" (overrides auto-detection). */
  ciRepo?: string
  /** Pull/merge request number, >= 1 (overrides auto-detection). */
  prNumber?: number
  /** CI actor / triggering user (overrides auto-detection). */
  ciActor?: string
  /** CI run/job URL (overrides auto-detection). */
  ciRunUrl?: string
  metadata?: Record<string, unknown>
}

export interface RecordOptions {
  suiteName?: string
  className?: string
  error?: string
  stackTrace?: string
  tags?: string[]
  metadata?: Record<string, unknown>
  /**
   * Execution timing (EXEC-01), all optional. The event's ``timestamp_ms``
   * (taken when ``record`` is called) is the test's finish; ``startedAtMs`` is
   * when it started (epoch ms, setup included). Servers that predate these
   * fields ignore them.
   */
  startedAtMs?: number
  /** Fixture / before-hook time of this test, ms. */
  setupMs?: number
  /** The test body's own time, ms. */
  callMs?: number
  /** Fixture / after-hook time of this test, ms. */
  teardownMs?: number
  /** The parallel worker / runner slot that ran the test. */
  workerId?: string
}

export interface SessionStats {
  sent: number
  failed: number
}

// ── Internal Types ─────────────────────────────────────────────────────────────

interface LiveEvent {
  event_type: 'test_result' | 'log' | 'metric'
  test_name: string | null
  status: string | null
  duration_ms?: number
  timestamp_ms: number
  suite_name?: string
  class_name?: string
  error_message?: string
  stack_trace?: string
  tags?: string[]
  metadata?: Record<string, unknown>
  started_at_ms?: number
  setup_ms?: number
  call_ms?: number
  teardown_ms?: number
  worker_id?: string
}

/** A finite, non-negative millisecond figure as an integer; anything else is left out. */
function wholeMs(value: number | undefined): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.round(value) : undefined
}

/** Put the optional timing keys on a test_result event — only those that were given. */
function addTiming(event: LiveEvent, opts: RecordOptions): void {
  const startedAt = wholeMs(opts.startedAtMs)
  const setup = wholeMs(opts.setupMs)
  const call = wholeMs(opts.callMs)
  const teardown = wholeMs(opts.teardownMs)
  if (startedAt !== undefined) event.started_at_ms = startedAt
  if (setup !== undefined) event.setup_ms = setup
  if (call !== undefined) event.call_ms = call
  if (teardown !== undefined) event.teardown_ms = teardown
  if (opts.workerId) event.worker_id = String(opts.workerId).slice(0, 64)
}

interface SessionCreateResponse {
  session_id: string
  session_token: string
  run_id: string
  project_id: string
  expires_in: number
  created_at: string
}

/** Generate a browser- and Node-compatible RFC 4122 UUID for wire identity. */
function newProtocolId(): string {
  const cryptoApi = globalThis.crypto
  if (typeof cryptoApi?.randomUUID === 'function') return cryptoApi.randomUUID()
  if (!cryptoApi?.getRandomValues) {
    throw new Error('TestLookup requires Web Crypto to generate replay-safe batch IDs')
  }
  const bytes = cryptoApi.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

// ── TestLookupReporter ─────────────────────────────────────────────────────────

/**
 * Entry point for managing live execution sessions.
 *
 * One reporter instance can create multiple sessions sequentially or in parallel.
 */
export class TestLookupReporter {
  private readonly baseUrl: string
  private readonly authHeaders: Record<string, string>
  private readonly projectId: string
  private readonly clientName: string
  private readonly framework: string
  private readonly suiteName?: string
  private readonly releaseName?: string
  private readonly batchSize: number
  private readonly batchIntervalMs: number
  private readonly timeoutMs: number

  constructor(config: ReporterConfig) {
    if (!config.token && !config.apiKey) {
      throw new Error('TestLookupReporter needs an apiKey or a token')
    }
    if (config.verifySsl === false) {
      console.warn(
        '[TestLookup] verifySsl: false has no effect — Node\'s fetch has no per-request TLS switch. ' +
          'Start Node with NODE_EXTRA_CA_CERTS=/path/ca.pem (preferred) or NODE_TLS_REJECT_UNAUTHORIZED=0.',
      )
    }
    this.baseUrl        = config.baseUrl.replace(/\/$/, '')
    this.authHeaders    = authHeaders(config.token, config.apiKey)
    this.projectId      = config.projectId
    this.clientName     = config.clientName ?? os.hostname()
    this.framework      = config.framework  ?? 'javascript'
    this.suiteName      = config.suiteName
    this.releaseName    = config.releaseName
    this.batchSize      = Math.min(config.batchSize ?? BATCH_SIZE, MAX_BATCH_SIZE)
    this.batchIntervalMs = config.batchIntervalMs ?? BATCH_INTERVAL_MS
    this.timeoutMs      = config.timeoutMs ?? DEFAULT_TIMEOUT_MS
  }

  /** Register a new live session with the server and return a LiveSession object. */
  async startSession(opts: SessionOptions = {}): Promise<LiveSession> {
    // Per-session suite overrides the reporter-level default; either flows
    // both into the server payload (LiveSession.suite_name + TestRun) and
    // into the returned LiveSession as the record() default.
    const sessionSuite = opts.suiteName ?? this.suiteName
    // Per-session release wins; otherwise inherit testlookup.release /
    // TESTLOOKUP_RELEASE. Blank → server uses the project's default release.
    const sessionRelease = opts.releaseName ?? this.releaseName

    const payload: Record<string, unknown> = {
      project_id:  this.projectId,
      client_name: this.clientName,
      framework:   this.framework,
      machine_id:  opts.machineId ?? os.hostname(),
    }
    if (opts.buildNumber  != null) payload.build_number = opts.buildNumber
    if (opts.runId        != null) payload.run_id       = opts.runId
    if (opts.branch       != null) payload.branch       = opts.branch
    if (opts.commitHash   != null) payload.commit_hash  = opts.commitHash
    if (opts.totalTests   != null) payload.total_tests  = opts.totalTests
    if (opts.launchName   != null) payload.launch_name  = opts.launchName
    if (sessionSuite      != null) payload.suite_name   = sessionSuite
    if (sessionRelease    != null) payload.release_name = sessionRelease
    if (opts.metadata     != null) payload.metadata     = opts.metadata

    // CI context (US-4.3b): auto-detection < TESTLOOKUP_CI_* env overrides
    // < explicit SessionOptions values. Only defined fields are sent.
    const ciContext = resolveCiContext({
      ci_provider: opts.ciProvider,
      ci_repo:     opts.ciRepo,
      pr_number:   opts.prNumber,
      ci_actor:    opts.ciActor,
      ci_run_url:  opts.ciRunUrl,
    })
    for (const [field, value] of Object.entries(ciContext)) {
      if (value != null) payload[field] = value
    }

    const data = await this._fetch<SessionCreateResponse>('POST', '/api/v1/stream/sessions', payload)

    return new LiveSession({
      sessionId:     data.session_id,
      sessionToken:  data.session_token,
      runId:         data.run_id,
      baseUrl:       this.baseUrl,
      batchSize:     this.batchSize,
      batchIntervalMs: this.batchIntervalMs,
      timeoutMs:     this.timeoutMs,
      suiteName:     sessionSuite,
    })
  }

  /**
   * Mark a session as complete and trigger AI analysis pipeline.
   *
   * The server writes the run's totals only here. While a results batch is
   * still being admitted it answers 409 with ``Retry-After`` ("retry close"),
   * so that answer is retried, a bounded number of times; anything else is
   * logged once and never thrown.
   */
  async closeSession(sessionId: string): Promise<void> {
    for (let attempt = 1; ; attempt++) {
      try {
        await this._fetch<void>('DELETE', `/api/v1/stream/sessions/${sessionId}`)
        return
      } catch (err) {
        const typed = err as Error & { status?: number; retryAfterMs?: number }
        if (typed?.status !== 409 || attempt >= CLOSE_ATTEMPTS) {
          console.warn(`[TestLookup] Failed to close session ${sessionId}:`, err)
          return
        }
        const delay = Math.min(typed.retryAfterMs ?? CLOSE_RETRY_DELAY_MS, CLOSE_MAX_DELAY_MS)
        await new Promise((resolve) => setTimeout(resolve, delay))
      }
    }
  }

  /**
   * Convenience: obtain a JWT access token via username/password login.
   *
   *   const token = await TestLookupReporter.login(url, '<username>', '<password>')
   *
   * A redirect to another host is an error (the form is not sent there): pass
   * the server's final URL.
   */
  static async login(baseUrl: string, username: string, password: string): Promise<string> {
    const url  = baseUrl.replace(/\/$/, '') + '/api/v1/auth/login'
    const body = new URLSearchParams({ username, password })
    const resp = await fetchSameOrigin(url, {
      method:  'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body:    body.toString(),
    })
    if (!resp.ok) {
      const detail = await resp.text().catch(() => '')
      throw new Error(`Login failed (${resp.status}): ${detail}`)
    }
    const data = await resp.json() as { access_token: string }
    return data.access_token
  }

  // ── Private ────────────────────────────────────────────────────────────────

  private async _fetch<T>(method: string, path: string, body?: unknown): Promise<T> {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), this.timeoutMs)

    try {
      const resp = await fetchSameOrigin(this.baseUrl + path, {
        method,
        headers: {
          ...this.authHeaders,
          'Content-Type': 'application/json',
        },
        body:   body != null ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      })

      if (!resp.ok) {
        const detail = await resp.text().catch(() => '')
        const error = new Error(`TestLookup HTTP ${resp.status} ${path}: ${detail}`) as Error & {
          status?: number
          retryAfterMs?: number
        }
        error.status = resp.status
        const retryAfter = resp.headers?.get('Retry-After')
        if (retryAfter && /^\d+(\.\d+)?$/.test(retryAfter)) error.retryAfterMs = Number(retryAfter) * 1_000
        throw error
      }

      if (resp.status === 204) return undefined as T
      return resp.json() as Promise<T>
    } finally {
      clearTimeout(timer)
    }
  }
}

// ── LiveSession ───────────────────────────────────────────────────────────────

interface LiveSessionConfig {
  sessionId: string
  sessionToken: string
  runId: string
  baseUrl: string
  batchSize: number
  batchIntervalMs: number
  timeoutMs: number
  /**
   * Default suite applied to record() events that don't carry their own
   * suiteName — keeps every test on a run tagged with the run-level suite
   * resolved from testlookup.suite / testlookup.launch.
   */
  suiteName?: string
}

/**
 * An active test execution session.
 *
 * Call `record()`, `log()`, and `metric()` as your tests run.
 * Call `close()` when done to flush remaining events.
 * Then call `reporter.closeSession(session.sessionId)` to finalise.
 */
export class LiveSession {
  readonly sessionId: string
  readonly runId: string

  private readonly sessionToken: string
  private readonly baseUrl: string
  private readonly batchSize: number
  private readonly timeoutMs: number
  private readonly defaultSuiteName?: string
  private readonly buffer: LiveEvent[] = []
  private flushTimer: ReturnType<typeof setInterval> | null = null
  /** Every batch POST runs on this chain, one at a time, so ``close()`` can wait for one in flight. */
  private flushing: Promise<void> = Promise.resolve()
  private _stats = { sent: 0, failed: 0 }

  constructor(config: LiveSessionConfig) {
    this.sessionId    = config.sessionId
    this.sessionToken = config.sessionToken
    this.runId        = config.runId
    this.baseUrl      = config.baseUrl
    this.batchSize    = config.batchSize
    this.timeoutMs    = config.timeoutMs
    this.defaultSuiteName = config.suiteName

    // Background time-based flusher
    this.flushTimer = setInterval(() => {
      this._flushOnce().catch((e) =>
        console.debug('[TestLookup] flush error (non-fatal):', e),
      )
    }, config.batchIntervalMs)
  }

  // ── Public API ─────────────────────────────────────────────────────────────

  /**
   * Record a single test result.
   *
   * @param testName   Full test name / identifier
   * @param status     PASSED | FAILED | SKIPPED | BROKEN
   * @param durationMs Execution time in milliseconds
   */
  async record(
    testName: string,
    status: TestStatus,
    durationMs = 0,
    opts: RecordOptions = {},
  ): Promise<void> {
    const event: LiveEvent = {
      event_type:  'test_result',
      test_name:   testName,
      status:      status.toUpperCase(),
      duration_ms: durationMs,
      timestamp_ms: Date.now(),
    }
    // Per-record suiteName wins; otherwise inherit the session-level default
    // resolved from testlookup.suite / testlookup.launch via ReporterConfig.
    const effectiveSuite = opts.suiteName ?? this.defaultSuiteName
    if (effectiveSuite)  event.suite_name    = effectiveSuite
    if (opts.className)  event.class_name    = opts.className
    if (opts.error)      event.error_message = opts.error
    if (opts.stackTrace) event.stack_trace   = opts.stackTrace
    if (opts.tags?.length) event.tags        = opts.tags
    if (opts.metadata)   event.metadata      = opts.metadata
    addTiming(event, opts)

    this.buffer.push(event)
    if (this.buffer.length >= this.batchSize) {
      await this._flushOnce()
    }
  }

  /** Record a log line (not a test result). */
  async log(
    message: string,
    level: LogLevel = 'INFO',
    metadata?: Record<string, unknown>,
  ): Promise<void> {
    this.buffer.push({
      event_type:   'log',
      test_name:    null,
      status:       null,
      timestamp_ms: Date.now(),
      metadata:     { level, message, ...(metadata ?? {}) },
    })
  }

  /** Record a numeric metric (e.g. memory usage, P99 response time). */
  async metric(
    name: string,
    value: number,
    unit = '',
    metadata?: Record<string, unknown>,
  ): Promise<void> {
    this.buffer.push({
      event_type:   'metric',
      test_name:    name,
      status:       null,
      duration_ms:  Math.round(value),
      timestamp_ms: Date.now(),
      metadata:     { value, unit, ...(metadata ?? {}) },
    })
  }

  /**
   * Stop the background timer, wait for a batch it already sent, then flush the rest.
   *
   * The caller closes the session next. A batch still in flight at that moment
   * races the close: the server refuses the late batch, or answers the close
   * with 409, and the run misses those results. Vitest ends its run right after
   * its last result, which makes that window easy to hit.
   */
  async close(): Promise<void> {
    if (this.flushTimer != null) {
      clearInterval(this.flushTimer)
      this.flushTimer = null
    }
    await this._flushAll()
    console.debug(
      `[TestLookup] session ${this.sessionId.slice(0, 8)} closed: sent=${this._stats.sent} failed=${this._stats.failed}`,
    )
  }

  get stats(): SessionStats {
    return { ...this._stats }
  }

  // ── Internal ───────────────────────────────────────────────────────────────

  /** Queue ``step`` behind every earlier flush; a failure never breaks the chain. */
  private _serial(step: () => Promise<void>): Promise<void> {
    const next = this.flushing.then(step)
    this.flushing = next.catch(() => undefined)
    return next
  }

  private _flushOnce(): Promise<void> {
    return this._serial(async () => {
      if (this.buffer.length === 0) return
      const batch = this.buffer.splice(0, this.batchSize)
      await this._postBatch(batch)
    })
  }

  private _flushAll(): Promise<void> {
    return this._serial(async () => {
      while (this.buffer.length > 0) {
        const batch = this.buffer.splice(0, MAX_BATCH_SIZE)
        if (batch.length > 0) await this._postBatch(batch)
      }
    })
  }

  private async _postBatch(events: LiveEvent[]): Promise<void> {
    // Create the batch identity once, before retrying. The server derives each
    // stable event ID from this value and the event's list position.
    const payload = {
      session_id: this.sessionId,
      run_id:     this.runId,
      batch_id:   newProtocolId(),
      events,
    }

    for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), this.timeoutMs)

      try {
        const resp = await fetchSameOrigin(`${this.baseUrl}/api/v1/stream/events/batch`, {
          method:  'POST',
          headers: {
            'Content-Type':   'application/json',
            'X-Session-Token': this.sessionToken,
          },
          body:   JSON.stringify(payload),
          signal: controller.signal,
        })
        clearTimeout(timer)

        if (resp.status === 401) {
          console.error('[TestLookup] Session token rejected — stopping flush')
          this._stats.failed += events.length
          return
        }

        if (!resp.ok) {
          const httpError = new Error(`HTTP ${resp.status}`) as Error & {
            retryable?: boolean
            retryAfterMs?: number
          }
          httpError.retryable = resp.status === 429 || resp.status === 503 || resp.status >= 500
          const retryAfter = resp.headers?.get('Retry-After')
          if (retryAfter && /^\d+(\.\d+)?$/.test(retryAfter)) {
            httpError.retryAfterMs = Math.max(0, Number(retryAfter) * 1_000)
          }
          throw httpError
        }

        const data = await resp.json() as { accepted?: number }
        this._stats.sent += data.accepted ?? events.length
        return
      } catch (err: unknown) {
        clearTimeout(timer)
        const typedError = err as Error & { retryable?: boolean; retryAfterMs?: number }
        const isTransient =
          err instanceof TypeError ||
          typedError?.name === 'AbortError' ||
          typedError?.retryable === true

        const delay = typedError?.retryAfterMs ?? (
          RETRY_BASE_DELAY_MS * Math.pow(2, attempt - 1)
        )
        if (attempt === MAX_RETRIES || !isTransient) {
          console.error(
            `[TestLookup] Batch POST failed after ${attempt} attempt(s) (${events.length} events lost):`,
            err,
          )
          this._stats.failed += events.length
          return
        }
        console.warn(
          `[TestLookup] Batch POST attempt ${attempt} failed, retrying in ${delay}ms:`,
          (err as Error)?.message,
        )
        await new Promise((r) => setTimeout(r, delay))
      }
    }
  }
}
