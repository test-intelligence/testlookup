/**
 * Route → scope registry.
 *
 * Some pages cannot render their content unless exactly one project is pinned.
 * That is a legitimate design choice — API keys, integrations and retention
 * policies are per-project settings, and Flaky Coach analyses one project's
 * test history — but it collides with the app's DEFAULT state.
 *
 * `projectStore` defaults `activeProjectId` to `ALL_PROJECTS_ID`, and its own
 * comment explains why: before 2026-05-15 the default was `null`, and every
 * page gating on `!project && !isAllProjects` (Overview, Runs, Failures, Deep
 * Investigation) was unusable for a first-time user. That fix was right for
 * those pages. But six OTHER pages gate on the opposite condition —
 * `if (isAllProjects)` — so the default state is precisely the one they refuse
 * to render in, and every one of them tells the reader to go and use the top
 * bar.
 *
 * Reported as: from `/overview` with no project chosen, the "Flaky tests" KPI
 * card offers "Open flaky coach", and the destination shows nothing.
 *
 * Why a registry rather than fixing the one card
 * ----------------------------------------------
 * The knowledge "this destination needs a single project" lived only inside the
 * destination, so every LINK to it had to remember independently — and
 * `OverviewPage` did not. A registry moves that knowledge somewhere a link can
 * ask, and `ScopedLink` is the thing that asks. `routeScope.ratchet.test.ts`
 * then holds the registry to the code: a new project-gated page fails the suite
 * until it is declared here.
 *
 * Adding a route here does NOT gate it. It declares what is already true of the
 * page, so links and tests can reason about it.
 *
 * Issue 993 widened it from "needs one project" to all four things a number's
 * scope is made of: project, release, time window and suite. The top bar's
 * release is applied by some pages and silently not by others, and no page
 * said which; the table below is where that is now written down, once, for
 * the scope strip to read.
 */
import { ALL_PROJECTS_ID } from '@/store/projectStore'

export type RouteScope =
  /** Needs exactly one project pinned; renders a picker prompt otherwise. */
  | 'single-project'
  /** Works in All Projects mode (and in every other scope). */
  | 'any'

/** How a page uses the selected project. */
export type ProjectUse =
  /** Needs exactly one project; shows the picker prompt in All Projects. */
  | 'single'
  /** Follows the selection, All Projects included. */
  | 'any'
  /** Shows the same thing whatever is selected. */
  | 'none'
/** How a page uses the top bar's release. `part`: some of the page follows it. */
export type ReleaseUse = 'applied' | 'part' | 'none'
/** `shared`: the window every page shares (`timeWindowStore`). `own`: a window of the page's own. */
export type WindowUse = 'shared' | 'own' | 'none'
/**
 * Where a page keeps its suite filter. `local`: in the page, forgotten on
 * navigation. `page`: no filter, the page is about one suite (the path's).
 */
export type SuiteUse = 'address' | 'local' | 'page' | 'none'

export interface RouteDimensions {
  project: ProjectUse
  release: ReleaseUse
  window: WindowUse
  suite: SuiteUse
  /** The windows a `shared` page offers; the stored window is shown snapped to them. */
  windowOptions: readonly number[]
}

/**
 * What each routed page applies to its data: project, release, time window,
 * suite. One letter per dimension, in that order:
 *
 *   project  `1` single   `a` any       `-` none
 *   release  `r` applied  `p` part      `-` none
 *   window   `w` shared   `o` own       `-` none
 *   suite    `u` address  `l` local     `s` the page's own suite     `-` none
 *
 * Like the single-project list this table was grown from, it is a statement of
 * what the pages do today, not of what they should do. The scope strip
 * (`components/layout/ScopeStrip.tsx`) reads it to say, on every page, which
 * of the four the numbers on screen cover, and `routeScope.dimensions.ratchet.test.ts`
 * holds it to the page sources: a page that starts or stops reading the
 * release or the shared window, or a new route with no row here, fails the
 * suite until the row is right.
 *
 * `single` keeps its old meaning exactly: the page renders the shared "select
 * a project" prompt INSTEAD of its content while All Projects is active. Pages
 * that merely degrade (hiding one panel, disabling one action) are `a`: they
 * still render, so a link to them is not a broken promise. `/chat` needs one
 * project too but shows a prompt of its own, so it is `a` here.
 *
 * `r` against `p` is a judgement the ratchet cannot make (it can only tell
 * "reads the release" from "does not"): `p` is a page where a list or a tab
 * follows the release and the rest does not.
 *
 * A redirect has no row: it shows nothing of its own.
 */
