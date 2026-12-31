import { lazy, Suspense, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { BookOpen, ChartLine, CircleHelp, LifeBuoy, ListChecks, PanelRightOpen, Rocket } from 'lucide-react'
import { HeaderPopover } from '@/components/ui/HeaderPopover'
import { openHelp } from '@/store/helpStore'
import { ErrorBoundary } from '@/components/ErrorBoundary'

// Build details are shown only inside the open menu. Keep their clipboard and
// identity formatting code out of the bundle fetched before the first render.
const AppVersionBadge = lazy(() => import('./AppVersionBadge'))

const ITEM =
  'flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] transition-colors'

const LINKS = [
  { to: '/getting-started', label: 'Getting started', icon: Rocket },
  // The task recipes by role: the one task-based page of the guide (issue 997).
  { to: '/docs/workflows', label: 'Step-by-step workflows', icon: ListChecks },
  { to: '/docs', label: 'Documentation', icon: BookOpen },
  { to: '/docs/charts', label: 'Chart guide', icon: ChartLine },
  { to: '/docs/troubleshooting', label: 'Troubleshooting', icon: LifeBuoy },
] as const

/**
 * The top bar's **?** (UX redesign P1): help for the page in front of you,
 * then the guides that left the sidebar, then which build this is (with
 * one-click copy for a bug report, moved here from the sidebar footer).
 */
export default function HelpMenu() {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const { pathname } = useLocation()

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        type="button"
        data-help-menu=""
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Help"
        title="Help"
        onClick={() => setOpen((v) => !v)}
        className="p-2 rounded-lg text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-secondary)] transition-colors"
      >
        <CircleHelp className="w-5 h-5" aria-hidden="true" />
      </button>
      <HeaderPopover anchorRef={triggerRef} open={open} onClose={() => setOpen(false)} width={240} ariaLabel="Help">
        <div className="py-1">
          <button
            type="button"
            role="menuitem"
            data-help-this-page=""
            className={ITEM}
            onClick={() => {
              setOpen(false)
              // The route-to-topic map is needed only on this click. Imported
              // here, it stays out of the eager bundle every route downloads
              // (scripts/check-bundle-budget.mjs); the pages that use it are lazy.
              void import('@/components/help/helpTopics').then(({ helpTopicFor }) => {
                const { topic, anchor } = helpTopicFor(pathname)
                openHelp(topic, anchor)
              })
            }}
          >
            <PanelRightOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
            Help for this page
          </button>
          <div className="my-1 border-t border-[var(--color-border)]" />
          {LINKS.map(({ to, label, icon: Icon }) => (
            <Link key={to} to={to} role="menuitem" className={ITEM} onClick={() => setOpen(false)}>
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              {label}
            </Link>
          ))}
          {/* `empty:hidden`: the badge renders nothing until the backend has
              reported a version, and an empty footer is a dangling rule. */}
          <div data-help-build="" className="mt-1 border-t border-[var(--color-border)] px-0 pb-1 pt-1.5 empty:hidden">
            <ErrorBoundary fallback={() => null}>
              <Suspense fallback={null}>
                <AppVersionBadge />
              </Suspense>
            </ErrorBoundary>
          </div>
        </div>
      </HeaderPopover>
    </div>
  )
}
