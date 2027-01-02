/**
 * Project and time window in the address (issue 993).
 *
 * What is pinned here is the contract a copied link depends on:
 *
 *   - a link that names a scope opens in it (address → store);
 *   - with none named, the stored scope stands and is written into the address;
 *   - changing the scope rewrites the address in place (no new history entry);
 *   - Back and Forward restore the scope of the entry they land on;
 *   - a project the reader cannot open is never selected;
 *   - a page that does not apply a value does not get it in its address;
 *   - none of this can loop.
 *
 * The stores are the real ones and the router is a real memory router: the
 * address asserted on is the router's own, never the arguments passed to it.
 */
import { StrictMode, useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { BrowserRouter, Link, MemoryRouter, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { routeDimensions } from '@/config/routeScope'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { Project } from '@/types/projects'
import { RELEASE_PARAM } from './ReleasePicker'
import { PROJECT_PARAM, useScopeAddress, WINDOW_PARAM } from './scopeAddress'

const A = 'aaaaaaaa-0000-4000-8000-000000000001'
const B = 'bbbbbbbb-0000-4000-8000-000000000002'
const STRANGER = 'cccccccc-0000-4000-8000-000000000003'
const RELEASE = 'dddddddd-0000-4000-8000-000000000004'

const project = (id: string, name: string) => ({ id, name }) as Project
const STOREFRONT = project(A, 'Storefront')
const CHECKOUT = project(B, 'Checkout')

const mocked = vi.hoisted(() => ({
  isAdmin: true,
  toast: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }),
}))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isAdmin: mocked.isAdmin }) }))
vi.mock('react-hot-toast', () => ({ default: mocked.toast }))

/** How many times the address changed: the measure of "does not loop". */
let moves = 0

function Harness() {
  const location = useLocation()
  const navigate = useNavigate()
  useScopeAddress(routeDimensions(location.pathname))
  useEffect(() => {
    moves += 1
    // A loop fails the case instead of hanging the run.
    if (moves > 60) throw new Error('the address keeps changing')
  }, [location])
  return (
    <>
      <output data-testid="address">{location.pathname + location.search + location.hash}</output>
      <output data-testid="state">{JSON.stringify(location.state)}</output>
      <button onClick={() => navigate(-1)}>back</button>
      <button onClick={() => navigate(1)}>forward</button>
      <Link to="/runs">to runs</Link>
      <Link to="/settings/profile">to profile</Link>
      <Link to={`/coverage?${PROJECT_PARAM}=${B}&${WINDOW_PARAM}=7`}>to coverage in Checkout</Link>
    </>
  )
}

type Entry = string | { pathname: string; search?: string; hash?: string; state?: unknown }

function open(entry: Entry, { strict = false }: { strict?: boolean } = {}) {
  const tree = (
    <MemoryRouter initialEntries={[entry]}>
      <Harness />
    </MemoryRouter>
  )
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree)
}

const address = () => screen.getByTestId('address').textContent
const selected = () => useProjectStore.getState().activeProjectId
const days = () => useTimeWindowStore.getState().days
const click = (name: string) => fireEvent.click(screen.getByText(name))

function stored({ projectId = ALL_PROJECTS_ID as string, window = 30, projects = [STOREFRONT, CHECKOUT] } = {}) {
  useProjectStore.setState({
    projects,
    activeProjectId: projectId,
    activeProject: projects.find((p) => p.id === projectId) ?? null,
  })
  useTimeWindowStore.setState({ days: window })
}

beforeEach(() => {
  moves = 0
  mocked.isAdmin = true
  mocked.toast.mockClear()
  useReleaseStore.setState({ activeReleaseId: null, scopedProjectId: null })
  stored()
})

