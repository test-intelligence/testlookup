/**
 * What the signed-out specs share (`tests/ci-e2e/auth-*.spec.ts`): the pages a person reaches WITHOUT a session
 * (`/login`, `/accept-invite`, `/forgot-password`, `/reset-password/confirm`, `/sso/callback`).
 *
 * `openProductionPage` cannot open them: it seeds a signed-in session first, and a public page that finds one behaves
 * differently (or is never reached). This opens a page with NO stored session through the same fail-closed router
 * (`mockApi`): an unmocked request fails the test by name, and nothing leaves the dev server.
 *
 * A sign-in that succeeds lands in the app shell, which then reads a dozen endpoints of its own. Those belong to the
 * shell's specs, so `signedInShell` answers them with what an account with no project and no data reads; a spec lists
 * it LAST, after the handlers it is about.
 */
import { expect, type Page } from '@playwright/test'
import {
  assertHermetic, mockApi, respond, stillMotion, watchPageErrors,
  type ApiHandlers, type MockedApi,
} from './production-pages'

export { assertHermetic, respond }

export const PUBLIC_VIEWPORT = { viewport: { width: 1280, height: 800 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' as const }

export const ACCOUNT = {
  id: '00000000-0000-4000-8000-0000000000a1',
  email: 'dana@example.test',
  username: 'dana',
  full_name: 'Dana Whitfield',
  role: 'QA_ENGINEER',
  is_active: true,
  must_change_password: false,
  avatar_color: null,
}

export const TOKENS = {
  access_token: 'access-after-sign-in', refresh_token: 'refresh-after-sign-in', token_type: 'bearer',
  expires_in: 1800, must_change_password: false,
}

/** What the sign-in page reads before anyone types: no SSO, no self-registration, mail configured, not the demo. */
export const SIGN_IN_PAGE: ApiHandlers = [
  ['/api/v1/sso/status', () => ({ sso_enabled: false, has_active_config: false, enforcement_mode: 'OPTIONAL', display_name: null })],
  ['/api/v1/auth/options', () => ({ registration_enabled: false, password_reset_email: true, demo_mode: false })],
]

/** Every write a spec's handlers saw, in order: `POST /path` and its body (JSON, or the form fields of a sign-in). */
export interface Write { line: string; body: unknown }

/** A handler that records the write and answers with `answer(body, nth)` (`nth` counts from 1, per handler). */
export function recording(writes: Write[], answer: (body: unknown, nth: number) => unknown) {
  let nth = 0
  return ({ route, method, path }: { route: { request(): { postData(): string | null; headers(): Record<string, string> } }; method: string; path: string }) => {
    const request = route.request()
    const raw = request.postData()
    const form = (request.headers()['content-type'] ?? '').includes('application/x-www-form-urlencoded')
    const body = raw == null || raw === '' ? null : form ? Object.fromEntries(new URLSearchParams(raw)) : JSON.parse(raw)
    writes.push({ line: `${method} ${path}`, body })
    nth += 1
    return answer(body, nth)
  }
}

/**
 * The shell's own reads after a sign-in, for an account with no project: enough for Overview to draw its first-run
 * state without an unmocked request. Deliberately broad (`/api/v1/...` → an empty list): these specs end at "the
 * session is stored and the shell opened", and the shell's content has its own specs.
 */
export const signedInShell = (me: unknown = ACCOUNT): ApiHandlers => [
  ['/api/v1/auth/me', () => me],
  ['/api/v1/projects', () => []],
  [/^\/api\/v1\/.*(unread-count|\/count)$/, () => ({ unread: 0, count: 0 })],
  [/^\/api\/v1\//, () => []],
]

export interface OpenedPublicPage { api: MockedApi; errors: string[] }

/** Open `path` signed out. `me` is what `GET /auth/me` answers once a spec's sign-in has produced a token. */
export async function openSignedOut(page: Page, path: string, handlers: ApiHandlers, me: unknown = ACCOUNT): Promise<OpenedPublicPage> {
  const errors = watchPageErrors(page)
  await stillMotion(page)
  const api = await mockApi(page, me, handlers)
  await page.goto(path)
  return { api, errors }
}

/** The session the browser stored (`auth-storage`), or null when signed out. */
export async function storedSession(page: Page): Promise<{ token: string | null; refreshToken: string | null; username: string | null; isAuthenticated: boolean } | null> {
  return page.evaluate(() => {
    const raw = localStorage.getItem('auth-storage')
    if (!raw) return null
    const state = (JSON.parse(raw) as { state?: { token?: string | null; refreshToken?: string | null; user?: { username?: string } | null; isAuthenticated?: boolean } }).state
    if (!state) return null
    return {
      token: state.token ?? null, refreshToken: state.refreshToken ?? null,
      username: state.user?.username ?? null, isAuthenticated: state.isAuthenticated === true,
    }
  })
}

/** Nobody is signed in: no token stored (the store may have written its empty record). */
export async function expectSignedOut(page: Page) {
  const session = await storedSession(page)
  expect(session?.token ?? null, 'a token was stored').toBeNull()
  expect(session?.isAuthenticated ?? false, 'the browser thinks someone is signed in').toBe(false)
}

/** A one-time token is gone from the address bar (it rode in the fragment and is read once). */
export async function expectNoTokenInAddress(page: Page, secret: string) {
  await expect.poll(() => page.url(), 'the address bar still shows the one-time token').not.toContain(secret)
  const entries = await page.evaluate(() => window.history.length)
  expect(entries, 'the token page pushed history entries (Back would return to the token)').toBeLessThanOrEqual(2)
}
