import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { Search, Bell, BellRing, CheckCircle, Menu, UserCircle2, XCircle } from 'lucide-react'
import { useNavigate, Link } from 'react-router-dom'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { ReleasePicker } from './ReleasePicker'
import { useAuthStore } from '@/store/authStore'
import { usePermissions } from '@/hooks/usePermissions'
import { LogOut } from 'lucide-react'
import { useUnreadCount, useNotificationHistory, invalidateNotifications } from '@/hooks/useNotifications'
import { notificationService } from '@/services/notificationService'
import ThemePicker from '@/components/ui/ThemePicker'
import PresentationToggle from '@/components/ui/PresentationToggle'
import HelpMenu from './HelpMenu'
import { HeaderPopover } from '@/components/ui/HeaderPopover'
import { formatCompactDateTime } from '@/utils/formatCompactDateTime'
import { notificationChannelLabel, notificationHref } from './notificationHref'
import { avatarColor } from '@/components/ui/avatarColors'
import { ErrorBoundary } from '@/components/ErrorBoundary'

// The typeahead is its own chunk, off the eager bundle (W33,
// scripts/check-bundle-budget.mjs). It stays mounted, so the chunk loads right
// after the first render from the same build as the page; a failed load drops
// only the dropdown (Enter still runs the full search), never the bar.
const SearchTypeahead = lazy(() => import('@/components/search/SearchTypeahead'))

/** The typeahead closes this long after the input loses focus, so a click on a match lands first. */
const TYPEAHEAD_BLUR_CLOSE_MS = 150

function getInitials(fullName: string | null | undefined, username: string): string {
  if (fullName?.trim()) {
    const parts = fullName.trim().split(/\s+/)
    return parts.length >= 2
      ? (parts[0][0] + parts[parts.length - 1][0]).toUpperCase()
      : parts[0].slice(0, 2).toUpperCase()
  }
  return username.slice(0, 2).toUpperCase()
}

/** Personal notification preferences: every role (UX redesign P1). */
export const MY_NOTIFICATIONS = '/settings/my-notifications'

/** A role as people say it ("QA Lead"), not its code ("QA_LEAD"). */
const ROLE_LABEL: Record<string, string> = {
  VIEWER: 'Viewer',
  TESTER: 'Tester',
  QA_ENGINEER: 'QA Engineer',
  QA_LEAD: 'QA Lead',
  ADMIN: 'Admin',
}

function roleLabel(role: string | null | undefined): string {
  return role ? ROLE_LABEL[role] ?? role : ''
}

const ACCOUNT_ITEM =
  'w-full text-left px-4 py-2 text-sm text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] flex items-center gap-2 transition-colors'

/* P4-1: Three selectors that each return a primitive string — Zustand's
   default Object.is equality works correctly with primitives, so each
   selector only triggers a re-render when its specific value changes. */
