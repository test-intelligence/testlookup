/**
 * The route → scope registry.
 *
 * The bug this exists to stop: a link offered from a state in which its
 * destination cannot show anything. `OverviewPage` linked to `/flaky-coach`
 * from a card holding a cross-project count, while All Projects — the app's
 * DEFAULT selection — is exactly the state that page refuses to render in.
 *
 * Most of these cases are about `normalizeRoutePath`, because a scope check
 * that silently fails to match reads as "reachable", which is the original bug
 * with an extra step.
 */
import { describe, expect, it } from 'vitest'
import { ALL_PROJECTS_ID } from '@/store/projectStore'
import {
  isRouteReachable,
  normalizeRoutePath,
  routeScope,
  singleProjectRoutes,
} from './routeScope'

const A_PROJECT = 'aaaaaaaa-0000-0000-0000-000000000001'

describe('routeScope', () => {
  it('reports the declared routes as single-project', () => {
    for (const route of singleProjectRoutes()) {
      expect(routeScope(route), `${route} lost its declaration`).toBe(
        'single-project',
      )
    }
  })

  it('treats an undeclared route as unrestricted', () => {
    // Absence means unrestricted, deliberately: the registry declares
    // restrictions. The alternative — defaulting to restricted — would put a
    // "pick a project" qualifier on every link in the app.
    expect(routeScope('/runs')).toBe('any')
    expect(routeScope('/coverage')).toBe('any')
    expect(routeScope('/a-page-that-does-not-exist')).toBe('any')
  })

  it('names the eleven pages that gate on All Projects and no others', () => {
    // A literal list, so widening the registry is a decision someone makes
    // rather than a side effect. The ratchet test proves this list matches the
    // code; this one proves it matches intent.
    expect(singleProjectRoutes()).toEqual([
      // /activity joined in the Activity ledger epic (ACT): a feed of "what
      // happened" has no meaning across a tenant, so the page renders the
      // project picker prompt in All Projects mode.
      '/activity',
      // /agents/workflows joined in E3.4: workflow definitions and their
      // evaluation evidence are project-scoped.
      '/agents/workflows',
      // UX redesign P4: Flaky tests (/flaky) replaces /flaky-coach. /reviews
      // left the list: it redirects to Inbox › Approvals, whose tab still
      // asks for one project in All Projects mode (the page itself does not).
      '/flaky',
      // UX redesign P5: ownership rules and team channels are per project;
      // both pages show the picker prompt (they had a line of text).
      '/ownership',
      // W11 REL-09: a project's attribution rules; the page shows the picker prompt.
      '/releases/attribution-rules',
      '/settings/api-keys',
      // W23a TRND-03: a project's expected run cadences; the page shows the picker prompt.
      '/settings/expected-runs',
      '/settings/github',
      '/settings/gitlab',
      '/settings/retention',
      '/settings/team-channels',
      // TM-6: a project's own test case fields and templates; the page shows the picker prompt.
      '/settings/test-case-fields',
      '/settings/webhooks',
    ])
  })
})

describe('normalizeRoutePath', () => {
  it('ignores a query string', () => {
    // Real call sites carry them — `/test-management?tab=Test+Suites`. Matching
    // raw would miss every parameterised link.
    expect(normalizeRoutePath('/flaky?days=30')).toBe('/flaky')
    expect(routeScope('/flaky?days=30')).toBe('single-project')
  })

  it('ignores a fragment', () => {
    expect(normalizeRoutePath('/settings/retention#purge')).toBe(
      '/settings/retention',
    )
    expect(routeScope('/settings/retention#purge')).toBe('single-project')
  })

  it('adds a missing leading slash', () => {
    expect(normalizeRoutePath('flaky')).toBe('/flaky')
    expect(routeScope('flaky')).toBe('single-project')
  })

  it('drops a trailing slash without eating the root', () => {
    expect(normalizeRoutePath('/flaky/')).toBe('/flaky')
    expect(normalizeRoutePath('/')).toBe('/')
  })

  it('does not match a route that merely starts the same', () => {
    // `/settings/github-actions` is a different page. Prefix matching here
    // would put a scope qualifier on links that do not need one.
    expect(routeScope('/settings/github-actions')).toBe('any')
    expect(routeScope('/flaky-coach-archive')).toBe('any')
  })
})

describe('isRouteReachable', () => {
  it('lets any scope reach an unrestricted route', () => {
    expect(isRouteReachable('/runs', ALL_PROJECTS_ID)).toBe(true)
    expect(isRouteReachable('/runs', null)).toBe(true)
    expect(isRouteReachable('/runs', A_PROJECT)).toBe(true)
  })

  it('refuses a single-project route while All Projects is active', () => {
    // The reported bug, as one assertion.
    expect(isRouteReachable('/flaky', ALL_PROJECTS_ID)).toBe(false)
  })

  it('refuses a single-project route when nothing is selected', () => {
    // The store promotes null to the sentinel on read, but a component can
    // observe the pre-hydration value. Answering "reachable" there produces
    // exactly the dead end this registry exists to prevent.
    expect(isRouteReachable('/flaky', null)).toBe(false)
  })

  it('allows a single-project route once one project is pinned', () => {
    expect(isRouteReachable('/flaky', A_PROJECT)).toBe(true)
  })
})