describe('a link that names a scope opens in it', () => {
  it('selects the project and the window the address names, and leaves the address as it came', () => {
    stored({ projectId: A, window: 30 })
    open(`/overview?${PROJECT_PARAM}=${B}&${WINDOW_PARAM}=7`)
    expect(selected()).toBe(B)
    expect(useProjectStore.getState().activeProject?.name).toBe('Checkout')
    expect(days()).toBe(7)
    expect(address()).toBe(`/overview?project=${B}&window=7`)
  })

  it('"all" in the address opens All Projects', () => {
    stored({ projectId: A })
    open(`/overview?${PROJECT_PARAM}=${ALL_PROJECTS_ID}`)
    expect(selected()).toBe(ALL_PROJECTS_ID)
    // All Projects is the default, and the default is written as nothing.
    expect(address()).toBe('/overview')
  })

  it('waits for the project list before it selects anything, and does not strip the link meanwhile', () => {
    stored({ projectId: A, projects: [] })
    open(`/overview?${PROJECT_PARAM}=${B}`)
    expect(selected()).toBe(A)
    expect(address()).toBe(`/overview?project=${B}`)
    act(() => useProjectStore.setState({ projects: [STOREFRONT, CHECKOUT] }))
    expect(selected()).toBe(B)
    expect(address()).toBe(`/overview?project=${B}`)
  })

  it('a release in the same link is kept with the project the link names', () => {
    stored({ projectId: A })
    // The release picker, which reads ?release= first, resolved it against the project selected then.
    useReleaseStore.setState({ activeReleaseId: RELEASE, scopedProjectId: A })
    open(`/overview?${PROJECT_PARAM}=${B}&${RELEASE_PARAM}=${RELEASE}`)
    expect(selected()).toBe(B)
    expect(useReleaseStore.getState()).toMatchObject({ activeReleaseId: RELEASE, scopedProjectId: B })
    expect(address()).toBe(`/overview?project=${B}&release=${RELEASE}`)
  })

  it('a release id that is not an id is never stored', () => {
    stored({ projectId: A })
    open(`/overview?${PROJECT_PARAM}=${B}&${RELEASE_PARAM}=../../admin`)
    expect(selected()).toBe(B)
    expect(useReleaseStore.getState().activeReleaseId).toBeNull()
  })
})

describe('with no scope in the address, the stored one stands and is written into it', () => {
  it('writes the pinned project and a window other than the default', () => {
    stored({ projectId: A, window: 90 })
    open('/overview')
    expect(address()).toBe(`/overview?project=${A}&window=90`)
    expect(selected()).toBe(A)
    expect(days()).toBe(90)
  })

  it('the default scope (All Projects, 30 days) is written as nothing', () => {
    open('/overview')
    expect(address()).toBe('/overview')
    expect(moves).toBe(1)
  })

  it('keeps the page own parameters, the hash and the entry state', () => {
    stored({ projectId: A })
    open({ pathname: '/runs', search: '?status=FAILED&page=2', hash: '#latest', state: { inPageDetail: 'run' } })
    expect(address()).toBe(`/runs?status=FAILED&page=2&project=${A}#latest`)
    expect(screen.getByTestId('state').textContent).toBe('{"inPageDetail":"run"}')
  })
})

describe('changing the scope rewrites the address in place', () => {
  it('follows the project and the window, and removes a value that returns to its default', () => {
    open('/overview')
    act(() => useProjectStore.getState().setActiveProject(STOREFRONT))
    expect(address()).toBe(`/overview?project=${A}`)
    act(() => useTimeWindowStore.getState().setDays(7))
    expect(address()).toBe(`/overview?project=${A}&window=7`)
    act(() => useProjectStore.getState().setActiveProject(CHECKOUT))
    expect(address()).toBe(`/overview?project=${B}&window=7`)
    act(() => useProjectStore.getState().setAllProjects())
    expect(address()).toBe('/overview?window=7')
    act(() => useTimeWindowStore.getState().setDays(30))
    expect(address()).toBe('/overview')
  })

  it('is not a navigation: Back leaves the page, it does not step through scope changes', () => {
    open('/overview')
    click('to runs')
    act(() => useProjectStore.getState().setActiveProject(STOREFRONT))
    act(() => useProjectStore.getState().setActiveProject(CHECKOUT))
    act(() => useTimeWindowStore.getState().setDays(7))
    expect(address()).toBe(`/runs?project=${B}&window=7`)
    click('back')
    expect(address()).toBe('/overview')
  })

  it('a link that carries no scope lands in the current one', () => {
    stored({ projectId: A, window: 7 })
    open('/overview')
    click('to runs')
    expect(address()).toBe(`/runs?project=${A}&window=7`)
    expect(selected()).toBe(A)
  })
})

