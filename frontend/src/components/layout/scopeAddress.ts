/**
 * Project and time window in the address (issue 993), beside the release that
 * `ReleasePicker` already keeps there (`?release=`).
 *
 * A number means nothing without its scope, and a link that carries the page
 * but not the scope shows the next reader different numbers under the same
 * heading. So the two scope values that lived only in this browser's storage
 * are mirrored into the address, under the names links already used:
 *
 *   `?project=<id>`   the pinned project (ChatPage and the pull-request links
 *                     read this name already). Absent: All Projects.
 *   `?window=<days>`  the shared time window. Absent: the default, 30 days.
 *
 * The rules are `ReleasePicker`'s, on purpose, so the three behave as one:
 *
 *   - the address is the source when it names a value (a shared link, an
 *     in-app link that carries one, Back and Forward);
 *   - the stored value is the default when the address names none, and is then
 *     written into it, with `replace`: changing a filter is not a navigation;
 *   - going BACK to an entry that names none restores that entry's scope (the
 *     default), so Back undoes a scope change with the page it was made on;
 *   - a value is written only on a page that applies it (`config/routeScope`):
 *     a settings page's address stays as it is.
 *
 * Two addresses take `?project=` as a one-time request of their own: the chat
 * page and the Pull requests tab of Test cases select the project a link names
 * and then remove the name (`consumesProjectParam`). The project is neither
 * read nor written there. Writing it back was undone by the page each time,
 * and the page's removal, made from the address it had rendered with, could
 * land after the reader's next click and put the previous address back (pull
 * request 1003, pr-review.spec on CI: "Later attempt" returned to the earlier
 * attempt).
 *
 * It never loops. A write happens only when the stored value and the address
 * differ, and if something else keeps removing what was written (a page not
 * named above), it stops after `MAX_REWRITES` tries for that page and that
 * value, until the next navigation.
 *
 * Which is which: the address speaks only when a NAVIGATION brought it (the
 * first load, a link, Back, Forward, a redirect to another page). An address
 * replaced in place says nothing new. Pages rewrite their own parameters from
 * the address they rendered with, and such a write can put back the project
 * that was there a moment ago; read as a request, that would undo the switch
 * the reader just made. In place, the store wins and the address is corrected.
 *
 * And it never writes into a page that is being left. The router renders a
 * navigation in a transition, so a store change made in the same click (the
 * inbox selects a link's project, then follows the link) re-renders this hook
 * first, still on the old page. Writing then would replace the navigation with
 * the old page's address. The router's own history already shows the new
 * address at that moment; when it differs from the rendered one, the hook
 * waits for the render that catches up.
 *
 * A project the reader cannot open is not adopted: the selection stays where
 * it was, the address is corrected to it, and a line says so. Only an id found
 * in the reader's own project list is ever selected, so nothing typed into an
 * address reaches a request.
 *
 * A link that names a project AND a release of it: the release picker leaves
 * `?release=` alone until the project it sits beside is the selected one
 * (`ReleasePicker`, effect 2), so the release is resolved against its own
 * project and not reported as "not in the selected project".
 */
import { useContext, useEffect, useRef } from 'react'
import { UNSAFE_NavigationContext, useLocation, useNavigate, useNavigationType } from 'react-router-dom'
import toast from 'react-hot-toast'
import type { RouteDimensions } from '@/config/routeScope'
import { usePermissions } from '@/hooks/usePermissions'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { isRestorableReleaseId, useReleaseStore } from '@/store/releaseStore'
import { DEFAULT_TIME_WINDOW_DAYS, useTimeWindowStore } from '@/store/timeWindowStore'
import { RELEASE_PARAM } from './ReleasePicker'

export const PROJECT_PARAM = 'project'
export const WINDOW_PARAM = 'window'

/** Every window a page offers; anything else in a link is not a window. */
const WINDOW_VALUES: readonly number[] = [1, 7, 14, 30, 90, 365]

