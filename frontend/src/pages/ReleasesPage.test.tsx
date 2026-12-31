import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ReleasesPage from './ReleasesPage'
import { releasesService } from '@/services/releasesService'
import { NEVER_EVALUATED_LEDE } from '@/components/releases/health'
import { useAuthStore } from '@/store/authStore'

vi.mock('@/hooks/useReleases', () => ({
  useReleases: vi.fn(),
  useRelease: vi.fn(),
}))

vi.mock('@/hooks/useRuns', () => ({
  useRuns: vi.fn(),
}))
// Each release's compliance packs, so no request leaves the test (src/test/networkGuard.ts).
vi.mock('@/hooks/useCompliancePacks', () => ({
  useCompliancePacks: () => ({ packs: [], isLoading: false, isError: false, refresh: vi.fn() }),
}))
// W05: the detail's gate reads and the rail's packs and ledger rows (their own tests cover them).
vi.mock('@/hooks/useReleaseManualRuns', () => ({ useReleaseManualRuns: () => ({ data: { enabled: false, blocking: false, truncated: false, runs: [] } }) }))
vi.mock('@/hooks/useReleaseGate', () => ({
  useReleaseGate: vi.fn(() => ({ data: null, isLoading: false, mutate: vi.fn() })),
  useReleaseBaseline: vi.fn(() => ({ data: { comparable: false, reason: 'this release has no baseline' } })),
  usePhaseGates: vi.fn(() => ({ data: undefined })),
}))
vi.mock('@/hooks/useProjectCompliancePacks', () => ({
  PROJECT_COMPLIANCE_PACKS_KEY: 'project-compliance-packs',
  useProjectCompliancePacks: () => ({ packs: [], total: 0, isLoading: false, isError: false, refresh: vi.fn() }),
  refreshProjectCompliancePacks: vi.fn(),
}))
vi.mock('@/hooks/useActivityFeed', () => ({
  useActivityFeed: () => ({ events: [], isLoading: false, error: undefined }),
}))
// W11 REL-03: the open "Release health" disclosure reads the cards' trend (PortfolioKpis.test.tsx covers it).
vi.mock('@/hooks/useReleasePortfolioTrend', () => ({
  useReleasePortfolioTrend: () => ({ data: undefined, error: undefined }),
}))
// The release editor's owner picker (REL-02).
const projectMembers = vi.hoisted(() => ({ data: [] as unknown[] }))
vi.mock('@/hooks/useUserManagement', () => ({
  useProjectMembers: vi.fn(() => ({ data: projectMembers.data, isLoading: false })),
}))

const projectStoreState = vi.hoisted(() => ({
  activeProjectId: 'proj-1' as string,
  activeProject: { id: 'proj-1', name: 'Project One' } as { id: string; name: string } | null,
  projects: [{ id: 'proj-1', name: 'Project One' }] as Array<{ id: string; name: string }>,
}))

vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: vi.fn((selector: (state: typeof projectStoreState) => unknown) =>
    selector(projectStoreState)),
}))

const signInAsLead = () => useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
afterEach(() => useAuthStore.setState({ user: null }))