describe('Back and Forward restore the scope of the entry they land on', () => {
  it('Back returns to the earlier project and window, Forward to the later ones', () => {
    stored({ projectId: A, window: 90 })
    open('/overview')
    click('to runs')
    act(() => useProjectStore.getState().setActiveProject(CHECKOUT))
    act(() => useTimeWindowStore.getState().setDays(7))
    expect(address()).toBe(`/runs?project=${B}&window=7`)

    click('back')
    expect(address()).toBe(`/overview?project=${A}&window=90`)
    expect(selected()).toBe(A)
    expect(days()).toBe(90)

    click('forward')
    expect(address()).toBe(`/runs?project=${B}&window=7`)
    expect(selected()).toBe(B)
    expect(days()).toBe(7)
  })

  it('Back to an entry that showed the default scope restores the default', () => {
    open('/overview')
    click('to runs')
    act(() => useProjectStore.getState().setActiveProject(STOREFRONT))
    act(() => useTimeWindowStore.getState().setDays(7))
    click('back')
    expect(address()).toBe('/overview')
    expect(selected()).toBe(ALL_PROJECTS_ID)
    expect(days()).toBe(30)
  })

  it('a link to another scope is one entry: Back from it restores the scope it was opened from', () => {
    stored({ projectId: A })
    open('/overview')
    click('to coverage in Checkout')
    expect(selected()).toBe(B)
    expect(days()).toBe(7)
    click('back')
    expect(address()).toBe(`/overview?project=${A}`)
    expect(selected()).toBe(A)
    expect(days()).toBe(30)
  })

  it('Back to an entry this page never saw agree (a page that does not carry the scope) changes nothing', () => {
    stored({ projectId: A, window: 7 })
    open('/settings/profile')
    click('to runs')
    expect(address()).toBe(`/runs?project=${A}&window=7`)
    click('back')
    expect(address()).toBe('/settings/profile')
    expect(selected()).toBe(A)
    expect(days()).toBe(7)
  })
})

