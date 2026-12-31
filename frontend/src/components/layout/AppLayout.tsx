import { lazy, Suspense, useCallback, useRef, useState, useSyncExternalStore } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import Sidebar from './Sidebar'
import TopBar from './TopBar'
import { useSystemHealth } from '@/hooks/useSystemHealth'
import { useAuthStore } from '@/store/authStore'
import { isSettingsAreaPath } from './settingsRoutes'
import SectionTabs from './SectionTabs'
import { ChartAnnouncerProvider } from '@/components/charts/ChartAnnouncer'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { useHelpStore } from '@/store/helpStore'

// The drawer renders the documentation (react-markdown, Mermaid, every docs
// page): loaded the first time help opens, never in the shell's first load
// (the eager bundle budget).
const HelpDrawer = lazy(() => import('@/components/help/HelpDrawer'))
// Only the public read-only demo shows it; everyone else never downloads it.
const DemoBanner = lazy(() => import('./DemoBanner'))

// The scope strip's words, the route table it reads and the address sync
// (issue 993): loaded right after the shell's first render, never in it (the
// eager bundle budget). The line it fills is reserved below.
const ScopeStrip = lazy(() => import('./ScopeStrip'))
// Drawn only while a service is down. Its sentences stay out of the bundle fetched
// before the first render; `main.tsx` fetches the file just after it, so the banner
// does not depend on a download at the moment the backend stops answering.
const DegradedBanner = lazy(() => import('./DegradedBanner'))

// The settings sub-nav (UX redesign P5) and its groups' words: loaded on the
// first settings or admin page, never in the shell's first load (the budget).
const SettingsLayout = lazy(() => import('./SettingsLayout'))

/**
 * VIZ-106 (Wave 2.6, OD-9): below 1024 px the sidebar is a drawer. This is
 * Tailwind v4's own `max-lg:` query, so the elements that exist only in the
 * narrow shell (the menu button, the drawer's dialog role, its backdrop) come
 * and go at exactly the width where the `max-lg:` styling does. At 1024 px
 * and above the shell renders what it rendered before VIZ-106
 * (`AppLayout.desktop.test.tsx` holds that against origin/main's DOM).
 */
export const NARROW_SHELL_QUERY = '(width < 64rem)'

function subscribeNarrow(onChange: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const query = window.matchMedia(NARROW_SHELL_QUERY)
  query.addEventListener?.('change', onChange)
  return () => query.removeEventListener?.('change', onChange)
}

/** No matchMedia (jsdom, SSR): the desktop shell, the pre-VIZ-106 behaviour. */
function isNarrow(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia(NARROW_SHELL_QUERY).matches
}

/** The drawer's id, for the menu button's `aria-controls`. */
export const SHELL_NAV_ID = 'app-shell-navigation'