function UserProfileDropdown() {
  const userName = useAuthStore(s => s.user?.full_name || s.user?.username || 'User')
  const userRole = useAuthStore(s => roleLabel(s.user?.role))
  const userEmail = useAuthStore(s => s.user?.email || '')
  const avatarKey = useAuthStore(s => s.user?.avatar_color || 'blue')
  const username = useAuthStore(s => s.user?.username || 'U')
  const fullName = useAuthStore(s => s.user?.full_name ?? null)

  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  // Dismissal lives in HeaderPopover: once portaled, the panel is not a DOM
  // descendant of this subtree, so a rootRef.contains() test would read clicks
  // inside the menu as outside clicks.

  const initials = getInitials(fullName, username)
  // The shared avatar map (W29a UIX-01): initials are the family's ink on its
  // tint, never white (white on a light theme's tint was ~1.3:1, i.e. blank).
  const avatar = avatarColor(avatarKey)

  return (
    <div className="relative border-l pl-4 h-full flex items-center max-lg:h-auto" style={{ borderColor: 'var(--color-border)' }}>
      {/* Named by its own text (WCAG 2.5.3 Label in Name; axe 4.14 enables
          label-content-name-mismatch): the name and role it shows, then
          "Account menu" — never an aria-label that hides the visible words.
          The initials are the avatar picture (aria-hidden); below 1024 px the
          name and role are hidden and the name is "Account menu". The {' '}
          and the sr-only span take no space (flex white space, absolute). */}
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(v => !v)}
        className="flex items-center gap-3 h-full rounded-lg max-lg:h-auto focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-ring)]"
      >
        <div
          aria-hidden="true"
          className="w-8 h-8 rounded-full flex items-center justify-center font-bold text-xs flex-shrink-0"
          style={{ background: avatar.bg, color: avatar.fg }}
        >
          {initials}
        </div>
        <div className="flex flex-col justify-center items-start max-lg:hidden">
          <span className="text-sm font-medium text-[var(--color-text)] leading-none">
            {userName}
          </span>{' '}
          <span className="text-xs text-[var(--color-text-muted)] mt-1 leading-none">{userRole}</span>
        </div>{' '}
        <span className="sr-only">Account menu</span>
      </button>

      <HeaderPopover
        anchorRef={triggerRef}
        open={open}
        onClose={() => setOpen(false)}
        width={264}
        ariaLabel="Account"
      >
        <div className="py-1" data-account-menu="">
          <div className="px-4 py-2 border-b border-[var(--color-border)]">
            <p className="text-sm font-semibold text-[var(--color-text)] truncate">{userName}</p>
            <p className="text-xs text-[var(--color-text-muted)] truncate">
              {userRole}
              {userEmail ? ` · ${userEmail}` : ''}
            </p>
          </div>
          <Link to="/settings/profile" role="menuitem" onClick={() => setOpen(false)} className={ACCOUNT_ITEM}>
            <UserCircle2 className="w-4 h-4" aria-hidden="true" />
            My profile
          </Link>
          <Link to={MY_NOTIFICATIONS} role="menuitem" onClick={() => setOpen(false)} className={ACCOUNT_ITEM}>
            <BellRing className="w-4 h-4" aria-hidden="true" />
            My notifications
          </Link>
          <div className="px-4 py-2.5 border-t border-[var(--color-border)] mt-1">
            <ThemePicker />
          </div>
          <div className="px-1.5 pb-1 border-b border-[var(--color-border)]">
            <PresentationToggle />
          </div>
          <button
            role="menuitem"
            onClick={() => void (useAuthStore.getState().logoutServer?.() ?? useAuthStore.getState().logout())}
            className="w-full text-left px-4 py-2 text-sm text-[var(--ui-danger-ink)] hover:bg-[var(--color-bg-hover)]/50 flex items-center gap-2 transition-colors mt-1"
          >
            <LogOut className="w-4 h-4" />
            Sign out
          </button>
        </div>
      </HeaderPopover>
    </div>
  )
}

/**
 * The menu button for the navigation drawer (VIZ-106), handed in by
 * `AppLayout` below 1024 px only; `null` at 1024 px and above.
 */
export interface TopBarNavToggle {
  open: boolean
  onToggle: () => void
  /** The drawer's element id. */
  controls: string
}

/**
 * Below 1024 px the bar wraps: the menu button, the pickers and the trailing
 * group on the first row(s), the search box full width on the last. Only
 * `max-lg:` utilities, so the desktop bar's styling is untouched. The two
 * selects (project, release) may not be wider than the bar.
 */
const HEADER_NARROW =
  'max-lg:h-auto max-lg:min-h-14 max-lg:flex-wrap max-lg:px-4 max-lg:py-2 max-lg:gap-x-3 max-lg:gap-y-2 max-lg:[&>select]:min-w-0 max-lg:[&>select]:max-w-full'
const SEARCH_NARROW = 'max-lg:order-last max-lg:basis-full max-lg:max-w-none'
/**
 * The visible label before a scope select; `-mr-2` keeps it nearer its select than the bar's gap. From 1440 px only:
 * at 1280 the two labels took ~100 px from the search box (408 → 304 on CI's font), its placeholder had 5 px to
 * spare and the list of matches under it, which is never wider than the box, cut a line short. The scope line under
 * the bar names the project and the release at every width.
 */
const SCOPE_LABEL = '-mr-2 flex-shrink-0 text-xs text-[var(--color-text-muted)] max-[1439px]:hidden'