describe('in the browser history', () => {
  function openInBrowser(path: string) {
    window.history.replaceState(null, '', path)
    return render(
      <BrowserRouter>
        <Harness />
      </BrowserRouter>,
    )
  }

  it('Back to the first entry of the page load restores the scope it showed', async () => {
    openInBrowser('/overview')
    click('to runs')
    act(() => useTimeWindowStore.getState().setDays(7))
    expect(address()).toBe('/runs?window=7')
    act(() => window.history.back())
    // The router renders the address before useScopeAddress restores the store in its effect.
    await waitFor(() => {
      expect(address()).toBe('/overview')
      expect(days()).toBe(30)
    })
  })

  it('an entry the router did not create is not mistaken for the first one: the scope is kept and written', async () => {
    openInBrowser('/overview')
    act(() => useTimeWindowStore.getState().setDays(14))
    expect(address()).toBe('/overview?window=14')
    // What other code (and the browser specs' in-app navigation) does: no router state on the entry.
    act(() => {
      window.history.pushState({}, '', '/runs')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    await waitFor(() => expect(address()).toBe('/runs?window=14'))
    expect(days()).toBe(14)
  })
})

describe('a project the reader cannot open', () => {
  it('is not selected: the selection is kept, the address is corrected, and one line says so', () => {
    stored({ projectId: A })
    open(`/overview?${PROJECT_PARAM}=${STRANGER}&${WINDOW_PARAM}=7`)
    expect(selected()).toBe(A)
    expect(address()).toBe(`/overview?project=${A}&window=7`)
    expect(days()).toBe(7)
    expect(mocked.toast).toHaveBeenCalledTimes(1)
    expect(mocked.toast.mock.calls[0][0]).toBe('This link names a project you cannot open. Your project selection was kept.')
  })

  it('in All Projects the name is simply removed', () => {
    open(`/overview?${PROJECT_PARAM}=${STRANGER}`)
    expect(selected()).toBe(ALL_PROJECTS_ID)
    expect(address()).toBe('/overview')
  })

  it('a value that is not an id at all is treated the same way and never reaches the store', () => {
    stored({ projectId: A })
    open(`/overview?${PROJECT_PARAM}=..%2F..%2Fadmin`)
    expect(selected()).toBe(A)
    expect(address()).toBe(`/overview?project=${A}`)
  })

  it('says it once under StrictMode too', () => {
    stored({ projectId: A })
    open(`/overview?${PROJECT_PARAM}=${STRANGER}`, { strict: true })
    expect(selected()).toBe(A)
    expect(mocked.toast).toHaveBeenCalledTimes(1)
  })

  it('"all" is refused for a member of one project, who is never offered All Projects', () => {
    mocked.isAdmin = false
    stored({ projectId: A, projects: [STOREFRONT] })
    open(`/overview?${PROJECT_PARAM}=${ALL_PROJECTS_ID}`)
    expect(selected()).toBe(A)
    expect(address()).toBe(`/overview?project=${A}`)
  })
})

describe('a window that no page offers', () => {
  it.each(['13', 'abc', '-7', '0', ''])('?window=%s is not adopted and the address is corrected', (raw) => {
    stored({ window: 14 })
    open(`/overview?${WINDOW_PARAM}=${raw}`)
    expect(days()).toBe(14)
    expect(address()).toBe('/overview?window=14')
  })
})

describe('a page gets only the values it applies', () => {
  it.each([
    ['/settings/profile', '/settings/profile'],
    ['/projects', '/projects'],
    ['/runs/11111111-1111-4111-8111-111111111111?suite=api', '/runs/11111111-1111-4111-8111-111111111111?suite=api'],
    // The project, and no shared window: the page has its own.
    ['/flaky', `/flaky?project=${A}`],
    ['/release-gate', `/release-gate?project=${A}`],
    ['/activity', `/activity?project=${A}&window=7`],
    ['/live', `/live?project=${A}&window=7`],
  ])('%s', (from, to) => {
    stored({ projectId: A, window: 7 })
    open(from)
    expect(address()).toBe(to)
  })

  it('a value in the address of a page that does not apply it is left alone and not adopted', () => {
    stored({ projectId: A, window: 7 })
    open(`/settings/profile?${PROJECT_PARAM}=${B}&${WINDOW_PARAM}=90`)
    expect(selected()).toBe(A)
    expect(days()).toBe(7)
    expect(address()).toBe(`/settings/profile?project=${B}&window=90`)
  })

  it('a scope changed on such a page is written on the next page that applies it', () => {
    open('/overview')
    click('to profile')
    act(() => useProjectStore.getState().setActiveProject(STOREFRONT))
    expect(address()).toBe('/settings/profile')
    click('to runs')
    expect(address()).toBe(`/runs?project=${A}`)
  })
})

describe('it never loops', () => {
  /** A page that removes `?project=` from its address and is not one of the two the hook knows about. */
  function Consumer() {
    const [params, setParams] = useSearchParams()
    useEffect(() => {
      if (!params.has(PROJECT_PARAM)) return
      const next = new URLSearchParams(params)
      next.delete(PROJECT_PARAM)
      setParams(next, { replace: true })
    }, [params, setParams])
    return null
  }

  it('gives way to a page that keeps removing the project from its address', () => {
    stored({ projectId: A })
    render(
      <MemoryRouter initialEntries={[`/releases?prompt=why&${PROJECT_PARAM}=${B}`]}>
        <Harness />
        <Consumer />
      </MemoryRouter>,
    )
    // The link's project is selected, the page has its way with the address, and it stops.
    expect(selected()).toBe(B)
    expect(address()).toBe('/releases?prompt=why')
    // Opened, then three writes and four removals.
    expect(moves).toBeLessThanOrEqual(8)
    const settled = moves
    act(() => useTimeWindowStore.getState().setDays(7))
    expect(moves).toBe(settled)
    // A change of scope is still the reader's to make, and it settles again.
    act(() => useProjectStore.getState().setActiveProject(STOREFRONT))
    expect(selected()).toBe(A)
    expect(address()).toBe('/releases?prompt=why')
    expect(moves).toBeLessThanOrEqual(settled + 6)
  })

  // Pull request 1003, pr-review.spec on CI. The Pull requests tab removes `?project=` once it is the selected
  // project; the hook wrote it back, three times a page. The tab's removal is made from the address it rendered
  // with, so one that landed after the reader's next click put the previous attempt back in the address.
  describe('the two pages that take ?project= as their own request', () => {
    /** As `PullRequestsTab` and `ChatPage` do: select the linked project, then remove its name. */
    function Consumer() {
      const [params, setParams] = useSearchParams()
      const linked = params.get(PROJECT_PARAM)
      const active = useProjectStore((s) => s.activeProjectId)
      useEffect(() => {
        if (!linked) return
        const target = useProjectStore.getState().projects.find((p) => p.id === linked)
        if (target && active !== linked) {
          useProjectStore.getState().setActiveProject(target)
          return
        }
        const next = new URLSearchParams(params)
        next.delete(PROJECT_PARAM)
        setParams(next, { replace: true })
      }, [linked, active, params, setParams])
      return (
        <>
          <Link to="/test-management?tab=pull-requests&prBatch=earlier">earlier attempt</Link>
          <Link to="/test-management?tab=pull-requests&prBatch=later">later attempt</Link>
        </>
      )
    }

    it.each([
      ['/test-management?tab=pull-requests&prBatch=later', 'the Pull requests tab'],
      ['/chat?prompt=why', 'the chat page'],
    ])('%s: the project is not written into the address of %s', (path) => {
      stored({ projectId: A })
      render(
        <MemoryRouter initialEntries={[path]}>
          <Harness />
          <Consumer />
        </MemoryRouter>,
      )
      expect(address()).toBe(path)
      // Opened, and nothing else: no write for the page to undo.
      expect(moves).toBe(1)
    })

    it('a link that names a project there is answered by the page alone, in two moves', () => {
      stored({ projectId: A })
      render(
        <MemoryRouter initialEntries={[`/test-management?tab=pull-requests&prBatch=later&${PROJECT_PARAM}=${B}`]}>
          <Harness />
          <Consumer />
        </MemoryRouter>,
      )
      expect(selected()).toBe(B)
      expect(address()).toBe('/test-management?tab=pull-requests&prBatch=later')
      expect(moves).toBe(2)
    })

    it('moving between attempts is one move each, and each lands where it was sent', () => {
      stored({ projectId: A })
      render(
        <MemoryRouter initialEntries={['/test-management?tab=pull-requests&prBatch=later']}>
          <Harness />
          <Consumer />
        </MemoryRouter>,
      )
      click('earlier attempt')
      expect(address()).toBe('/test-management?tab=pull-requests&prBatch=earlier')
      click('later attempt')
      expect(address()).toBe('/test-management?tab=pull-requests&prBatch=later')
      expect(moves).toBe(3)
    })

    it('another tab of Test cases still carries the project', () => {
      stored({ projectId: A })
      open('/test-management?tab=plans')
      expect(address()).toBe(`/test-management?tab=plans&project=${A}`)
    })
  })

  it('an address replaced in place is not a request: a page that rewrites its own parameters cannot undo a project switch', () => {
    /** Resets its own filter when the project changes, from the address it rendered with: the old project is in it. */
    function ResetsItsPage() {
      const [params, setParams] = useSearchParams()
      const projectId = useProjectStore((s) => s.activeProjectId)
      useEffect(() => {
        const next = new URLSearchParams(params)
        next.set('page', '1')
        setParams(next, { replace: true })
        // eslint-disable-next-line react-hooks/exhaustive-deps -- on a project change only, as such pages do
      }, [projectId])
      return null
    }
    stored({ projectId: A })
    render(
      <MemoryRouter initialEntries={[`/runs?${PROJECT_PARAM}=${A}`]}>
        <Harness />
        <ResetsItsPage />
      </MemoryRouter>,
    )
    act(() => useProjectStore.getState().setActiveProject(CHECKOUT))
    // The page's write carried ?project=<Storefront> back in. Checkout stays selected, and the address follows it.
    expect(selected()).toBe(B)
    expect(address()).toBe(`/runs?project=${B}&page=1`)
  })

  it('a redirect to another page is a navigation: the scope it carries is adopted', () => {
    function Redirect() {
      const location = useLocation()
      const navigate = useNavigate()
      useEffect(() => {
        if (location.pathname === '/settings/profile') navigate(`/trends${location.search}`, { replace: true })
      }, [location, navigate])
      return null
    }
    stored({ projectId: A })
    render(
      <MemoryRouter initialEntries={[`/settings/profile?${PROJECT_PARAM}=${B}`]}>
        <Harness />
        <Redirect />
      </MemoryRouter>,
    )
    expect(address()).toBe(`/trends?project=${B}`)
    expect(selected()).toBe(B)
  })

  it('a project switch followed at once by a navigation: the navigation is not overwritten', () => {
    /** As the inbox does for a link into another project: select it, then follow the link, in one click. */
    function OpensInAnotherProject() {
      const navigate = useNavigate()
      return (
        <button
          onClick={() => {
            useProjectStore.getState().setActiveProject(CHECKOUT)
            navigate('/defects?defect=d1')
          }}
        >
          open the defect
        </button>
      )
    }
    stored({ projectId: A })
    render(
      <MemoryRouter initialEntries={[`/my-failures?tab=activity&${PROJECT_PARAM}=${A}`]}>
        <Harness />
        <OpensInAnotherProject />
      </MemoryRouter>,
    )
    click('open the defect')
    // The store moved a moment before the page did. Writing the new project
    // into the address of the page being left would replace the navigation.
    expect(address()).toBe(`/defects?defect=d1&project=${B}`)
    expect(selected()).toBe(B)
    click('back')
    expect(address()).toBe(`/my-failures?tab=activity&project=${A}`)
  })

  it('a navigation starts the count again: the same link opened three times is written three times', () => {
    stored({ projectId: A })
    open('/overview')
    for (let visit = 0; visit < 3; visit += 1) {
      click('to runs')
      expect(address()).toBe(`/runs?project=${A}`)
    }
  })

  it('settles in one write when nothing fights it, StrictMode included', () => {
    stored({ projectId: A, window: 7 })
    open('/overview', { strict: true })
    expect(address()).toBe(`/overview?project=${A}&window=7`)
    // The first render and the one write.
    expect(moves).toBeLessThanOrEqual(4)
  })
})