describe('ReleasesPage', () => {
  beforeEach(() => {
    projectStoreState.activeProjectId = 'proj-1'
    projectStoreState.activeProject = { id: 'proj-1', name: 'Project One' }
    projectStoreState.projects = [{ id: 'proj-1', name: 'Project One' }]
  })

  it('renders the release summary row with the current hook contracts', async () => {
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const { useRuns } = await import('@/hooks/useRuns')

    ;(useRelease as ReturnType<typeof vi.fn>).mockReturnValue({
      data: {
        id: 'release-1',
        project_id: 'proj-1',
        project_name: 'Project One',
        name: 'v2.4.0',
        version: '2.4.0',
        description: 'Login revamp',
        status: 'in_progress',
        planned_date: '2026-04-03T00:00:00Z',
        released_at: null,
        created_at: '2026-04-03T00:00:00Z',
        updated_at: '2026-04-03T00:00:00Z',
        phases: [],
        test_run_count: 0,
        linked_runs: [],
        metrics: {
          total_runs: 0,
          total_tests: 0,
          total_passed: 0,
          total_failed: 0,
          avg_pass_rate: null,
        },
      },
      isLoading: false,
      mutate: vi.fn(),
    })
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({
      data: {
        items: [
          {
            id: 'release-1',
            project_id: 'proj-1',
            project_name: 'Project One',
            name: 'v2.4.0',
            version: '2.4.0',
            description: 'Login revamp',
            status: 'in_progress',
            planned_date: '2026-04-03T00:00:00Z',
            released_at: null,
            created_at: '2026-04-03T00:00:00Z',
            updated_at: '2026-04-03T00:00:00Z',
            phases: [],
            test_run_count: 0,
            linked_runs: [],
            metrics: {
              total_runs: 0,
              total_tests: 0,
              total_passed: 0,
              total_failed: 0,
              avg_pass_rate: null,
            },
          },
        ],
      },
      isLoading: false,
      mutate: vi.fn(),
    })
    ;(useRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] } })

    render(
      <MemoryRouter initialEntries={['/releases/release-1']}>
        <Routes>
          <Route path="/releases/:releaseId" element={<ReleasesPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: /Releases/i })).toBeInTheDocument()
    // v2.4.0 now appears in multiple places (release card + summary row) —
    // assert presence without binding to a specific surface.
    expect(screen.getAllByText(/v2\.4\.0/i).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/In Progress/i).length).toBeGreaterThan(0)
    expect(screen.getByRole('heading', { name: 'Linked Test Runs (0)' })).toBeVisible()
  })

  it('resolves a release and phase deep link outside the persisted project list', async () => {
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const { useRuns } = await import('@/hooks/useRuns')
    const scrollIntoView = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: scrollIntoView,
    })
    projectStoreState.activeProjectId = '__ALL__'
    projectStoreState.activeProject = null
    projectStoreState.projects = [
      { id: 'proj-1', name: 'Project One' },
      { id: 'proj-target', name: 'Target Project' },
    ]
    const target = {
      id: 'release-target',
      project_id: 'proj-target',
      name: 'Target Release',
      version: '3.0.0',
      description: 'Requested by deep link',
      status: 'in_progress',
      planned_date: '2026-05-03T00:00:00Z',
      released_at: null,
      created_at: '2026-05-01T00:00:00Z',
      updated_at: '2026-05-01T00:00:00Z',
      phases: [{
        id: 'phase-target',
        release_id: 'release-target',
        name: 'Target phase',
        phase_type: 'qa_testing',
        status: 'failed',
        description: null,
        order_index: 1,
        planned_start: null,
        planned_end: null,
        actual_start: null,
        actual_end: null,
        exit_criteria: null,
        notes: null,
        created_at: '2026-05-01T00:00:00Z',
        updated_at: '2026-05-01T00:00:00Z',
      }],
      test_run_count: 0,
      linked_runs: [],
      outcomes: [],
      metrics: {
        total_runs: 0,
        total_tests: 0,
        total_passed: 0,
        total_failed: 0,
        avg_pass_rate: null,
      },
    }
    ;(useRelease as ReturnType<typeof vi.fn>).mockReturnValue({
      data: target,
      isLoading: false,
      mutate: vi.fn(),
    })
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({
      data: {
        items: [{
          ...target,
          id: 'release-in-persisted-project',
          project_id: 'proj-1',
          project_name: 'Project One',
          name: 'Persisted Project Release',
          phases: [],
        }],
      },
      isLoading: false,
      mutate: vi.fn(),
    })
    ;(useRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] } })

    render(
      <MemoryRouter initialEntries={['/releases/release-target#phase-phase-target']}>
        <Routes>
          <Route path="/releases/:releaseId" element={<ReleasesPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Target Release' })).toBeVisible()
    expect(screen.getByText(/1 active across Target Project/)).toBeVisible()
    expect(screen.queryByText('Persisted Project Release')).not.toBeInTheDocument()
    expect(document.getElementById('phase-phase-target')).toHaveTextContent('Target phase')
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalledWith({ block: 'center' }))

    // P2 item 3: the release workflow timeline is a collapsed "Pipeline"
    // disclosure at the bottom of the detail, after Linked Test Runs.
    const pipeline = screen.getByRole('button', { name: 'Pipeline' })
    expect(pipeline).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Release workflow')).toBeNull()
    const linked = screen.getByRole('heading', { name: /Linked Test Runs/ })
    expect(linked.compareDocumentPosition(pipeline) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(pipeline)
    expect(screen.getByText('Release workflow')).toBeInTheDocument()
  })

  it('retries the routed release request after a transient detail failure', async () => {
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const routedRefetch = vi.fn()
    const listRefetch = vi.fn()
    ;(useRelease as ReturnType<typeof vi.fn>).mockReturnValue({
      data: undefined,
      error: new TypeError('Failed to fetch'),
      isLoading: false,
      mutate: routedRefetch,
    })
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({
      data: { items: [] },
      isLoading: false,
      mutate: listRefetch,
    })

    render(
      <MemoryRouter initialEntries={['/releases/release-target']}>
        <Routes>
          <Route path="/releases/:releaseId" element={<ReleasesPage />} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(routedRefetch).toHaveBeenCalledOnce()
    expect(listRefetch).not.toHaveBeenCalled()
  })

  it('records a reasoned incident from the release side panel', async () => {
    // D-118: every role opens the page; its write controls are a QA lead's.
    signInAsLead()
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const { useRuns } = await import('@/hooks/useRuns')
    const refetch = vi.fn()
    const release = {
      id: 'release-1',
      project_id: 'proj-1',
      project_name: 'Project One',
      name: 'v2.4.0',
      version: '2.4.0',
      description: 'Login revamp',
      status: 'released',
      planned_date: '2026-04-03T00:00:00Z',
      released_at: '2026-04-03T00:00:00Z',
      created_at: '2026-04-03T00:00:00Z',
      updated_at: '2026-04-03T00:00:00Z',
      phases: [],
      test_run_count: 0,
    }
    ;(useRelease as ReturnType<typeof vi.fn>).mockReturnValue({
      data: {
        ...release,
        linked_runs: [],
        outcomes: [{
          id: 'outcome-1',
          release_id: 'release-1',
          project_id: 'proj-1',
          outcome_kind: 'rollback',
          reason: 'Database saturation after rollout',
          marked_by_user_id: 'user-1',
          marked_at: '2026-04-04T00:00:00Z',
        }],
        metrics: {
          total_runs: 0,
          total_tests: 0,
          total_passed: 0,
          total_failed: 0,
          avg_pass_rate: null,
        },
      },
      isLoading: false,
      mutate: refetch,
    })
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({
      data: { items: [release] },
      isLoading: false,
      mutate: vi.fn(),
    })
    ;(useRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] } })
    const markOutcome = vi.spyOn(releasesService, 'markOutcome').mockResolvedValue({
      id: 'outcome-2',
      release_id: 'release-1',
      project_id: 'proj-1',
      outcome_kind: 'incident',
      reason: 'Checkout failures increased after deploy',
      marked_by_user_id: 'user-1',
      marked_at: '2026-04-05T00:00:00Z',
    })

    render(
      <MemoryRouter initialEntries={['/releases']}>
        <Routes>
          <Route path="/releases" element={<ReleasesPage />} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByLabelText(/v2\.4\.0 2\.4\.0/))
    const panel = await screen.findByRole('complementary', { name: 'v2.4.0 2.4.0' })
    expect(within(panel).getByRole('heading', { name: 'Production outcome' })).toBeInTheDocument()
    expect(within(panel).getByText('Database saturation after rollout')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Reason'), {
      target: { value: 'Checkout failures increased after deploy' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Mark incident' }))

    await waitFor(() => {
      expect(markOutcome).toHaveBeenCalledWith(
        'release-1',
        'incident',
        'Checkout failures increased after deploy',
      )
    })
    expect(refetch).toHaveBeenCalled()
  })
})