export default function TopBar({ navToggle = null }: { navToggle?: TopBarNavToggle | null } = {}) {
  const navigate = useNavigate()
  // Individual primitive selectors avoid Zustand v5 infinite-loop pitfall (#30).
  const activeProject = useProjectStore(s => s.activeProject)
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const setActiveProject = useProjectStore(s => s.setActiveProject)
  const setAllProjects = useProjectStore(s => s.setAllProjects)
  const projects = useProjectStore(s => s.projects)
  const refreshProjects = useProjectStore(s => s.refreshProjects)
  const [searchVal, setSearchVal] = useState('')
  const [bellOpen, setBellOpen] = useState(false)
  const bellTriggerRef = useRef<HTMLButtonElement>(null)
  const searchInputRef = useRef<HTMLInputElement>(null)
  const { isAdmin, canAccessManagement, canReadReleases } = usePermissions()

  const { data: unreadData } = useUnreadCount()
  const { data: recentLogs, mutate: refreshLogs } = useNotificationHistory(false)
  const unreadCount = unreadData?.unread ?? 0

  // W25a HYG-07: the list is read once per mount (concurrent callers share the
  // store's in-flight read) — a role change does not read it again.
  useEffect(() => {
    refreshProjects().catch(() => {})
  }, [refreshProjects])

  // W35 STRAT-01: "All Projects" is offered to an admin (every project) and to
  // a member of two or more projects (the backend aggregates over only their
  // projects). The list is the caller's active memberships (GET /projects).
  const offersAllProjects = isAdmin || projects.length > 1

  // A non-admin with exactly ONE project has nothing to aggregate: move them
  // off "All Projects" to that project once the list is there, including a
  // persisted "All Projects" after their memberships dropped to one. Zero
  // projects: nothing to select. Two or more: their selection stays.
  useEffect(() => {
    if (isAdmin || projects.length !== 1) return
    if (activeProjectId === ALL_PROJECTS_ID || activeProjectId === null) {
      setActiveProject(projects[0])
    }
  }, [isAdmin, projects, activeProjectId, setActiveProject])

  // W12 SRCH-03: the typeahead under the input. Opened by typing; closed by
  // Escape, Enter, a blur (150 ms later) or a navigation, which drops its read.
  const [typeaheadOpen, setTypeaheadOpen] = useState(false)
  const blurTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const closeTypeahead = useCallback(() => setTypeaheadOpen(false), [])
  const finishTypeahead = useCallback(() => {
    setSearchVal('')
    setTypeaheadOpen(false)
  }, [])
  useEffect(() => () => {
    if (blurTimerRef.current) clearTimeout(blurTimerRef.current)
  }, [])

  const handleSearch = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      setTypeaheadOpen(false)
      return
    }
    if (e.key === 'Enter' && searchVal.trim()) {
      navigate(`/search?q=${encodeURIComponent(searchVal.trim())}`)
      setSearchVal('')
      setTypeaheadOpen(false)
    }
  }

  // "/" focuses the global search box — the canonical GitHub/GitLab-style
  // focus-search key. Deliberately not ⌘/Ctrl-K: the search results page owns
  // that combo for its own input (SearchPage.tsx), and a second global handler
  // would fight it there. Guarded so it never steals a slash the user is
  // actually typing into a field, textarea, contenteditable, or select.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return
      const target = e.target as HTMLElement | null
      const tag = target?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return
      e.preventDefault()
      searchInputRef.current?.focus()
      searchInputRef.current?.select()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const handleMarkAll = async () => {
    await notificationService.markAllRead()
    refreshLogs()
    invalidateNotifications()
  }

  return (
    <header className={`relative z-40 h-14 border-b backdrop-blur flex items-center px-6 gap-4 flex-shrink-0 ${HEADER_NARROW}`} style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg-card)' }}>
      {navToggle && (
        <button
          type="button"
          aria-label="Navigation menu"
          aria-expanded={navToggle.open}
          aria-controls={navToggle.controls}
          title="Navigation menu"
          onClick={(event) => {
            // Focused first, so the drawer returns focus HERE when it closes
            // (Safari does not focus a button on click).
            event.currentTarget.focus()
            navToggle.onToggle()
          }}
          className="inline-flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-lg text-[var(--color-text-secondary)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-secondary)] transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-ring)]"
        >
          <Menu className="w-5 h-5" aria-hidden="true" />
        </button>
      )}
      {/* Global search */}
      <div className={`flex-1 max-w-md relative ${SEARCH_NARROW}`}>
        <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-[var(--color-text-muted)] pointer-events-none" />
        <input
          ref={searchInputRef}
          type="text"
          placeholder="Search tests, runs, defects… (Enter)"
          className="input pl-9 pr-9 h-9 text-sm"
          value={searchVal}
          onChange={e => { setSearchVal(e.target.value); setTypeaheadOpen(true) }}
          onKeyDown={handleSearch}
          onFocus={() => {
            if (blurTimerRef.current) clearTimeout(blurTimerRef.current)
            if (searchVal.trim().length >= 2) setTypeaheadOpen(true)
          }}
          onBlur={() => {
            blurTimerRef.current = setTimeout(() => setTypeaheadOpen(false), TYPEAHEAD_BLUR_CLOSE_MS)
          }}
        />
        {/* Shortcut hint — hidden once the box has a value so it never overlaps
            typed text. pointer-events-none so it can't intercept the click that
            would otherwise focus the input. */}
        {!searchVal && (
          <kbd
            aria-hidden="true"
            className="absolute right-2.5 top-1/2 -translate-y-1/2 pointer-events-none hidden sm:inline-flex items-center justify-center h-5 min-w-[1.25rem] px-1 rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] text-2xs font-mono text-[var(--color-text-muted)]"
          >
            /
          </kbd>
        )}
        {/* Anchored under the input, inside this `relative` wrapper; renders
            nothing while closed (the bar's markup is unchanged). */}
        <ErrorBoundary fallback={() => null}>
          <Suspense fallback={null}>
            <SearchTypeahead query={searchVal} open={typeaheadOpen} onClose={closeTypeahead} onDone={finishTypeahead} />
          </Suspense>
        </ErrorBoundary>
      </div>

      {/* Project selector. Its visible label, and the release picker's, are
          issue 993: two unlabelled selects could not be told apart at a glance. */}
      <label htmlFor="scope-project" className={SCOPE_LABEL}>Project</label>
      <select
        id="scope-project"
        aria-label="Select project"
        className="bg-[var(--color-bg-secondary)] border border-[var(--color-border)] text-[var(--color-text-secondary)] text-sm rounded-lg px-3 py-1.5 focus:outline-none focus:ring-2 focus:ring-[var(--color-ring)]"
        value={activeProjectId === ALL_PROJECTS_ID ? ALL_PROJECTS_ID : (activeProject?.id ?? '')}
        onChange={e => {
          if (e.target.value === ALL_PROJECTS_ID) {
            setAllProjects()
          } else {
            const p = projects.find(x => x.id === e.target.value) ?? null
            setActiveProject(p)
          }
        }}
      >
        <option value="">— Select project —</option>
        {offersAllProjects && <option value={ALL_PROJECTS_ID}>All Projects</option>}
        {projects.map(p => (
          <option key={p.id} value={p.id}>{p.name}</option>
        ))}
      </select>

      {/* Release selector — the third global filter, after project and time
          window. Sits next to the project picker because it is scoped BY it:
          it is inert until a single project is pinned. */}
      <ReleasePicker />

      {/* Notification bell — starts the right-aligned trailing group.
          ``ml-auto`` on the first of these siblings pushes it and everything
          after it to the right edge. Without it the search box (``flex-1
          max-w-md``) stops growing at its max width and the bell / theme picker
          / profile menu bunch up mid-header on a wide screen — which put the
          theme picker's 16rem ``right-0`` panel over page content instead of
          against the edge, where the other menus sit. */}
      {/* Help (UX redesign P1): starts the right-aligned trailing group, so
          ``ml-auto`` sits on it; the bell and the account menu follow. */}
      <div className="ml-auto">
        <HelpMenu />
      </div>

      <div className="relative">
        <button
          ref={bellTriggerRef}
          onClick={() => setBellOpen(v => !v)}
          className="relative p-2 rounded-lg text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-secondary)] transition-colors"
          aria-label={unreadCount > 0 ? `Notifications (${unreadCount} unread)` : 'Notifications'}
        >
          <Bell className="w-5 h-5" />
          {unreadCount > 0 && (
            <span className="absolute -top-0.5 -right-0.5 min-w-[18px] h-[18px] bg-[var(--status-failed)] text-[var(--color-text-on-status)] text-2xs font-bold rounded-full flex items-center justify-center px-1">
              {unreadCount > 99 ? '99+' : unreadCount}
            </span>
          )}
        </button>

        <HeaderPopover
          anchorRef={bellTriggerRef}
          open={bellOpen}
          onClose={() => setBellOpen(false)}
          width={320}
          ariaLabel="Notifications"
          role="dialog"
        >
          <div className="overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-[var(--color-border)]">
              <span className="font-semibold text-[var(--color-text)] text-sm">Notifications</span>
              <div className="flex items-center gap-3">
                {unreadCount > 0 && (
                  <button
                    onClick={handleMarkAll}
                    className="text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] transition-colors"
                  >
                    Mark all read
                  </button>
                )}
                <Link
                  to={MY_NOTIFICATIONS}
                  onClick={() => setBellOpen(false)}
                  className="text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors"
                >
                  Settings
                </Link>
              </div>
            </div>

            <div className="max-h-80 overflow-y-auto">
              {!recentLogs || recentLogs.length === 0 ? (
                <div className="px-4 py-8 text-center">
                  <Bell className="w-8 h-8 text-[var(--color-text-faint)] mx-auto mb-2" />
                  <p className="text-sm text-[var(--color-text-muted)]">No notifications yet</p>
                </div>
              ) : (
                <ul>
                  {recentLogs.slice(0, 15).map(log => {
                    // NTF-01: an allow-listed in-app path (re-checked by shape
                    // and role), else the entry stays text.
                    const href = notificationHref(log, { canAccessManagement, canReadReleases })
                    const title = (
                      <p className={`text-sm truncate ${!log.is_read ? 'text-[var(--color-text)] font-medium' : 'text-[var(--color-text-muted)]'}`}>
                        {log.title}
                      </p>
                    )
                    return (
                      <li
                        key={log.id}
                        className={`px-4 py-3 border-b border-[var(--color-border)] last:border-0 flex items-start gap-3 hover:bg-[var(--color-bg-hover)]/30 transition-colors ${
                          !log.is_read ? 'bg-[var(--color-bg-hover)]/20' : ''
                        }`}
                      >
                        <span className="mt-0.5 shrink-0">
                          {log.status === 'sent' ? (
                            <CheckCircle className="w-4 h-4 text-[var(--status-passed-ink)]" />
                          ) : (
                            <XCircle className="w-4 h-4 text-[var(--status-failed-ink)]" />
                          )}
                        </span>
                        <div className="flex-1 min-w-0">
                          {href ? (
                            <Link to={href} onClick={() => setBellOpen(false)} className="block hover:underline" data-notification-link="">
                              {title}
                            </Link>
                          ) : (
                            title
                          )}
                          <p
                            className="text-xs text-[var(--color-text-muted)] mt-0.5"
                            title={new Date(log.created_at).toISOString()}
                          >
                            {notificationChannelLabel(log.channel)} · {formatCompactDateTime(log.created_at)}
                          </p>
                        </div>
                        {!log.is_read && (
                          <span className="w-2 h-2 rounded-full bg-[var(--color-bg-hover)] shrink-0 mt-1.5" />
                        )}
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            <div className="px-4 py-2 border-t border-[var(--color-border)] bg-[var(--color-bg-hover)]/50">
              <Link
                to={MY_NOTIFICATIONS}
                onClick={() => setBellOpen(false)}
                className="text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] transition-colors"
              >
                Manage notification settings →
              </Link>
            </div>
          </div>
        </HeaderPopover>
      </div>

      {/* User profile — P4-1: single consolidated selector to prevent 3x re-renders */}
      <UserProfileDropdown />
    </header>
  )
}