const ROUTE_DIMENSIONS: Record<string, string> = {
  '/overview': 'arwl',
  '/runs': 'arwl',
  '/coverage': 'arwl',
  '/failures': 'arwl',
  // Trends holds 14 days on arrival (D-18); its picker reports what it shows.
  '/trends': 'arwl',
  // The chart's own days, kept in the page's address config.
  '/explore': 'aro-',
  '/reports/summary': 'arw-',
  '/suites/:suiteId': 'arws',
  '/release-gate': 'ar--',
  '/release-gate/:runId': 'ar--',
  // The list covers all releases until "This release" is switched on.
  '/defects': 'apwl',
  // The failures list follows the release; Approvals and Activity do not.
  '/my-failures': 'apw-',
  // Only the recent runs to pick from follow the release.
  '/agents': 'ap--',
  '/deep-investigate': 'ap-l',
  '/live': 'a-wl',
  '/value-metrics': 'a-w-',
  '/settings/audit': 'a-w-',
  '/suites': 'a---',
  '/search': 'a---',
  '/chat': 'a---',
  '/getting-started': 'a---',
  '/releases': 'a---',
  '/releases/:releaseId': 'a---',
  '/users': 'a---',
  '/test-management': 'a--u',
  '/runs/compare': 'a--u',
  '/runs/:runId': '---u',
  '/runs/:runId/tests/:testId': '----',
  '/canonical-test-cases/:canonicalId': '----',
  '/docs': '----',
  '/docs/:docId': '----',
  '/projects': '----',
  '/policies': '----',
  '/policies/:policyId': '----',
  '/mcp-approvals/:approvalId': '----',
  // A feed of "what happened" has no meaning across a tenant (ACT).
  '/activity': '1-w-',
  // Workflow definitions and their evaluation evidence are per project (E3.4).
  '/agents/workflows': '1---',
  // UX redesign P4: /flaky-coach redirects to /flaky (Flaky tests), which needs
  // one project as Flaky Coach did, over a fixed 30 days. /reviews redirects to
  // Inbox › Approvals, which renders in every scope.
  '/flaky': '1-o-',
  // UX redesign P5: ownership rules and team channels are per project; both
  // pages show the picker prompt in All Projects (they had a line of text).
  '/ownership': '1---',
  // W11 REL-09: a project's attribution rules; All Projects shows the picker prompt.
  '/releases/attribution-rules': '1---',
  '/settings': '----',
  '/settings/profile': '----',
  '/settings/my-notifications': 'a---',
  '/settings/my-api-keys': '----',
  '/settings/my-assistants': '----',
  '/settings/notifications': 'a---',
  '/settings/team-channels': '1---',
  '/settings/ai': '----',
  '/settings/review-gate': '----',
  '/settings/integrations': 'a---',
  '/settings/storage': '----',
  '/settings/sso': '----',
  '/settings/digests': 'a---',
  '/settings/integration-health': '----',
  '/settings/system-health': '----',
  '/settings/ai-eval': 'a---',
  '/settings/performance': '----',
  '/settings/seed-data': '----',
  '/settings/feature-flags': '----',
  '/settings/billing': '----',
  '/settings/api-keys': '1---',
  '/settings/github': '1---',
  '/settings/gitlab': '1---',
  '/settings/webhooks': '1---',
  '/settings/project-data': 'a---',
  '/settings/retention': '1---',
  // W23a TRND-03: a project's expected runs, over a fixed 14 days; All Projects shows the picker prompt.
  '/settings/expected-runs': '1-o-',
  // TM-6: a project's own test case fields and templates; All Projects shows the picker prompt.
  '/settings/test-case-fields': '1---',
  '/settings/mfa-policy': '----',
  '/settings/assistants': '----',
  '/settings/ai-agents': 'a---',
  '/settings/agent-activity': 'a---',
}

/** The windows a `shared` page offers when it names no set of its own. */
const DEFAULT_WINDOWS: readonly number[] = [1, 7, 14, 30, 90]
/** `shared` pages with another set (each page's own constant; the ratchet compares them). */
const WINDOW_OPTIONS: Record<string, readonly number[]> = {
  '/live': [1, 7, 14, 30],
  '/my-failures': [1, 7, 14, 30],
  '/defects': [7, 14, 30, 90],
  '/settings/audit': [7, 14, 30, 90],
  '/value-metrics': [7, 14, 30, 90, 365],
}