/**
 * Writes of the same value on the same page, between two navigations, before
 * giving way to whatever removes it. More than one: another writer in the same
 * commit (the release picker, a page resetting its own filters) builds its
 * address from the one before this write, and a later write is the one that
 * lands.
 */
const MAX_REWRITES = 3

/** `changed`: the store was moved to the address. `same`: it already agreed, or the value is not one. */
type Adopted = 'changed' | 'wait' | 'same'

type Dimension = 'project' | 'window'

/** The pinned project as the address writes it; All Projects is written as nothing. */
function projectParam(): string | null {
  const id = useProjectStore.getState().activeProjectId
  return id === null || id === ALL_PROJECTS_ID ? null : id
}

/** The stored window as the address writes it; the default is written as nothing. */
function windowParam(): string | null {
  const days = useTimeWindowStore.getState().days
  return days === DEFAULT_TIME_WINDOW_DAYS ? null : String(days)
}

/**
 * Addresses whose page takes `?project=` as a request, selects that project itself and removes the name
 * (`ChatPage`, `PullRequestsTab`). `scopeAddress.consumers.test.ts` fails when a page does that and is not listed.
 */
export function consumesProjectParam(pathname: string, params: URLSearchParams): boolean {
  return pathname === '/chat' || (pathname === '/test-management' && params.get('tab') === 'pull-requests')
}

