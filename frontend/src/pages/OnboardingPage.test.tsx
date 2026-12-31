import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '@/store/authStore'
import { backendUrl } from '@/services/api'
import OnboardingPage from './OnboardingPage'

// The API's address as this build reaches it: the page's own origin, or the address in VITE_API_BASE_URL
// (CI sets one). `api.backendUrl.test.ts` covers what backendUrl gives for each.
const API_ADDRESS = backendUrl('/').replace(/\/+$/, '')

type MockProject = { id: string; name: string }

const { mockProjectState, mockCliWheel } = vi.hoisted(() => ({
  mockProjectState: {
    activeProjectId: 'proj-1' as string | null,
    activeProject: { id: 'proj-1', name: 'Project One' } as { id: string; name: string } | null,
    /** The list the top bar has already read (the store's `projects`). */
    projects: [] as { id: string; name: string }[],
    setActiveProject: vi.fn(),
    refreshProjects: vi.fn(async (): Promise<{ id: string; name: string }[]> => []),
  },
  mockCliWheel: {
    data: {
      available: true,
      version: '0.4.0',
      filename: 'testlookup_cli-0.4.0-py3-none-any.whl',
      download_url: '/api/v1/sdk/cli/testlookup_cli-0.4.0-py3-none-any.whl',
    },
    isLoading: false,
    error: undefined,
  },
}))

// The Upload from the CLI panel reads the wheel this server offers (public route).
vi.mock('@/hooks/useCliWheel', () => ({ useCliWheel: () => mockCliWheel }))

vi.mock('@/services/onboardingService', () => ({
  onboardingService: {
    detectProgress: vi.fn(),
    skipStep: vi.fn(),
    restoreStep: vi.fn(),
  },
}))

vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: vi.fn((selector: (state: typeof mockProjectState) => unknown) =>
    selector(mockProjectState)),
}))