const PROJECT_USE: Record<string, ProjectUse> = { '1': 'single', a: 'any' }
const RELEASE_USE: Record<string, ReleaseUse> = { r: 'applied', p: 'part' }
const WINDOW_USE: Record<string, WindowUse> = { w: 'shared', o: 'own' }
const SUITE_USE: Record<string, SuiteUse> = { u: 'address', l: 'local', s: 'page' }

/** Every route with a row, for the ratchet and for anyone auditing the table. */
export const declaredRoutes = (): string[] => Object.keys(ROUTE_DIMENSIONS).sort()

/** The row's key for a path: the route itself, else the `:param` route it matches. */
function declaredRouteFor(pathname: string): string | null {
  const path = normalizeRoutePath(pathname)
  if (path in ROUTE_DIMENSIONS) return path
  const parts = path.split('/')
  // A static route was matched above, so React Router's ranking (static over
  // dynamic) holds: `/runs/compare` never reads `/runs/:runId`'s row.
  return (
    Object.keys(ROUTE_DIMENSIONS).find((route) => {
      const want = route.split('/')
      return want.length === parts.length && want.every((seg, i) => (seg[0] === ':' ? parts[i] !== '' : seg === parts[i]))
    }) ?? null
  )
}

/**
 * What the page at `pathname` applies, or `null` for a path with no row (a
 * redirect, a path that matches no route).
 */
export function routeDimensions(pathname: string): RouteDimensions | null {
  const route = declaredRouteFor(pathname)
  if (route === null) return null
  const [project, release, win, suite] = ROUTE_DIMENSIONS[route]
  return {
    project: PROJECT_USE[project] ?? 'none',
    release: RELEASE_USE[release] ?? 'none',
    window: WINDOW_USE[win] ?? 'none',
    suite: SUITE_USE[suite] ?? 'none',
    windowOptions: WINDOW_OPTIONS[route] ?? DEFAULT_WINDOWS,
  }
}

/**
 * Routes whose page renders a "select a project" prompt INSTEAD of its content
 * while All Projects is active: the rows whose project letter is `1`.
 *
 * Membership is not a judgement about what these pages ought to do — it is a
 * statement of what they currently do, verified by the ratchet test. Pages that
 * merely degrade (hiding one panel, disabling one action) are deliberately NOT
 * here: they still render, so a link to them is not a broken promise.
 */
const SINGLE_PROJECT_ROUTES: ReadonlySet<string> = new Set(
  Object.keys(ROUTE_DIMENSIONS).filter((route) => ROUTE_DIMENSIONS[route][0] === '1'),
)

/** The declared routes, for tests and for anyone auditing the list. */
export const singleProjectRoutes = (): string[] =>
  [...SINGLE_PROJECT_ROUTES].sort()

/**
 * Reduce a `to` value to the path the registry is keyed on.
 *
 * Call sites pass real link targets, which carry query strings and hashes
 * (`/test-management?tab=Test+Suites`) and are sometimes written without a
 * leading slash. Comparing those raw against the registry would silently miss,
 * and a scope check that silently misses is worse than none — it reads as
 * "reachable".
 */
export function normalizeRoutePath(to: string): string {
  const withoutFragment = to.split(/[?#]/)[0]
  const withLeadingSlash = withoutFragment.startsWith('/')
    ? withoutFragment
    : `/${withoutFragment}`
  // Collapse a trailing slash, but never reduce the root to an empty string.
  return withLeadingSlash.length > 1
    ? withLeadingSlash.replace(/\/+$/, '')
    : withLeadingSlash
}

/** What this destination requires. Unknown routes are `'any'` — the registry
 *  declares restrictions, so absence means unrestricted. */
export function routeScope(to: string): RouteScope {
  return SINGLE_PROJECT_ROUTES.has(normalizeRoutePath(to))
    ? 'single-project'
    : 'any'
}

/**
 * Can this destination show its content under the current project selection?
 *
 * `null` counts as unreachable alongside `ALL_PROJECTS_ID`: the store promotes
 * null to the sentinel on read, but a component can observe the pre-hydration
 * value, and answering "reachable" there would produce exactly the dead end
 * this registry exists to prevent.
 */
export function isRouteReachable(
  to: string,
  activeProjectId: string | null,
): boolean {
  if (routeScope(to) === 'any') return true
  return activeProjectId !== null && activeProjectId !== ALL_PROJECTS_ID
}
