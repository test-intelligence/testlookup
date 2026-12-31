import { createContext, useEffect, useLayoutEffect } from 'react'
import { useLocation } from 'react-router-dom'

/**
 * The brand suffix every in-app tab title carries, and the standalone fallback
 * when a page has no title of its own. Kept short on purpose: this is the
 * per-tab label a self-hoster reads in a crowded browser window, not the
 * marketing tagline in `index.html` — a full "TestLookup — Instant Answers from
 * Your Test Results" repeated across ten open tabs is noise, not a label.
 */
export const BASE_DOCUMENT_TITLE = 'TestLookup'

/**
 * Compose the `document.title` for a page from its heading.
 *
 * Pure so the format is unit-testable without touching the DOM. A blank or
 * whitespace-only page title collapses to {@link BASE_DOCUMENT_TITLE} rather
 * than rendering a stray "· TestLookup" with nothing before the separator.
 */
export function formatDocumentTitle(pageTitle?: string): string {
  const trimmed = pageTitle?.trim()
  return trimmed ? `${trimmed} · ${BASE_DOCUMENT_TITLE}` : BASE_DOCUMENT_TITLE
}

/**
 * Set the browser-tab title for the current page.
 *
 * Every routed page in the app renders through a single static
 * `<title>TestLookup — …</title>` from `index.html`, so before this hook every
 * tab read identically: a self-hoster with Failures, the Release Gate and the
 * Docs open in three tabs could not tell them apart, and every bookmark and
 * history entry carried the same label. Driving `document.title` off the page
 * heading gives each route a distinct, shareable tab title with no per-page
 * bookkeeping to keep in sync — the heading a page already shows IS its title.
 *
 * Deliberately does not restore a previous title on unmount: during a route
 * change the outgoing page unmounts before the incoming one mounts, so a
 * restore-on-unmount would flash the base title between every navigation. The
 * next page's heading overwrites it instead; a page with no heading simply
 * keeps the last title, which is a strictly better default than the old
 * always-identical one.
 */
export const DocumentTitleRouteKeyContext = createContext('')

export function useDocumentTitle(pageTitle?: string, routeKey = ''): void {
  useEffect(() => {
    if (typeof document === 'undefined') return
    document.title = formatDocumentTitle(pageTitle)
  }, [pageTitle, routeKey])
}

/**
 * The name of every page, by its address: what the browser tab reads before the page has drawn.
 *
 * One name per destination (issue 991): a page's name is the label of the link that leads to it. That is
 * the sidebar item (`navConfig.ts`), else the section tab, else the Admin item (`settingsNav.ts`), else
 * the Help menu entry or the button; the page's own heading (`PageHeader title`) says the same words, and
 * `PageHeader` then sets the tab title from that heading. `routeNames.test.ts` holds the three to each
 * other for every route in `App.tsx`, so a renamed label fails until the heading and this table follow.
 * The words are repeated here, not imported: this file is in the first bundle and `settingsNav.ts` is not.
 *
 * The legacy paths that only redirect (`/intelligence`, `/flaky-coach`, `/quarantine`, `/reviews`,
 * `/coverage/suite`, `/runs/:id/intelligence`, `/agents/run/:id`, `/deep-investigate/:id`, see
 * routing/legacyRedirects) carry no title: the page they land on sets its own before paint.
 */