vi.mock('react-hot-toast', () => ({
  default: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

describe('OnboardingPage', () => {
  afterEach(() => {
    useAuthStore.setState({ user: null })
  })

  it('renders the activation workflow and onboarding steps', async () => {
    const { onboardingService } = await import('@/services/onboardingService')

    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue({
      project_id: 'proj-1',
      steps: [
        {
          key: 'create_project',
          label: 'Create Project',
          description: 'Add a project',
          status: 'completed',
          completed_at: '2026-04-03T15:00:00Z',
        },
        {
          key: 'upload_run',
          label: 'Upload Run',
          description: 'Load a run',
          status: 'pending',
          completed_at: null,
        },
      ],
      completed_count: 1,
      total_count: 2,
      progress_pct: 50,
      is_complete: false,
    })

    render(
      <MemoryRouter initialEntries={['/getting-started']}>
        <Routes>
          <Route path="/getting-started" element={<OnboardingPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect((await screen.findAllByText(/Upload Run/i)).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Create Project/i).length).toBeGreaterThan(0)
    expect(screen.getByText(/Setup Progress/i)).toBeInTheDocument()

    // P2 item 3: the activation workflow is a collapsed "Pipeline" disclosure
    // at the bottom of the page, after the steps; nothing renders until opened.
    const pipeline = screen.getByRole('button', { name: 'Pipeline' })
    expect(pipeline).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(/Activation workflow/i)).toBeNull()
    const lastStep = screen.getAllByText(/Upload Run/i)[0]
    expect(lastStep.compareDocumentPosition(pipeline) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(pipeline)
    expect(screen.getByText(/Activation workflow/i)).toBeInTheDocument()
  })

  it('breaks the progress count into completed vs skipped, not the folded percentage', async () => {
    // The backend folds skipped steps into completed_count / progress_pct, so
    // the bar can read 100% with steps only skipped. The card must still show
    // how many were actually done vs. skipped, derived from the step statuses.
    mockProjectState.activeProjectId = 'proj-breakdown'
    mockProjectState.activeProject = { id: 'proj-breakdown', name: 'Breakdown Project' }

    const { onboardingService } = await import('@/services/onboardingService')

    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue({
      project_id: 'proj-breakdown',
      steps: [
        { key: 'create_project', label: 'Create Project', description: 'Add a project', status: 'completed', completed_at: '2026-04-03T15:00:00Z' },
        { key: 'upload_run', label: 'Upload Run', description: 'Load a run', status: 'completed', completed_at: '2026-04-03T15:00:00Z' },
        { key: 'connect_jira', label: 'Connect Jira', description: 'Link Jira', status: 'skipped', completed_at: null },
      ],
      // Backend counts the skipped step as done: 3/3 -> 100%.
      completed_count: 3,
      total_count: 3,
      progress_pct: 100,
      is_complete: true,
    })

    render(
      <MemoryRouter initialEntries={['/getting-started']}>
        <Routes>
          <Route path="/getting-started" element={<OnboardingPage />} />
        </Routes>
      </MemoryRouter>,
    )

    // Two of three were actually completed; the skipped one is called out
    // separately rather than inflating the "completed" count.
    expect(await screen.findByText(/2 of 3/)).toBeInTheDocument()
    expect(screen.getByText(/steps completed/)).toBeInTheDocument()
    expect(screen.getByText(/1 skipped/)).toBeInTheDocument()
  })

  it('exposes the setup bar as an accessible progressbar carrying the done/skipped breakdown', async () => {
    // The setup bar used to be an anonymous styled div — assistive tech could
    // neither announce it as progress nor read its value. It now carries
    // role=progressbar with aria-valuenow tracking the visible fill, and an
    // aria-valuetext that gives a screen-reader user the same done-vs-skipped
    // nuance the sighted breakdown line shows (the backend folds skipped steps
    // into the percentage, so 100% can hide steps only skipped).
    mockProjectState.activeProjectId = 'proj-a11y'
    mockProjectState.activeProject = { id: 'proj-a11y', name: 'A11y Project' }

    const { onboardingService } = await import('@/services/onboardingService')

    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue({
      project_id: 'proj-a11y',
      steps: [
        { key: 'create_project', label: 'Create Project', description: 'Add a project', status: 'completed', completed_at: '2026-04-03T15:00:00Z' },
        { key: 'upload_run', label: 'Upload Run', description: 'Load a run', status: 'completed', completed_at: '2026-04-03T15:00:00Z' },
        { key: 'connect_jira', label: 'Connect Jira', description: 'Link Jira', status: 'skipped', completed_at: null },
      ],
      completed_count: 3,
      total_count: 3,
      progress_pct: 100,
      is_complete: true,
    })

    render(
      <MemoryRouter initialEntries={['/getting-started']}>
        <Routes>
          <Route path="/getting-started" element={<OnboardingPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const bar = await screen.findByRole('progressbar', { name: /setup progress/i })
    expect(bar).toHaveAttribute('aria-valuenow', '100')
    expect(bar).toHaveAttribute('aria-valuemin', '0')
    expect(bar).toHaveAttribute('aria-valuemax', '100')
    // The valuetext distinguishes the 2 truly-completed steps from the 1 skipped
    // one, rather than a bare "100%".
    expect(bar).toHaveAttribute('aria-valuetext', '100% — 2 of 3 steps completed, 1 skipped')
  })

  it('offers a Restore control for a skipped step and calls restoreStep', async () => {
    // A skip used to be a dead end — the card dimmed to opacity-50 with no
    // control. A self-hoster who skipped by accident must be able to reopen it.
    // A distinct project id keeps this case out of SWR's per-project cache,
    // so the skipped-step status below is what the page actually renders.
    mockProjectState.activeProjectId = 'proj-restore'
    mockProjectState.activeProject = { id: 'proj-restore', name: 'Restore Project' }
    // Skip and Restore are QA-lead writes on the server (S-D-7).
    useAuthStore.setState({ user: { id: 'u-lead', role: 'QA_LEAD' } as never })

    const { onboardingService } = await import('@/services/onboardingService')

    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue({
      project_id: 'proj-restore',
      steps: [
        {
          key: 'connect_jira',
          label: 'Connect Jira',
          description: 'Link Jira',
          status: 'skipped',
          completed_at: null,
        },
      ],
      completed_count: 1,
      total_count: 1,
      progress_pct: 100,
      is_complete: true,
    })
    const restoreStep = onboardingService.restoreStep as ReturnType<typeof vi.fn>
    restoreStep.mockClear()
    restoreStep.mockResolvedValue({
      project_id: 'proj-restore',
      steps: [
        {
          key: 'connect_jira',
          label: 'Connect Jira',
          description: 'Link Jira',
          status: 'pending',
          completed_at: null,
        },
      ],
      completed_count: 0,
      total_count: 1,
      progress_pct: 0,
      is_complete: false,
    })

    render(
      <MemoryRouter initialEntries={['/getting-started']}>
        <Routes>
          <Route path="/getting-started" element={<OnboardingPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const restore = await screen.findByRole('button', { name: /restore/i })
    fireEvent.click(restore)
    await waitFor(() =>
      expect(restoreStep).toHaveBeenCalledWith('proj-restore', 'connect_jira'),
    )
  })

  it('gives a Viewer neither Skip nor Restore: the server takes them from a QA lead only (S-D-7)', async () => {
    mockProjectState.activeProjectId = 'proj-viewer'
    mockProjectState.activeProject = { id: 'proj-viewer', name: 'Viewer Project' }
    useAuthStore.setState({ user: { id: 'u-viewer', role: 'VIEWER' } as never })

    const { onboardingService } = await import('@/services/onboardingService')
    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue({
      project_id: 'proj-viewer',
      steps: [
        { key: 'connect_jira', label: 'Connect Jira', description: 'Link Jira', status: 'skipped', completed_at: null },
        { key: 'upload_run', label: 'Upload Run', description: 'Load a run', status: 'pending', completed_at: null },
      ],
      completed_count: 1,
      total_count: 2,
      progress_pct: 50,
      is_complete: false,
    })

    render(
      <MemoryRouter initialEntries={['/getting-started']}>
        <Routes>
          <Route path="/getting-started" element={<OnboardingPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Upload Run')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Set Up' }).length).toBeGreaterThan(0)
    expect(screen.queryByTitle('Skip this step')).toBeNull()
    expect(screen.queryByRole('button', { name: /restore/i })).toBeNull()
  })

  // ── Issue 987: the page never draws a progress bar with no steps ──────────

  /** Where the router is now, so a navigation can be asserted. */
  function Where() {
    return <span data-testid="where">{useLocation().pathname}</span>
  }

  /** One page render on its own SWR cache (the projects read is one fixed key). */
  function renderPage() {
    return render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <MemoryRouter initialEntries={['/getting-started']}>
          <Routes>
            <Route path="/getting-started" element={<OnboardingPage />} />
            <Route path="/projects" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </SWRConfig>,
    )
  }

  /** All Projects (the default scope), with this person's projects as the server lists them. */
  function allProjects(list: MockProject[] | Error) {
    mockProjectState.activeProjectId = '__ALL__'
    mockProjectState.activeProject = null
    mockProjectState.projects = []
    mockProjectState.setActiveProject.mockClear()
    mockProjectState.refreshProjects.mockReset()
    if (list instanceof Error) mockProjectState.refreshProjects.mockRejectedValue(list)
    else mockProjectState.refreshProjects.mockResolvedValue(list)
  }

  const STATUS = (projectId: string) => ({
    project_id: projectId,
    steps: [
      { key: 'create_project', label: 'Create a Project', description: 'Set up your first test project', status: 'completed', completed_at: '2026-04-03T15:00:00Z' },
      { key: 'upload_run', label: 'Upload Test Results', description: 'Upload a report', status: 'pending', completed_at: null },
    ],
    completed_count: 1,
    total_count: 2,
    progress_pct: 50,
    is_complete: false,
  })

  function noBareBar() {
    expect(screen.queryByRole('progressbar')).toBeNull()
    expect(screen.queryByText(/Setup Progress/i)).toBeNull()
    expect(screen.queryByText('0%')).toBeNull()
  }

  it('All Projects with several projects: a project picker stands where the checklist would, with no progress bar', async () => {
    allProjects([{ id: 'p-pay', name: 'Payments' }, { id: 'p-web', name: 'Web shop' }])
    useAuthStore.setState({ user: { id: 'u-eng', role: 'QA_ENGINEER' } as never })
    const { onboardingService } = await import('@/services/onboardingService')
    const detectProgress = onboardingService.detectProgress as ReturnType<typeof vi.fn>
    detectProgress.mockClear()

    renderPage()

    const choice = await screen.findByTestId('onboarding-project-choice')
    expect(within(choice).getByRole('heading', { name: 'Choose a project to see its setup steps' })).toBeInTheDocument()
    expect(within(choice).getByRole('button', { name: 'Payments' })).toBeInTheDocument()
    expect(within(choice).getByRole('button', { name: 'Web shop' })).toBeInTheDocument()
    noBareBar()
    // Nothing is read for a project nobody chose.
    expect(detectProgress).not.toHaveBeenCalled()
    // A QA engineer cannot create a project: the picker says who can, and offers no button for it.
    expect(within(choice).getByText('Only a QA lead or an administrator can create a project.')).toBeInTheDocument()
    expect(within(choice).queryByRole('button', { name: 'Create a project' })).toBeNull()

    fireEvent.click(within(choice).getByRole('button', { name: 'Web shop' }))
    expect(mockProjectState.setActiveProject).toHaveBeenCalledWith({ id: 'p-web', name: 'Web shop' })
  })

  it('All Projects with several projects: a QA lead is offered Create a project, which opens Projects', async () => {
    allProjects([{ id: 'p-pay', name: 'Payments' }, { id: 'p-web', name: 'Web shop' }])
    useAuthStore.setState({ user: { id: 'u-lead', role: 'QA_LEAD' } as never })

    renderPage()

    const choice = await screen.findByTestId('onboarding-project-choice')
    expect(within(choice).queryByText(/Only a QA lead or an administrator/)).toBeNull()
    fireEvent.click(within(choice).getByRole('button', { name: 'Create a project' }))
    expect(screen.getByTestId('where')).toHaveTextContent('/projects')
  })

  it('All Projects with one project: that project\'s checklist, with its name stated', async () => {
    allProjects([{ id: 'p-only', name: 'Payments' }])
    const { onboardingService } = await import('@/services/onboardingService')
    const detectProgress = onboardingService.detectProgress as ReturnType<typeof vi.fn>
    detectProgress.mockClear()
    detectProgress.mockResolvedValue(STATUS('p-only'))

    renderPage()

    expect(await screen.findByText('Upload Test Results')).toBeInTheDocument()
    expect(detectProgress).toHaveBeenCalledWith('p-only')
    expect(screen.getByTestId('onboarding-project-line')).toHaveTextContent('Setup steps for Payments (your only project)')
    expect(screen.getByRole('progressbar', { name: /setup progress/i })).toHaveAttribute('aria-valuenow', '50')
    // One project: nothing to switch to.
    expect(screen.queryByRole('button', { name: 'Choose another project' })).toBeNull()
    expect(screen.queryByTestId('onboarding-project-choice')).toBeNull()
  })

  it('no project at all, as a QA lead: the first step is Create a project, with a button to Projects', async () => {
    allProjects([])
    useAuthStore.setState({ user: { id: 'u-lead', role: 'QA_LEAD' } as never })

    renderPage()

    const first = await screen.findByTestId('onboarding-no-project')
    expect(within(first).getByRole('heading', { name: 'Step 1: Create a project' })).toBeInTheDocument()
    expect(within(first).queryByText(/Only a QA lead or an administrator/)).toBeNull()
    noBareBar()
    fireEvent.click(within(first).getByRole('button', { name: 'Create a project' }))
    expect(screen.getByTestId('where')).toHaveTextContent('/projects')
  })

  for (const role of ['VIEWER', 'TESTER', 'QA_ENGINEER']) {
    it(`no project at all, as ${role}: the first step names who can create one, with no button`, async () => {
      allProjects([])
      useAuthStore.setState({ user: { id: 'u-low', role } as never })

      renderPage()

      const first = await screen.findByTestId('onboarding-no-project')
      expect(within(first).getByRole('heading', { name: 'Step 1: Create a project' })).toBeInTheDocument()
      expect(
        within(first).getByText('Only a QA lead or an administrator can create a project. Ask one of them to create a project and add you to it.'),
      ).toBeInTheDocument()
      expect(within(first).queryByRole('button')).toBeNull()
      noBareBar()
    })
  }

  it('the list of projects cannot be read: the page says so and offers Retry, with no progress bar', async () => {
    allProjects(new Error('down'))

    renderPage()

    expect(await screen.findByTestId('onboarding-projects-unavailable')).toBeInTheDocument()
    noBareBar()
    mockProjectState.refreshProjects.mockResolvedValue([{ id: 'p-a', name: 'Alpha' }, { id: 'p-b', name: 'Beta' }])
    fireEvent.click(screen.getByRole('button', { name: /retry/i }))
    expect(await screen.findByRole('button', { name: 'Alpha' })).toBeInTheDocument()
  })

  it('a checklist that comes back with no steps is a failed read with Retry, never "Setup Progress 0%"', async () => {
    // routers/onboarding.py answers its own error with `steps: []` and 0%.
    mockProjectState.activeProjectId = 'proj-empty'
    mockProjectState.activeProject = { id: 'proj-empty', name: 'Empty Answer' }
    mockProjectState.projects = []
    const { onboardingService } = await import('@/services/onboardingService')
    const detectProgress = onboardingService.detectProgress as ReturnType<typeof vi.fn>
    detectProgress.mockClear()
    detectProgress.mockResolvedValueOnce({
      project_id: 'proj-empty', steps: [], completed_count: 0, total_count: 0, progress_pct: 0, is_complete: false,
    })

    renderPage()

    const problem = await screen.findByTestId('onboarding-steps-unavailable')
    expect(problem).toHaveTextContent('The setup steps could not be loaded')
    expect(screen.getByTestId('onboarding-project-line')).toHaveTextContent('Setup steps for Empty Answer')
    noBareBar()

    detectProgress.mockResolvedValue(STATUS('proj-empty'))
    fireEvent.click(within(problem).getByRole('button', { name: /retry/i }))
    expect(await screen.findByText('Upload Test Results')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: /setup progress/i })).toBeInTheDocument()
  })

  it('a checklist whose read fails is a failed read with Retry, never "Setup Progress 0%"', async () => {
    mockProjectState.activeProjectId = 'proj-down'
    mockProjectState.activeProject = { id: 'proj-down', name: 'Down Project' }
    mockProjectState.projects = []
    const { onboardingService } = await import('@/services/onboardingService')
    const detectProgress = onboardingService.detectProgress as ReturnType<typeof vi.fn>
    detectProgress.mockReset()
    detectProgress.mockRejectedValueOnce(new Error('boom'))

    renderPage()

    expect(await screen.findByTestId('onboarding-steps-unavailable')).toBeInTheDocument()
    noBareBar()
    detectProgress.mockResolvedValue(STATUS('proj-down'))
    fireEvent.click(screen.getByRole('button', { name: /retry/i }))
    expect(await screen.findByText('Upload Test Results')).toBeInTheDocument()
  })

  it('a selected project names itself and offers Choose another project when there are others', async () => {
    mockProjectState.activeProjectId = 'p-pay'
    mockProjectState.activeProject = { id: 'p-pay', name: 'Payments' }
    mockProjectState.projects = [{ id: 'p-pay', name: 'Payments' }, { id: 'p-web', name: 'Web shop' }]
    mockProjectState.setActiveProject.mockClear()
    const { onboardingService } = await import('@/services/onboardingService')
    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue(STATUS('p-pay'))

    renderPage()

    expect(await screen.findByText('Upload Test Results')).toBeInTheDocument()
    expect(screen.getByTestId('onboarding-project-line')).toHaveTextContent('Setup steps for Payments')
    fireEvent.click(screen.getByRole('button', { name: 'Choose another project' }))

    const choice = screen.getByTestId('onboarding-project-choice')
    expect(within(choice).getByRole('button', { name: /^Payments\s*\(selected now\)$/ })).toBeInTheDocument()
    noBareBar()
    fireEvent.click(within(choice).getByRole('button', { name: 'Web shop' }))
    expect(mockProjectState.setActiveProject).toHaveBeenCalledWith({ id: 'p-web', name: 'Web shop' })
  })

  // ── Issue 987: the Upload from the CLI panel ──────────────────────────────

  const initCommand = () =>
    within(screen.getByTestId('cli-upload-panel'))
      .getAllByRole('listitem')
      .map((li) => li.querySelector('code')?.textContent)
      .find((text) => text?.startsWith('testlookup init'))

  it('shows Upload from the CLI with the selected project\'s name in the init command', async () => {
    mockProjectState.activeProjectId = 'p-cli'
    mockProjectState.activeProject = { id: 'p-cli', name: 'Web shop' }
    mockProjectState.projects = []
    useAuthStore.setState({ user: { id: 'u-eng', role: 'QA_ENGINEER' } as never })
    const { onboardingService } = await import('@/services/onboardingService')
    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue(STATUS('p-cli'))

    renderPage()

    expect(await screen.findByRole('heading', { name: 'Upload from the CLI' })).toBeInTheDocument()
    expect(initCommand()).toBe(`testlookup init --url ${API_ADDRESS} --project "Web shop"`)
  })

  it('in the project picker the panel names no project: init asks', async () => {
    allProjects([{ id: 'p-pay', name: 'Payments' }, { id: 'p-web', name: 'Web shop' }])
    useAuthStore.setState({ user: { id: 'u-eng', role: 'QA_ENGINEER' } as never })

    renderPage()

    await screen.findByTestId('onboarding-project-choice')
    expect(initCommand()).toBe(`testlookup init --url ${API_ADDRESS}`)
  })

  it('/getting-started#upload-from-the-cli scrolls to the panel (the Home first-run card links there)', async () => {
    mockProjectState.activeProjectId = 'p-hash'
    mockProjectState.activeProject = { id: 'p-hash', name: 'Hash Project' }
    mockProjectState.projects = []
    const { onboardingService } = await import('@/services/onboardingService')
    ;(onboardingService.detectProgress as ReturnType<typeof vi.fn>).mockResolvedValue(STATUS('p-hash'))
    const scrolled: string[] = []
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = function scrollIntoView(this: Element) { scrolled.push(this.id) }
    try {
      render(
        <SWRConfig value={{ provider: () => new Map() }}>
          <MemoryRouter initialEntries={['/getting-started#upload-from-the-cli']}>
            <Routes>
              <Route path="/getting-started" element={<OnboardingPage />} />
            </Routes>
          </MemoryRouter>
        </SWRConfig>,
      )
      await screen.findByRole('heading', { name: 'Upload from the CLI' })
      await waitFor(() => expect(scrolled).toEqual(['upload-from-the-cli']))
    } finally {
      Element.prototype.scrollIntoView = original
    }
  })

  it('D-13: with no project the subtitle is plain ("Start by creating a project"), not "AI-powered test intelligence"', async () => {
    // A stored `null` selection (an older version) is read as All Projects since issue 987:
    // the page asks for the person's projects in place of the old "Select a project first".
    allProjects([])
    mockProjectState.activeProjectId = null
    try {
      renderPage()
      expect(await screen.findByText('Start by creating a project')).toBeInTheDocument()
      expect(screen.getByTestId('onboarding-no-project')).toBeInTheDocument()
      expect(screen.queryByText(/AI-powered/)).toBeNull()
    } finally {
      mockProjectState.activeProjectId = 'proj-1'
      mockProjectState.activeProject = { id: 'proj-1', name: 'Project One' }
    }
  })
})
