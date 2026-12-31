/**
 * The scope strip (issue 993): what it says on each kind of page.
 *
 * The strip is the one place a reader checks what a number covers, so the
 * cases here are about it never overstating: a release that is selected but
 * not applied by the page reads "not filtered by release", not the release.
 * What each page applies comes from the route registry (`config/routeScope`),
 * whose ratchet holds the registry to the pages.
 */
import { act, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { declaredRoutes, routeDimensions } from '@/config/routeScope'
import { reportPageScope, usePageScopeStore } from '@/store/pageScopeStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { Project } from '@/types/projects'
import ScopeStrip from './ScopeStrip'
import { SCOPE_WORDS, windowWords } from './scopeWords'

const STOREFRONT = { id: 'aaaaaaaa-0000-4000-8000-000000000001', name: 'Storefront' } as Project
const RELEASE = 'dddddddd-0000-4000-8000-000000000004'

const mocked = vi.hoisted(() => ({ releaseCalls: [] as unknown[][] }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isAdmin: true }) }))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { error: vi.fn() }) }))
vi.mock('@/hooks/useReleases', () => ({
  useReleases: (...args: unknown[]) => {
    mocked.releaseCalls.push(args)
    return { data: { items: [{ id: 'dddddddd-0000-4000-8000-000000000004', name: '2.4.0' }], total: 1 } }
  },
}))

function show(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <div data-testid="strip">
        <ScopeStrip />
      </div>
    </MemoryRouter>,
  )
}

/** The strip as a reader reads it: one line of text. */
const line = () => screen.getByTestId('strip').textContent ?? ''
const slot = (name: string) => screen.getByTestId('strip').querySelector(`[data-scope="${name}"]`) as HTMLElement

function scope({ pinned = true, release = false, days = 30 } = {}) {
  useProjectStore.setState({
    projects: [STOREFRONT],
    activeProjectId: pinned ? STOREFRONT.id : ALL_PROJECTS_ID,
    activeProject: pinned ? STOREFRONT : null,
  })
  useReleaseStore.setState(release ? { activeReleaseId: RELEASE, scopedProjectId: STOREFRONT.id } : { activeReleaseId: null, scopedProjectId: null })
  useTimeWindowStore.setState({ days })
}

beforeEach(() => {
  mocked.releaseCalls.length = 0
  usePageScopeStore.setState({ windowDays: null, suite: null })
  scope()
})

describe('a page that applies all four', () => {
  it('names project, release, window and suite, each under its label, in that order', () => {
    scope({ release: true })
    show('/overview')
    expect(line()).toBe('Project:Storefront·Release:2.4.0·Window:Last 30 days·Suite:All suites')
    for (const name of ['project', 'release', 'window', 'suite']) {
      expect(slot(name).getAttribute('data-scope-applied')).toBe('true')
    }
  })

  it('with nothing narrowed it says so in words, not with blanks', () => {
    scope({ pinned: false })
    show('/overview')
    expect(line()).toBe('Project:All projects·Release:All releases·Window:Last 30 days·Suite:All suites')
  })

  it('labels are muted and values are in the text colour', () => {
    show('/overview')
    const [label, value] = Array.from(slot('project').children)
    expect(label.textContent).toBe('Project:')
    expect(label.className).not.toContain('--color-text)')
    expect(value.className).toContain('text-[var(--color-text)]')
  })
})

describe('a page that does not apply the release', () => {
  it('says "not filtered by release", whatever release is selected in the top bar', () => {
    scope({ release: true })
    show('/live')
    expect(within(slot('release')).getByText('not filtered by release')).toBeTruthy()
    expect(line()).not.toContain('2.4.0')
    expect(slot('release').getAttribute('data-scope-applied')).toBe('false')
    // Not in the value colour: it is a statement about the page, not a value.
    expect(slot('release').children[1].className).not.toContain('text-[var(--color-text)]')
  })

  it('the phrase is the issue own words, exactly', () => {
    expect(SCOPE_WORDS.releaseNotApplied).toBe('not filtered by release')
  })

  it('does not ask for the release list', () => {
    scope({ release: true })
    show('/live')
    expect(mocked.releaseCalls).toEqual([])
  })

  it('a page where only some panels apply it names the release and says so', () => {
    scope({ release: true })
    show('/defects')
    expect(slot('release').textContent).toBe('Release:2.4.0, parts of this page only')
  })
})

describe('the release it names is the one requests are scoped to', () => {
  it('reads the top bar list from its cache and never polls it', () => {
    scope({ release: true })
    show('/overview')
    expect(mocked.releaseCalls.length).toBeGreaterThan(0)
    for (const call of mocked.releaseCalls) expect(call).toEqual([undefined, { cached: true }])
  })

  it('in All Projects no release is applied, even with one left in the store', () => {
    scope({ pinned: false })
    useReleaseStore.setState({ activeReleaseId: RELEASE, scopedProjectId: STOREFRONT.id })
    show('/overview')
    expect(slot('release').textContent).toBe('Release:All releases')
  })

  it('the unattributed bucket has its name', () => {
    scope()
    useReleaseStore.setState({ activeReleaseId: 'unattributed', scopedProjectId: STOREFRONT.id })
    show('/overview')
    expect(slot('release').textContent).toBe('Release:Unattributed')
  })
})