export default function AppLayout() {
  const mainRef = useRef<HTMLElement>(null)
  const narrow = useSyncExternalStore(subscribeNarrow, isNarrow, () => false)
  const [navOpen, setNavOpen] = useState(false)
  const location = useLocation()
  const helpOpen = useHelpStore((s) => s.topic !== null)
  // Set by the public demo's one-click sign-in; no request on any deployment.
  const demoMode = useAuthStore((s) => s.demoSession)
  // The health poll DegradedBanner runs (same SWR key: no extra request). On
  // the demo, an unreachable backend is the nightly rebuild: DemoBanner says so.
  const health = useSystemHealth()
  const backendUnreachable = health.isUnreachable
  // Every settings and admin page sits in the settings layout, keyed off the
  // route here, never per page (BUG-009: a per-page rule is one 14 of 23
  // pages forgot). It replaced the "Back to Settings" bar.
  const inSettings = isSettingsAreaPath(location.pathname)

  // The drawer closes on every navigation (a link inside it, the browser's
  // back button, a redirect) and when the window widens past 1024 px, where
  // the sidebar is the permanent column again. Adjusted while rendering, so
  // no frame shows the drawer over the page it navigated to.
  const [seenLocation, setSeenLocation] = useState(location.key)
  if (seenLocation !== location.key) {
    setSeenLocation(location.key)
    if (navOpen) setNavOpen(false)
  }
  if (!narrow && navOpen) setNavOpen(false)

  const closeNav = useCallback(() => setNavOpen(false), [])
  const toggleNav = useCallback(() => setNavOpen((open) => !open), [])
  const drawerOpen = narrow && navOpen

  return (
    <>
      <div className="flex h-screen overflow-hidden bg-[var(--color-bg)]">
        <a
          href="#main-content"
          className="btn-primary fixed left-4 top-4 z-[100] -translate-y-20 shadow-lg transition-transform focus:translate-y-0"
          onClick={() => mainRef.current?.focus()}
        >
          Skip to main content
        </a>
        {/* Below 1024 px only, while the drawer is open: a click beside the
            drawer closes it. Not a control of its own (Escape and the
            drawer's close button are), so hidden from assistive tech. */}
        {drawerOpen && (
          <div
            /* not-a-dialog: the drawer panel (Sidebar) carries role="dialog" and aria-modal. */
            data-shell-backdrop=""
            aria-hidden="true"
            // eslint-disable-next-line no-restricted-syntax -- a scrim dims whatever theme is under it: black at 50 % in every theme
            className="fixed inset-0 z-[45] bg-black/50 lg:hidden"
            onClick={closeNav}
          />
        )}
        <Sidebar drawer={narrow ? { open: navOpen, onClose: closeNav, id: SHELL_NAV_ID } : null} />
        <div className="flex flex-col flex-1 min-w-0 overflow-hidden">
          <TopBar navToggle={narrow ? { open: drawerOpen, onToggle: toggleNav, controls: SHELL_NAV_ID } : null} />
          {/* Issue 993: what the numbers on this page cover (project, release,
              window, suite), in one line on every page. The line is here from
              the first render (`min-h-8`), so nothing moves when the strip's
              chunk or a value arrives; a failed load leaves it empty. Only the
              line is here: its layout and words are in the chunk. */}
          <div data-scope-strip="" className="flex min-h-8 flex-shrink-0 border-b border-[var(--color-border)] bg-[var(--color-bg-card)]">
            <ErrorBoundary fallback={() => null}>
              <Suspense fallback={null}>
                <ScopeStrip />
              </Suspense>
            </ErrorBoundary>
          </div>
          {demoMode && (
            <Suspense fallback={null}>
              <DemoBanner refreshing={backendUnreachable} />
            </Suspense>
          )}
          {(health.isDegraded || backendUnreachable) && (
            <ErrorBoundary fallback={() => null}>
              <Suspense fallback={null}>
                <DegradedBanner demo={demoMode} />
              </Suspense>
            </ErrorBoundary>
          )}
          {/* `relative`: the scroll box is the containing block of the page's
              absolutely positioned descendants (every `sr-only` label, the chart
              announcer's live regions). Without it they are positioned against
              the document, which then scrolls past the shell into blank space. */}
          <main id="main-content" ref={mainRef} tabIndex={-1} className="relative flex-1 overflow-auto">
            {/* Single source of truth for page width: a centered, capped column
                with responsive side gutters. Every routed page inherits this via
                <Outlet />, so pages stay w-full and must NOT re-cap or re-center
                (see PageShell). px scales 16→24→32→40 as the viewport grows;
                py-6 preserves the old p-6 vertical padding. */}
            <div className="mx-auto w-full max-w-[1600px] px-4 py-6 sm:px-6 lg:px-8 xl:px-10">
              <SectionTabs />
              {/* VIZ-104 (Wave 2.5): the ONE page-level chart announcer, for
                  every routed page. Each ChartFrame reports its changes to it.
                  Without it a frame renders but never announces. No routed page
                  mounts a provider of its own (a second one would be a second
                  pair of live regions): the dev gallery pages that do sit
                  outside this layout. `AppLayout.announcer.test.tsx` holds both
                  facts. */}
              <ChartAnnouncerProvider>
                {inSettings ? (
                  <Suspense fallback={null}>
                    <SettingsLayout>
                      <Outlet />
                    </SettingsLayout>
                  </Suspense>
                ) : (
                  <Outlet />
                )}
              </ChartAnnouncerProvider>
            </div>
          </main>
          {/* Contextual help (UX redesign P1): beside the page, which keeps
              scrolling in `<main>`; the drawer reserves its width there. */}
          {helpOpen && (
            <Suspense fallback={null}>
              <HelpDrawer reserveSpaceIn={mainRef} />
            </Suspense>
          )}
        </div>
      </div>
    </>
  )
}