/**
 * UX redesign P5 item 5: on the list a release's detail is a drill-down in a
 * side panel, not an inline expansion under its card; "Open full page" goes
 * to `/releases/:releaseId`, where the detail IS the page. The two "(planned)"
 * header controls are gone.
 */
describe('ReleasesPage — the release detail in a side panel (P5)', () => {
  const RELEASE = {
    id: 'release-1',
    project_id: 'proj-1',
    project_name: 'Project One',
    name: 'Checkout 2.5',
    version: '2.5.0',
    description: 'Payment retries',
    status: 'in_progress',
    planned_date: '2026-04-10T00:00:00Z',
    released_at: null,
    created_at: '2026-04-01T00:00:00Z',
    updated_at: '2026-04-01T00:00:00Z',
    phases: [],
    test_run_count: 1,
  }
  const OTHER = { ...RELEASE, id: 'release-2', name: 'Checkout 2.6', version: '2.6.0', description: null, status: 'planning' }
  const detailOf = (id: string) => ({
    ...(id === OTHER.id ? OTHER : RELEASE),
    linked_runs: [],
    outcomes: [],
    metrics: { total_runs: 1, total_tests: 10, total_passed: 9, total_failed: 1, avg_pass_rate: 90 },
  })

  beforeEach(async () => {
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const { useRuns } = await import('@/hooks/useRuns')
    ;(useRelease as ReturnType<typeof vi.fn>).mockImplementation((id: string | null) => ({
      data: id ? detailOf(id) : undefined,
      isLoading: false,
      mutate: vi.fn(),
    }))
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({
      data: { items: [RELEASE, OTHER] },
      isLoading: false,
      mutate: vi.fn(),
    })
    ;(useRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] } })
  })

  function renderAt(path: string) {
    return render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/releases" element={<ReleasesPage />} />
          <Route path="/releases/:releaseId" element={<><ReleasesPage /><p>full page route</p></>} />
        </Routes>
      </MemoryRouter>,
    )
  }

  const card = (name: RegExp) => screen.getByRole('article', { name })

  it('opens a release in a side panel, not under its card', () => {
    const { container } = renderAt('/releases')
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /Linked Test Runs/ })).not.toBeInTheDocument()

    fireEvent.click(card(/^Checkout 2\.5 2\.5\.0/))

    const panel = screen.getByRole('complementary', { name: 'Checkout 2.5 2.5.0' })
    expect(within(panel).getByRole('heading', { name: 'Linked Test Runs (0)' })).toBeInTheDocument()
    expect(within(panel).getByText('Payment retries')).toBeInTheDocument()
    // Nothing expanded inline: the list column holds the cards only.
    const list = container.querySelector('[data-primary]') as HTMLElement
    expect(within(list).getAllByRole('article')).toHaveLength(2)
    expect(within(list).queryByRole('heading', { name: /Linked Test Runs/ })).not.toBeInTheDocument()
    expect(list.contains(panel)).toBe(false)
  })

  it('"active" counts planning and in progress, not released or cancelled (browser E2E pass)', async () => {
    const { useReleases } = await import('@/hooks/useReleases')
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({
      data: {
        items: [
          RELEASE, // in progress
          OTHER, // planning
          { ...RELEASE, id: 'release-3', name: 'Checkout 2.4', version: '2.4.0', status: 'released' },
          { ...RELEASE, id: 'release-4', name: 'Checkout 2.3', version: '2.3.0', status: 'cancelled' },
        ],
      },
      isLoading: false,
      mutate: vi.fn(),
    })
    renderAt('/releases')
    // It said "4 active" over one released and one cancelled release.
    expect(screen.getByText(/^2 active across .* · 1 in progress · \d+ blocked$/)).toBeInTheDocument()
  })

  it('a release with no pass rate yet reads "—", never "—%" (browser E2E pass)', async () => {
    const { useRelease } = await import('@/hooks/useReleases')
    ;(useRelease as ReturnType<typeof vi.fn>).mockImplementation((id: string | null) => ({
      data: id
        ? { ...detailOf(id), metrics: { total_runs: 0, total_tests: 0, total_passed: 0, total_failed: 0, avg_pass_rate: id === RELEASE.id ? 90 : null } }
        : undefined,
      isLoading: false,
      mutate: vi.fn(),
    }))
    // Issue 992: this tile is the all-executions rate and says so; "Pass rate" alone is the gate's headline.
    const tile = (panel: HTMLElement) => within(panel).getByText('All executions').nextElementSibling as HTMLElement
    renderAt('/releases')
    fireEvent.click(card(/^Checkout 2\.6 2\.6\.0/))
    expect(tile(screen.getByRole('complementary'))).toHaveTextContent(/^—$/)
    fireEvent.click(screen.getByRole('button', { name: 'Close release' }))
    fireEvent.click(card(/^Checkout 2\.5 2\.5\.0/))
    expect(tile(screen.getByRole('complementary'))).toHaveTextContent(/^90\.0%$/)
    // Issue 992: the strip's rate is named for its population and no tile in it is a bare "Pass rate".
    const strip = screen.getByRole('complementary').querySelector('[data-release-metric="All executions"]') as HTMLElement
    expect(strip).toHaveTextContent(/^All executions90\.0%$/)
    // What it counts is ONE line under the strip, not inside the tile: there it wrapped to four lines on the
    // release's own page and made all five tiles twice as tall.
    const note = screen.getByRole('complementary').querySelector('[data-release-metric-note]') as HTMLElement
    expect(note).toHaveTextContent(/^All executions: pass rate, averaged over the linked runs\.$/)
    expect(strip.contains(note)).toBe(false)
    expect(screen.getByRole('complementary').querySelector('[data-release-metric="Pass Rate"], [data-release-metric="Pass rate"]')).toBeNull()
  })

  it('closes, and opens another release in its place', () => {
    renderAt('/releases')
    fireEvent.click(card(/^Checkout 2\.5 2\.5\.0/))
    fireEvent.click(screen.getByRole('button', { name: 'Close release' }))
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()

    fireEvent.click(card(/^Checkout 2\.6 2\.6\.0/))
    expect(screen.getByRole('complementary', { name: 'Checkout 2.6 2.6.0' })).toBeInTheDocument()
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
  })

  it('links to the full page and offers Edit and Delete in its footer', () => {
    // D-118: every role opens the page; its write controls are a QA lead's.
    signInAsLead()
    renderAt('/releases')
    fireEvent.click(card(/^Checkout 2\.5 2\.5\.0/))
    const panel = screen.getByRole('complementary', { name: 'Checkout 2.5 2.5.0' })
    const full = within(panel).getByRole('link', { name: /Open full page/ })
    expect(full).toHaveAttribute('href', '/releases/release-1')
    expect(within(panel).getByRole('button', { name: 'Delete' })).toBeInTheDocument()

    // Edit opens the release form INSIDE the pane (W27 PAN-02: in the page,
    // at the top of the release).
    fireEvent.click(within(panel).getByRole('button', { name: 'Edit' }))
    const editor = screen.getByRole('region', { name: 'Edit Release' })
    expect(panel.contains(editor)).toBe(true)
    expect(screen.getByDisplayValue('Checkout 2.5')).toBeInTheDocument()

    fireEvent.click(full)
    expect(screen.getByText('full page route')).toBeInTheDocument()
  })

  it('renders the detail as the page itself on /releases/:releaseId, with no panel', () => {
    // D-118: every role opens the page; its write controls are a QA lead's.
    signInAsLead()
    const { container } = renderAt('/releases/release-1')
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(within(primary).getByRole('heading', { name: 'Linked Test Runs (0)' })).toBeInTheDocument()
    expect(within(primary).getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    // The card does not toggle the detail away on its own page.
    fireEvent.click(card(/^Checkout 2\.5 2\.5\.0/))
    expect(within(primary).getByRole('heading', { name: 'Linked Test Runs (0)' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
  })

  it('has a compact header with its help topic, the List | Calendar toggle, New release and the ⋯ menu', () => {
    // D-118: every role opens the page; its write controls are a QA lead's.
    signInAsLead()
    const { container } = renderAt('/releases')
    const header = container.querySelector('[data-page-header]') as HTMLElement
    expect(header).toHaveAttribute('data-compact', 'true')
    expect(within(header).getByRole('button', { name: 'Help: Releases' })).toHaveAttribute('data-help-topic', 'releases')
    expect(within(header).getByRole('button', { name: /New release/ })).toBeEnabled()
    // W11 REL-06: the former stubs are built (the toggle, and the exports in the ⋯ menu); no "(planned)" label.
    expect(within(header).getByRole('button', { name: 'List' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(header).getByRole('button', { name: 'Calendar' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByText('(planned)')).not.toBeInTheDocument()
    // help + List + Calendar + Sync releases + New release + ⋯ (a QA lead's header)
    expect(within(header).getAllByRole('button').map(b => b.getAttribute('aria-label') ?? b.textContent?.trim()))
      .toEqual(['Help: Releases', 'List', 'Calendar', 'Sync releases', 'New release', 'More actions'])
  })

  it('says a planned release with no phases is scoped from its detail; a QA lead may copy or draft its phases', () => {
    renderAt('/releases')
    const planned = card(/^Checkout 2\.6 2\.6\.0/)
    expect(within(planned).getByText('No phases scoped yet')).toBeInTheDocument()
    expect(within(planned).getByText("Add Checkout 2.6's phases in its detail.")).toBeInTheDocument()
    // Below QA lead: the callout's text only. (Issue 1000: the card's name is the button that opens the release.)
    expect(within(planned).getAllByRole('button').map(b => b.textContent?.trim())).toEqual(['Checkout 2.6'])
    cleanup()

    useAuthStore.setState({ user: { id: 'lead', role: 'QA_LEAD' } as never })
    try {
      renderAt('/releases')
      const lead = card(/^Checkout 2\.6 2\.6\.0/)
      // The Release actions menu (Set as active release), then the callout's two working controls.
      expect(within(lead).getAllByRole('button').map(b => b.getAttribute('aria-label') ?? b.textContent?.trim()))
        .toEqual(['Checkout 2.6', 'Release actions', 'Copy phases from…', 'Draft from a PRD…'])
    } finally {
      useAuthStore.setState({ user: null })
    }
  })
})

/**
 * UX redesign P6 (the fold budget, `02-design-spec.md` §2): the list started
 * 466 px down because a verdict band AND a KPI strip stood side by side above
 * it. Now: header · one toolbar row · ONE StatusBanner · the list, and what
 * the band and the strip said beyond the banner's line is in the collapsed
 * "Release health · this week" disclosure under the list — moved, not lost.
 */
describe('ReleasesPage — one banner above the list, the rest under it (P6)', () => {
  const phase = (id: string, name: string, status: string, order: number) => ({
    id,
    release_id: 'rel-active',
    name,
    phase_type: 'qa_testing',
    status,
    description: null,
    order_index: order,
    planned_start: null,
    planned_end: null,
    actual_start: null,
    actual_end: null,
    exit_criteria: null,
    notes: null,
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-01T00:00:00Z',
  })
  const base = {
    project_id: 'proj-1',
    project_name: 'Project One',
    description: null,
    planned_date: null,
    released_at: null as string | null,
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-01T00:00:00Z',
    phases: [] as ReturnType<typeof phase>[],
    test_run_count: 0,
  }
  /** In progress with a failed phase (a red blocker), one planned, one shipped two days ago. */
  const RELEASES = [
    {
      ...base,
      id: 'rel-active',
      name: '2026.11',
      version: '2026.11',
      status: 'in_progress',
      phases: [phase('ph-1', 'Smoke', 'completed', 1), phase('ph-2', 'Regression', 'failed', 2)],
    },
    { ...base, id: 'rel-planned', name: '2026.12', version: '2026.12', status: 'planning' },
    {
      ...base,
      id: 'rel-shipped',
      name: '2026.10',
      version: '2026.10',
      status: 'released',
      released_at: new Date(Date.now() - 2 * 24 * 3600 * 1000).toISOString(),
    },
  ]

  beforeEach(async () => {
    localStorage.clear()
    projectStoreState.activeProjectId = 'proj-1'
    projectStoreState.activeProject = { id: 'proj-1', name: 'Project One' }
    projectStoreState.projects = [{ id: 'proj-1', name: 'Project One' }]
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const { useRuns } = await import('@/hooks/useRuns')
    ;(useRelease as ReturnType<typeof vi.fn>).mockImplementation((id: string | null) => ({
      data: id
        ? {
            ...RELEASES.find((r) => r.id === id),
            linked_runs: [],
            outcomes: [],
            metrics: { total_runs: 0, total_tests: 0, total_passed: 0, total_failed: 0, avg_pass_rate: null },
          }
        : undefined,
      isLoading: false,
      mutate: vi.fn(),
    }))
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: RELEASES }, isLoading: false, mutate: vi.fn() })
    ;(useRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] } })
  })

  function renderAt(path: string) {
    return render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/releases" element={<ReleasesPage />} />
          <Route path="/releases/:releaseId" element={<ReleasesPage />} />
        </Routes>
      </MemoryRouter>,
    )
  }

  const follows = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
  /** The release health disclosure (a release's own detail has a "Pipeline" one too). */
  const healthDisclosure = () =>
    screen.getByRole('button', { name: /Release health · this week/ }).closest('[data-disclosure]') as HTMLElement

  it('has ONE banner above the list — after the toolbar, no KPI cards — and the disclosure under it', () => {
    const { container } = renderAt('/releases')
    const banners = container.querySelectorAll('[data-status-banner]')
    expect(banners).toHaveLength(1)
    const toolbar = screen.getByPlaceholderText('Search releases, owners, versions…')
    const primary = container.querySelector('[data-primary]') as HTMLElement
    const disclosure = healthDisclosure()
    expect(follows(toolbar, banners[0]), 'the banner follows the toolbar row').toBe(true)
    expect(follows(banners[0], primary), 'the list follows the banner').toBe(true)
    expect(primary.contains(disclosure)).toBe(false)
    expect(follows(primary, disclosure), 'the release health disclosure follows the list').toBe(true)
    // No KPI card anywhere but the banner's facts (the strip is in the closed disclosure).
    const cards = screen.queryAllByText('Released · 30d').filter((el) => !el.closest('[data-status-banner]'))
    expect(cards).toHaveLength(0)
    expect(disclosure).toHaveAttribute('data-open', 'false')
  })

  it('the banner names the release that ships next, its gate and the counts, and opens it in the side panel', () => {
    const { container } = renderAt('/releases')
    const banner = container.querySelector('[data-status-banner]') as HTMLElement
    expect(within(banner).getByText('NOT EVALUATED')).toBeInTheDocument()
    expect(within(banner).getByText(/^2026\.11 is in progress, not evaluated yet/)).toBeInTheDocument()
    expect(Array.from(banner.querySelectorAll('[data-banner-fact]'), (f) => f.textContent)).toEqual([
      'Open blockers 1',
      'Ready to release 0',
      'Blocked 1',
      'Released · 30d 1',
    ])
    fireEvent.click(within(banner).getByRole('button', { name: 'Open 2026.11 →' }))
    expect(screen.getByRole('complementary', { name: '2026.11' })).toBeInTheDocument()
  })

  it('keeps every fact of the former band and strip: the gate lede, the top blockers and the four counts, under the list', () => {
    renderAt('/releases')
    const toggle = screen.getByRole('button', { name: /Release health · this week/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    // Closed, it still says the two counts the banner does not.
    expect(toggle).toHaveTextContent('1 in progress · 1 released in 30 days')
    fireEvent.click(toggle)
    expect(screen.getByText(NEVER_EVALUATED_LEDE)).toBeInTheDocument()
    const blockers = screen.getByRole('list', { name: 'Top blockers on 2026.11' })
    expect(within(blockers).getByText('Regression failed')).toBeInTheDocument()
    const details = within(healthDisclosure())
    for (const label of ['In progress', 'Ready to release', 'Blocked', 'Released · 30d']) {
      expect(details.getByText(label), label).toBeInTheDocument()
    }
    // The In progress card's value is the count: one.
    const inProgressCard = details.getByText('In progress').closest('div')?.parentElement as HTMLElement
    expect(inProgressCard.querySelector('.tabular-nums')).toHaveTextContent('1')
  })

  it("on a release's own page the banner has no Open action: the release is the page", () => {
    const { container } = renderAt('/releases/rel-active')
    const banner = container.querySelector('[data-status-banner]') as HTMLElement
    expect(within(banner).getByText(/^2026\.11 is in progress/)).toBeInTheDocument()
    expect(within(banner).queryByRole('button')).not.toBeInTheDocument()
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(primary.contains(healthDisclosure())).toBe(false)
    expect(follows(primary, healthDisclosure())).toBe(true)
  })
})

// HON-07: the empty state promised "clone from an org template"; no template
// or clone exists, and an empty project has nothing to clone from.
describe('ReleasesPage — the empty state promises only what exists (HON-07)', () => {
  beforeEach(async () => {
    projectStoreState.activeProjectId = 'proj-1'
    projectStoreState.activeProject = { id: 'proj-1', name: 'Project One' }
    projectStoreState.projects = [{ id: 'proj-1', name: 'Project One' }]
    const { useRelease, useReleases } = await import('@/hooks/useReleases')
    const { useRuns } = await import('@/hooks/useRuns')
    ;(useReleases as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] }, isLoading: false, mutate: vi.fn() })
    ;(useRelease as ReturnType<typeof vi.fn>).mockReturnValue({ data: undefined, isLoading: false, mutate: vi.fn() })
    ;(useRuns as ReturnType<typeof vi.fn>).mockReturnValue({ data: { items: [] } })
  })

  it('an empty project says "Create your first release", with no template or clone promise', () => {
    render(
      <MemoryRouter initialEntries={['/releases']}>
        <Routes><Route path="/releases" element={<ReleasesPage />} /></Routes>
      </MemoryRouter>,
    )
    expect(screen.getByText('No releases yet')).toBeInTheDocument()
    expect(screen.getByText('Create your first release')).toBeInTheDocument()
    expect(screen.queryByText(/template|clone/i)).toBeNull()
    expect(screen.getByRole('button', { name: /Create release/ })).toBeInTheDocument()
  })
})