export function useScopeAddress(dims: RouteDimensions | null): void {
  const location = useLocation()
  const navigate = useNavigate()
  const navigationType = useNavigationType()
  // The router's history, for the address it holds NOW (see the header). Both
  // `BrowserRouter` and `MemoryRouter` pass their history here; `location` is
  // not on the context's declared type, hence the read through a cast below.
  const { navigator } = useContext(UNSAFE_NavigationContext)
  const { isAdmin } = usePermissions()

  // Subscribed so the effect runs when they move. The effect itself reads the
  // stores as they are at that moment (`getState`), so a second run in the same
  // commit (StrictMode) sees what the first one did.
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const projects = useProjectStore((s) => s.projects)
  const days = useTimeWindowStore((s) => s.days)

  const projectApplies = dims !== null && dims.project !== 'none'
  const windowApplies = dims?.window === 'shared'
  // The top bar's rule: All Projects is offered to an admin and to a member of two or more.
  const offersAllProjects = isAdmin || projects.length > 1

  // What the last navigation asked for and has not been answered yet (the
  // project waits for the project list).
  const asked = useRef<Record<Dimension, string | null>>({ project: null, window: null })
  // History entries whose address this hook has seen agree with the store. Only on those does a missing value mean "the default":
  // an entry a page removed the value from, or one visited before a reload,
  // says nothing, and going back to it must not reset the selection.
  const verified = useRef(new Set<string>())
  const seen = useRef<{ key: string; pathname: string } | null>(null)
  const rewrites = useRef<Partial<Record<Dimension, { key: string; count: number }>>>({})
  const refusedProject = useRef<string | null>(null)

  useEffect(() => {
    // A navigation is on its way to another address: this render is of the page being left.
    const live = (navigator as { location?: { pathname: string; search: string } }).location
    if (live && (live.pathname !== location.pathname || live.search !== location.search)) return

    const params = new URLSearchParams(location.search)
    // A navigation brought this address: the first load, a link, Back or
    // Forward, or a redirect to another page. The same page replaced in place
    // (this hook's own write, the release picker's, a page's) is not one.
    const before = seen.current
    const newEntry = before === null || before.key !== location.key
    const navigated = newEntry && (before === null || navigationType !== 'REPLACE' || before.pathname !== location.pathname)
    // React Router reports the first render as POP too; only a later one is Back or Forward.
    const wentBack = navigated && before !== null && navigationType === 'POP'
    seen.current = { key: location.key, pathname: location.pathname }
    if (navigated) rewrites.current = {}
    // Which history entry this is. The router's key alone is not enough: the
    // first entry of a page load and every entry the router did not create
    // (`history.pushState` by other code) are all keyed "default". The router
    // numbers its own entries in `history.state.idx`, and the others have none.
    const entry = `${location.key}:${(window.history.state as { idx?: number } | null)?.idx ?? ''}`
    let changed = false

    const sync = (
      name: Dimension,
      param: string,
      applies: boolean,
      current: () => string | null,
      adopt: (raw: string) => Adopted,
      reset: () => void,
    ) => {
      if (!applies) {
        // Not part of this page's address: nothing is read from it or written to it.
        asked.current[name] = null
        return
      }
      const fromUrl = params.get(param)
      if (navigated) asked.current[name] = fromUrl !== null && fromUrl !== current() ? fromUrl : null
      const ask = asked.current[name]
      if (ask !== null && fromUrl !== ask) {
        // The address moved on before the request could be answered (a page consumed it).
        asked.current[name] = null
      } else if (ask !== null) {
        const outcome = adopt(ask)
        if (outcome === 'wait') return
        asked.current[name] = null
        // `same`: fall through, and correct the address to what is selected.
      } else if (wentBack && fromUrl === null && current() !== null && verified.current.has(`${entry}:${name}`)) {
        // Back to an entry that named none, and was seen to mean it: that
        // entry's scope was the default.
        reset()
      }
      const value = current()
      if (fromUrl === value) {
        verified.current.add(`${entry}:${name}`)
        return
      }
      // Give way to a page that keeps removing what was written here.
      const key = `${location.pathname}|${value}`
      const spent = rewrites.current[name]?.key === key ? (rewrites.current[name]?.count ?? 0) : 0
      if (spent >= MAX_REWRITES) return
      rewrites.current[name] = { key, count: spent + 1 }
      if (value === null) params.delete(param)
      else params.set(param, value)
      changed = true
    }

    sync(
      'project',
      PROJECT_PARAM,
      projectApplies && !consumesProjectParam(location.pathname, params),
      projectParam,
      (raw) => {
        const store = useProjectStore.getState()
        if (raw === ALL_PROJECTS_ID) {
          if (!offersAllProjects || store.activeProjectId === ALL_PROJECTS_ID) return 'same'
          store.setAllProjects()
          return 'changed'
        }
        // The list is read by the top bar; until it is here the id cannot be checked.
        if (store.projects.length === 0) return 'wait'
        const project = store.projects.find((p) => p.id === raw)
        if (!project) {
          if (refusedProject.current !== raw) {
            refusedProject.current = raw
            toast('This link names a project you cannot open. Your project selection was kept.', { icon: 'ℹ️' })
          }
          return 'same'
        }
        // A release in the same link belongs to THIS project. Stored with it
        // before the switch, so the picker does not first report the release
        // selected until now as "cleared, it belonged to a different project".
        const release = params.get(RELEASE_PARAM)
        if (release !== null && isRestorableReleaseId(release)) {
          useReleaseStore.getState().setActiveRelease(release, project.id)
        }
        store.setActiveProject(project)
        return 'changed'
      },
      () => {
        if (offersAllProjects) useProjectStore.getState().setAllProjects()
      },
    )

    sync(
      'window',
      WINDOW_PARAM,
      windowApplies,
      windowParam,
      (raw) => {
        const asked = Number(raw)
        if (!WINDOW_VALUES.includes(asked)) return 'same'
        useTimeWindowStore.getState().setDays(asked)
        return 'changed'
      },
      () => useTimeWindowStore.getState().setDays(DEFAULT_TIME_WINDOW_DAYS),
    )

    if (!changed) return
    const search = params.toString()
    // The hash (a docs heading, `#gate`) and the entry's state (an open
    // detail's Back marker) belong to the page: both are kept.
    navigate({ search: search ? `?${search}` : '', hash: location.hash }, { replace: true, state: location.state })
  }, [location, navigate, navigator, navigationType, projectApplies, windowApplies, offersAllProjects, activeProjectId, projects, days])
}