export const ROUTE_TITLES: Readonly<Record<string, string>> = {
  // Outside the app's navigation: no label leads here.
  '/login': 'Login', '/reset-password': 'Reset Password', '/oauth/authorize': 'Connect an assistant',
  // The sidebar's items and their section tabs.
  '/overview': 'Home', '/my-failures': 'Inbox',
  '/runs': 'Runs', '/live': 'Live', '/runs/compare': 'Compare',
  '/failures': 'Failures', '/defects': 'Defects', '/deep-investigate': 'Root cause',
  '/flaky': 'Flaky tests',
  '/trends': 'Trends', '/coverage': 'Coverage', '/explore': 'Explorer',
  '/suites': 'Suites', '/test-management': 'Test cases',
  '/reports/summary': 'Reports', '/value-metrics': 'Value',
  '/release-gate': 'Run gate', '/releases': 'Releases', '/policies': 'Gate policies',
  '/chat': 'Ask AI', '/settings': 'Admin',
  // The Help menu, the top bar's search box, and a button on Releases.
  '/getting-started': 'Getting started', '/docs': 'Documentation', '/search': 'Search',
  '/releases/attribution-rules': 'Attribution rules',
  // Admin, group by group.
  '/settings/profile': 'Profile', '/settings/my-notifications': 'My notifications',
  '/settings/my-api-keys': 'My API keys', '/settings/my-assistants': 'My assistants',
  '/projects': 'Projects', '/ownership': 'Ownership', '/settings/team-channels': 'Team channels',
  '/settings/api-keys': 'Streaming API keys', '/settings/retention': 'Retention & purge',
  '/settings/expected-runs': 'Expected runs', '/settings/test-case-fields': 'Test case fields',
  '/settings/project-data': 'Project data',
  '/settings/integrations': 'Integrations', '/settings/github': 'GitHub', '/settings/gitlab': 'GitLab',
  '/settings/webhooks': 'Outbound webhooks', '/settings/notifications': 'Email (SMTP) & channels',
  '/settings/digests': 'Digests & views', '/settings/integration-health': 'Integration health',
  '/settings/ai': 'AI configuration', '/settings/ai-agents': 'AI agents', '/settings/review-gate': 'Review gate',
  '/agents/workflows': 'Workflow editor', '/agents': 'Pipeline runs',
  '/settings/agent-activity': 'Agent activity', '/settings/ai-eval': 'AI evaluation',
  '/settings/billing': 'LLM cost budget',
  '/users': 'Users', '/settings/sso': 'SSO & identity', '/settings/mfa-policy': 'MFA & lockout',
  '/settings/assistants': 'Connected assistants', '/settings/audit': 'Audit dashboard', '/activity': 'Activity log',
  '/settings/system-health': 'System health', '/settings/storage': 'Data & storage',
  '/settings/performance': 'Performance', '/settings/feature-flags': 'Feature flags',
  '/settings/seed-data': 'Seed data',
}

/**
 * Pages that show ONE thing. Such a page is titled by the thing it shows (the run's name, the suite's
 * name, the test's name) once it has loaded; until then, and in the tab before the page draws, the title
 * is the kind of thing, in the singular. A page that is its list with one row opened (a release on
 * Releases, a run on Run gate) keeps the list's name.
 */
export const DETAIL_ROUTE_TITLES: readonly (readonly [RegExp, string])[] = [
  [/^\/docs\/[^/]+$/, 'Documentation'],
  [/^\/runs\/[^/]+\/tests\/[^/]+$/, 'Test result'],
  [/^\/runs\/[^/]+$/, 'Run'],
  [/^\/suites\/[^/]+$/, 'Suite'],
  [/^\/canonical-test-cases\/[^/]+$/, 'Test'],
  [/^\/release-gate\/[^/]+$/, 'Run gate'],
  [/^\/releases\/[^/]+$/, 'Releases'],
  [/^\/policies\/[^/]+$/, 'Gate policy'],
  [/^\/mcp-approvals\/[^/]+$/, 'Approve a request from your assistant'],
]

export function routeDocumentTitle(pathname: string): string {
  const path = pathname.length > 1 ? pathname.replace(/\/$/, '') : pathname
  if (ROUTE_TITLES[path]) return ROUTE_TITLES[path]
  return DETAIL_ROUTE_TITLES.find(([pattern]) => pattern.test(path))?.[1] ?? BASE_DOCUMENT_TITLE
}

/** Establish a title for every route before paint; page headings may refine it. */
export function useRouteDocumentTitle(): string {
  const { pathname } = useLocation()
  useLayoutEffect(() => {
    if (typeof document === 'undefined') return
    document.title = formatDocumentTitle(routeDocumentTitle(pathname))
  }, [pathname])
  return pathname
}