describe('the project', () => {
  it('a page that needs one project says none is selected, in All Projects', () => {
    scope({ pinned: false })
    show('/activity')
    expect(slot('project').textContent).toBe('Project:none selected')
  })

  it('a page that does not use the project says so', () => {
    show('/runs/11111111-1111-4111-8111-111111111111')
    expect(slot('project').textContent).toBe('Project:not used on this page')
    expect(slot('project').getAttribute('data-scope-applied')).toBe('false')
  })
})

describe('the window', () => {
  it('is the one the page picker shows: a held or snapped value, not only the stored one', () => {
    scope({ days: 30 })
    show('/trends')
    expect(slot('window').textContent).toBe('Window:Last 30 days')
    // Trends opens on its own 14 days; its picker reports what it draws.
    let withdraw = () => {}
    act(() => {
      withdraw = reportPageScope({ windowDays: 14 })
    })
    expect(slot('window').textContent).toBe('Window:Last 14 days')
    act(() => withdraw())
    expect(slot('window').textContent).toBe('Window:Last 30 days')
  })

  it('before the page reports, the stored window is snapped to the page options, as the page snaps it', () => {
    scope({ days: 90 })
    show('/live')
    expect(routeDimensions('/live')?.windowOptions).toEqual([1, 7, 14, 30])
    expect(slot('window').textContent).toBe('Window:Last 30 days')
  })

  it('one day reads as 24 hours', () => {
    expect(windowWords(1)).toBe('Last 24 hours')
    expect(windowWords(7)).toBe('Last 7 days')
  })

  it('a page with its own window control says the window is set on the page', () => {
    show('/flaky')
    expect(slot('window').textContent).toBe('Window:set on this page')
    expect(slot('window').getAttribute('data-scope-applied')).toBe('false')
  })

  it('a page with no window says so', () => {
    show('/release-gate')
    expect(slot('window').textContent).toBe('Window:not used on this page')
  })
})

describe('the suite', () => {
  it('is read from the address where the page keeps it there', () => {
    show('/test-management?suite=checkout-api')
    expect(slot('suite').textContent).toBe('Suite:checkout-api')
  })

  it('is what the page filter reports where the page keeps it itself', () => {
    show('/runs')
    expect(slot('suite').textContent).toBe('Suite:All suites')
    act(() => {
      reportPageScope({ suite: 'smoke' })
    })
    expect(slot('suite').textContent).toBe('Suite:smoke')
  })

  it('a suite own page says it is that suite', () => {
    show('/suites/checkout-api')
    expect(slot('suite').textContent).toBe('Suite:the suite on this page')
  })

  it('a page with no suite filter says so', () => {
    show('/explore')
    expect(slot('suite').textContent).toBe('Suite:not used on this page')
  })
})

describe('a page that applies none of the four', () => {
  it.each(['/settings/profile', '/projects', '/docs', '/no-such-page'])('%s says so in one sentence', (path) => {
    scope({ release: true })
    show(path)
    expect(line()).toBe('This page is not filtered by release, project, time window or suite.')
    expect(line()).toContain('not filtered by release')
  })
})

describe('every routed page', () => {
  it('states the release or says "not filtered by release", and never shows an empty slot', () => {
    scope({ release: true })
    const routes = declaredRoutes()
    expect(routes.length).toBeGreaterThan(60)
    for (const route of routes) {
      const path = route.replace(/:\w+/g, 'x1')
      const view = show(path)
      const text = line()
      const applied = routeDimensions(path)?.release !== 'none'
      expect(text.includes('2.4.0'), `${route}: names the release`).toBe(applied)
      expect(text.includes('not filtered by release'), `${route}: says it is not filtered`).toBe(!applied)
      for (const value of view.container.querySelectorAll('[data-scope] > :last-child')) {
        expect(value.textContent?.trim(), `${route}: an empty value`).not.toBe('')
      }
      view.unmount()
    }
  })
})

describe('where the strip is', () => {
  const sources = import.meta.glob(['../../App.tsx', '../../**/*.tsx', '!../../**/*.test.tsx'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>

  it('only the app shell mounts it, so the bare pages (sign-in, the approval page, password reset) never show it', () => {
    const mounts = Object.keys(sources).filter((file) => /<ScopeStrip\b/.test(sources[file]))
    expect(mounts).toEqual(['./AppLayout.tsx'])

    const app = sources['../../App.tsx']
    const shell = app.indexOf('<Route path="/*" element={<AppLayout />}>')
    expect(shell).toBeGreaterThan(0)
    // Declared before the shell's route, as its siblings and never inside it.
    for (const bare of ['/login', '/sso/callback', '/accept-invite', '/forgot-password', '/reset-password', '/oauth/authorize']) {
      const at = app.indexOf(`<Route path="${bare}"`)
      expect(at, `${bare} is routed`).toBeGreaterThan(0)
      expect(at, `${bare} is outside the shell`).toBeLessThan(shell)
    }
  })

  it('sits directly under the top bar, in a line that is there before the strip loads', () => {
    const layout = sources['./AppLayout.tsx']
    const bar = layout.indexOf('<TopBar ')
    const line = layout.indexOf('data-scope-strip')
    const page = layout.indexOf('id="main-content"')
    expect(bar).toBeGreaterThan(0)
    expect(line).toBeGreaterThan(bar)
    expect(page).toBeGreaterThan(line)
    // The height is reserved by the shell itself, not by the lazy chunk.
    expect(layout.slice(line, line + 200)).toContain('min-h-8')
    expect(layout).toContain("lazy(() => import('./ScopeStrip'))")
  })
})
