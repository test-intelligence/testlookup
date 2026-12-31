/**
 * Tests for ProjectDataPage — the ADMIN-only reset page.
 *
 * Focus areas (the safety invariants the user asked for):
 *   1. Non-ADMIN users see no controls.
 *   2. The danger-zone buttons are disabled in All-Projects mode.
 *   3. The confirm modal's Delete button stays disabled until the user
 *      types the project name verbatim.
 *   4. A confirmed reset POSTs to projectsService.reset with the right
 *      payload.
 */
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi, beforeEach } from 'vitest'

import ProjectDataPage from './ProjectDataPage'
import { expectTemplateHeader } from '@/test/expectTemplateHeader'

// Mock the service so no real network call happens; per-test handles
// let us inject success / error / inspect the call.
const mockReset = vi.fn()
vi.mock('@/services/projectsService', () => ({
  projectsService: {
    reset: (...args: unknown[]) => mockReset(...args),
  },
}))

vi.mock('react-hot-toast', () => ({
  default: { success: vi.fn(), error: vi.fn() },
}))

// W24: the page's two reads and the cards' job poll / writes (the unit-test network guard).
interface ListRead {
  data?: { items: unknown[]; total: number }
  error?: unknown
  mutate: () => void
}
const emptyRead = (): ListRead => ({ data: { items: [], total: 0 }, error: undefined, mutate: () => undefined })
const failedRead = (): ListRead => ({ data: undefined, error: new Error('x'), mutate: () => undefined })
const mockUseExports = vi.fn((_projectId: string | null): ListRead => emptyRead())
const mockUseImports = vi.fn((_enabled: boolean): ListRead => emptyRead())
vi.mock('@/hooks/useProjectDataJobs', () => ({
  useProjectExports: (projectId: string | null) => mockUseExports(projectId),
  useMyImports: (enabled: boolean) => mockUseImports(enabled),
  useProjectDataJob: () => ({ data: undefined, error: undefined, mutate: vi.fn() }),
  // W30: the Export card's estimate read — never enabled on the default page (nothing is ticked).
  useExportEstimate: () => ({ data: undefined, error: undefined, mutate: vi.fn() }),
}))
vi.mock('@/services/projectDataService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/projectDataService')>()),
  projectDataService: { startExport: vi.fn(), downloadExport: vi.fn(), startImport: vi.fn(), importArchive: vi.fn() },
}))

const mockActiveProject = {
  id: 'proj-uuid-1',
  name: 'GoogleSearch',
}

const mockPermissions: { isAdmin: boolean; canAccessManagement?: boolean } = { isAdmin: true }
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => mockPermissions,
}))

// The role in the active project, which the export needs beside the one on the instance.
const mockInProject: { permissions?: { project_id: string; project_role: string | null }; error?: Error } = {}
const mockUseMyPermissions = vi.fn((_projectId?: string | null, _options?: { enabled?: boolean }) => mockInProject)
vi.mock('@/hooks/useMyPermissions', () => ({
  useMyPermissions: (projectId?: string | null, options?: { enabled?: boolean }) => mockUseMyPermissions(projectId, options),
}))

const mockProjectStore = {
  activeProject: mockActiveProject as { id: string; name: string } | null,
  activeProjectId: 'proj-uuid-1' as string,
}
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: 'all',
  useProjectStore: (
    selector: (s: { activeProject: unknown; activeProjectId: string }) => unknown,
  ) => selector(mockProjectStore),
}))

function renderPage() {
  return render(
    <MemoryRouter>
      <ProjectDataPage />
    </MemoryRouter>,
  )
}

describe('ProjectDataPage', () => {
  beforeEach(() => {
    mockReset.mockReset()
    mockPermissions.isAdmin = true
    mockProjectStore.activeProject = { ...mockActiveProject }
    mockProjectStore.activeProjectId = 'proj-uuid-1'
  })

  // W24 (deliberate): a QA lead may now export, so the refusal is for roles below QA lead.
  it('renders an access-denied empty state below QA lead', () => {
    mockPermissions.isAdmin = false
    mockPermissions.canAccessManagement = false
    renderPage()
    expect(screen.getByText('QA lead access required')).toBeInTheDocument()
    expect(screen.getByText('Project data is limited to QA leads and administrators.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /delete test runs/i })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Export' })).toBeNull()
  })

  it('disables both danger buttons when in All-Projects mode', () => {
    mockProjectStore.activeProject = null
    mockProjectStore.activeProjectId = 'all'
    renderPage()

    const runsBtn = screen.getByRole('button', { name: /delete test runs/i })
    const fullBtn = screen.getByRole('button', { name: /wipe project data/i })
    expect(runsBtn).toBeDisabled()
    expect(fullBtn).toBeDisabled()
    expect(
      screen.getByText(/select a specific project from the picker/i),
    ).toBeInTheDocument()
  })

  it('warns that a full reset also removes Bitbucket connections and accepted pull request evidence', () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: /wipe project data/i }))
    expect(screen.getByText(/bitbucket_integrations/i)).toHaveTextContent('Bitbucket connections and credentials')
    expect(screen.getByText(/generation_batches \(pull requests only\)/i)).toHaveTextContent(
      'generation_change_evidence (including accepted cases)',
    )
    expect(mockReset).not.toHaveBeenCalled()
  })

  it('keeps the confirm button disabled until the project name is typed exactly', () => {
    renderPage()

    // Open the modal via the runs button.
    fireEvent.click(screen.getByRole('button', { name: /delete test runs/i }))

    // The modal's Delete button is rendered with the same accessible label
    // as the row button — disambiguate by finding the one with aria-disabled.
    const input = screen.getByLabelText(/type .* to confirm/i)
    const buttons = screen
      .getAllByRole('button', { name: /delete test runs/i })
      .filter((b) => b.getAttribute('aria-disabled') !== null)
    expect(buttons.length).toBeGreaterThan(0)
    const confirmBtn = buttons[0]

    expect(confirmBtn).toBeDisabled()

    // Wrong case — must reject.
    fireEvent.change(input, { target: { value: 'googlesearch' } })
    expect(confirmBtn).toBeDisabled()

    // Exact match enables the button.
    fireEvent.change(input, { target: { value: 'GoogleSearch' } })
    expect(confirmBtn).not.toBeDisabled()
  })

  it('calls projectsService.reset with the right payload on confirm', async () => {
    mockReset.mockResolvedValue({
      mode: 'runs',
      deleted: { test_runs: 5 },
    })
    renderPage()

    fireEvent.click(screen.getByRole('button', { name: /delete test runs/i }))
    fireEvent.change(screen.getByLabelText(/type .* to confirm/i), {
      target: { value: 'GoogleSearch' },
    })

    const confirmBtn = screen
      .getAllByRole('button', { name: /delete test runs/i })
      .filter((b) => b.getAttribute('aria-disabled') !== null)[0]
    fireEvent.click(confirmBtn)

    await waitFor(() => expect(mockReset).toHaveBeenCalled())
    expect(mockReset).toHaveBeenCalledWith('proj-uuid-1', {
      mode: 'runs',
      confirmation_name: 'GoogleSearch',
    })

    // After success the page shows the deleted counts.
    expect(await screen.findByText(/reset complete \(runs\)/i)).toBeInTheDocument()
    expect(screen.getByText(/test_runs/)).toBeInTheDocument()
  })

  describe('W32 (W23d F-7): the run-scoped MongoDB documents', () => {
    const MONGO_LINE = 'MongoDB run documents (raw results; summaries; analysis payloads; decision reports)'

    /** Open "Delete test runs", type the name, confirm; resolve with the card. */
    async function resetWith(documents: Record<string, number> | null | undefined) {
      mockReset.mockResolvedValue({ mode: 'runs', deleted: { test_runs: 5 }, documents })
      renderPage()
      fireEvent.click(screen.getByRole('button', { name: /delete test runs/i }))
      fireEvent.change(screen.getByLabelText(/type .* to confirm/i), { target: { value: 'GoogleSearch' } })
      fireEvent.click(
        screen.getAllByRole('button', { name: /delete test runs/i }).filter((b) => b.getAttribute('aria-disabled') !== null)[0],
      )
      const heading = await screen.findByRole('heading', { name: /reset complete \(runs\)/i })
      return heading.closest('section') as HTMLElement
    }

    it('the "will delete" list names the documents, verbatim', () => {
      renderPage()
      fireEvent.click(screen.getByRole('button', { name: /delete test runs/i }))
      const items = screen.getAllByRole('listitem').map((li) => li.textContent)
      expect(items).toContain(MONGO_LINE)
    })

    it('the result card lists each collection with documents deleted, a count of 1 in the singular, zeros skipped', async () => {
      const card = await resetWith({ raw_allure_json: 12, run_summaries: 1, pipeline_event_log: 0 })
      const lines = within(card).getAllByRole('listitem').map((li) => li.textContent)
      expect(lines).toEqual([
        'test_runs: 5 rows deleted',
        'raw_allure_json: 12 documents deleted',
        'run_summaries: 1 document deleted',
      ])
      expect(within(card).queryByText(/not measured/)).toBeNull()
    })

    it('documents null (not measured) reads "Stored run documents: not measured", never zeros', async () => {
      const card = await resetWith(null)
      expect(within(card).getByText('Stored run documents: not measured')).toBeInTheDocument()
      expect(within(card).queryByText(/documents? deleted/)).toBeNull()
    })

    it('documents {} (the project had no runs): no document line', async () => {
      const card = await resetWith({})
      expect(within(card).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['test_runs: 5 rows deleted'])
    })
  })

  // W29a UIX-01 (L2): the typed confirmation's Delete is the shared .btn-danger
  // (white on the 15 % failed tint was 1.26:1 on Lab), for both modes.
  it.each([/delete test runs/i, /wipe project data/i])(
    'the typed confirmation for %s ends in the shared destructive button',
    (name) => {
      renderPage()
      fireEvent.click(screen.getByRole('button', { name }))
      const confirmBtn = screen
        .getAllByRole('button')
        .filter((b) => b.getAttribute('aria-disabled') !== null)[0]
      expect(confirmBtn).toBeDefined()
      expect(confirmBtn.classList.contains('btn-danger')).toBe(true)
      expect(confirmBtn.className).not.toMatch(/text-white|status-failed|rounded\b|px-3/)
    },
  )

  // W29a UIX-10: the deleted counts use the fixed en-US number format, not the
  // browser's locale (a German browser's toLocaleString would print "12.345").
  it('prints a large deleted count with the en-US grouping, whatever the browser locale', async () => {
    const localeSpy = vi
      .spyOn(Number.prototype, 'toLocaleString')
      .mockImplementation(function (this: number) {
        return new Intl.NumberFormat('de-DE').format(this)
      })
    try {
      mockReset.mockResolvedValue({ mode: 'runs', deleted: { test_runs: 12345 } })
      renderPage()
      fireEvent.click(screen.getByRole('button', { name: /delete test runs/i }))
      fireEvent.change(screen.getByLabelText(/type .* to confirm/i), { target: { value: 'GoogleSearch' } })
      fireEvent.click(
        screen.getAllByRole('button', { name: /delete test runs/i }).filter((b) => b.getAttribute('aria-disabled') !== null)[0],
      )
      expect(await screen.findByText(/reset complete \(runs\)/i)).toBeInTheDocument()
      expect(screen.getByText(/12,345 row/)).toBeInTheDocument()
      expect(screen.queryByText(/12\.345/)).toBeNull()
    } finally {
      localeSpy.mockRestore()
    }
  })
})

describe('ProjectDataPage — the typed confirmation is in the page (W27b)', () => {
  beforeEach(() => {
    mockReset.mockReset()
    mockPermissions.isAdmin = true
    mockProjectStore.activeProject = { ...mockActiveProject }
    mockProjectStore.activeProjectId = 'proj-uuid-1'
  })

  it('opens inside the Danger zone right under the row whose button opened it, with its field focused (no dialog)', () => {
    renderPage()
    const trigger = screen.getByRole('button', { name: /delete test runs/i })
    const triggerRow = trigger.parentElement as HTMLElement
    fireEvent.click(trigger)
    const section = screen.getByRole('region', { name: 'Delete test runs' })
    expect(section.querySelector('h2')).toHaveAttribute('id', 'project-data-confirm-title')
    const holder = section.closest('[data-in-page-row]') as HTMLElement
    expect(triggerRow.nextElementSibling, 'right under its row').toBe(holder)
    expect(screen.getByRole('region', { name: 'Danger zone' }).contains(section)).toBe(true)
    expect(screen.getByLabelText(/type .* to confirm/i)).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.querySelector('[aria-modal]')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('region', { name: 'Delete test runs' })).toBeNull()
    expect(mockReset).not.toHaveBeenCalled()
  })

  it('one typed confirmation at a time: the other one replaces a clean form, and asks over a typed name', () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: /delete test runs/i }))
    fireEvent.click(screen.getByRole('button', { name: /wipe project data/i }))
    expect(screen.queryByRole('region', { name: 'Delete test runs' })).toBeNull()
    const full = screen.getByRole('region', { name: 'Reset project to fresh state' })

    fireEvent.change(within(full).getByLabelText(/type .* to confirm/i), { target: { value: 'Goo' } })
    fireEvent.click(screen.getAllByRole('button', { name: /delete test runs/i })[0])
    expect(within(full).getByText(/Discard your changes to/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Delete test runs' })).toBeNull()
    expect(mockReset).not.toHaveBeenCalled()
  })
})

describe('ProjectDataPage — the settings page template (UX redesign P5)', () => {
  beforeEach(() => {
    mockPermissions.isAdmin = true
    mockProjectStore.activeProject = { ...mockActiveProject }
    mockProjectStore.activeProjectId = 'proj-uuid-1'
  })

  it('has the compact header with the route help topic', () => {
    renderPage()
    expectTemplateHeader('Project data', '/settings/project-data')
  })

  it('uses the full content column: the max-w-3xl cap is gone (no fields, so one column)', () => {
    const { container } = renderPage()
    // PageHeader keeps its own title width; the page column is what must not be capped.
    expect(Array.from(container.querySelectorAll('.max-w-3xl')).filter((el) => !el.closest('[data-page-header]'))).toEqual([])
    expect(container.querySelector('[data-settings-form-grid]')).toBeNull()
    expect(screen.getByRole('button', { name: /delete test runs/i })).toBeInTheDocument()
  })
})

describe('ProjectDataPage — export and import (W24 ADM-05)', () => {
  beforeEach(() => {
    mockReset.mockReset()
    mockUseExports.mockClear().mockImplementation(() => emptyRead())
    mockUseImports.mockClear().mockImplementation(() => emptyRead())
    mockPermissions.isAdmin = true
    mockPermissions.canAccessManagement = true
    mockInProject.permissions = { project_id: 'proj-uuid-1', project_role: 'QA_LEAD' }
    mockInProject.error = undefined
    mockProjectStore.activeProject = { ...mockActiveProject }
    mockProjectStore.activeProjectId = 'proj-uuid-1'
  })

  const exportCard = () => document.querySelector('[data-project-export]')
  const importCard = () => document.querySelector('[data-project-import]')
  const dangerZone = () => screen.queryByRole('region', { name: 'Danger zone' })

  it('ADMIN: Export, then Import, then the Danger zone — the cards above it', () => {
    renderPage()
    const order = [exportCard(), importCard(), dangerZone()]
    expect(order.every(Boolean)).toBe(true)
    const [exp, imp, danger] = order as Element[]
    expect(exp.compareDocumentPosition(imp) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(imp.compareDocumentPosition(danger) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(danger.contains(exp) || danger.contains(imp)).toBe(false)
    // W30: the subtitle names run history (81 characters — 112 px slack at 1280 under DejaVu).
    expect(screen.getByText('Export settings, catalog and run history, import as a new project, or reset data.')).toBeInTheDocument()
    expect(mockUseExports).toHaveBeenCalledWith('proj-uuid-1')
    expect(mockUseImports).toHaveBeenCalledWith(true)
  })

  it('QA lead: the Export card only — no Import card, no Danger zone, no imports read', () => {
    mockPermissions.isAdmin = false
    renderPage()
    expect(exportCard()).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Export' })).toBeEnabled()
    expect(importCard()).toBeNull()
    expect(dangerZone()).toBeNull()
    expect(screen.queryByRole('button', { name: /delete test runs/i })).toBeNull()
    expect(mockUseExports).toHaveBeenCalledWith('proj-uuid-1')
    expect(mockUseImports.mock.calls.every(([enabled]) => enabled === false)).toBe(true)
  })

  it.each(['VIEWER', 'QA_ENGINEER', 'RELEASE_MANAGER', null])(
    'a QA lead who is %s in the project: a sentence instead of the card, and no exports read',
    (role) => {
      mockPermissions.isAdmin = false
      mockInProject.permissions = { project_id: 'proj-uuid-1', project_role: role }
      renderPage()
      expect(screen.getByText('Exporting this project needs the QA lead role in it.')).toBeInTheDocument()
      expect(exportCard()).toBeNull()
      expect(mockUseExports.mock.calls.every(([id]) => id === null)).toBe(true)
    },
  )

  it('waits for the role in the project, and leaves the answer to the server when it cannot be read', () => {
    mockPermissions.isAdmin = false
    mockInProject.permissions = undefined
    const { unmount } = renderPage()
    expect(exportCard()).toBeNull()
    expect(screen.queryByText(/needs the QA lead role in it/)).toBeNull()
    unmount()
    mockInProject.error = new Error('unavailable')
    renderPage()
    expect(exportCard()).not.toBeNull()
  })

  it('an administrator exports whatever their role in the project', () => {
    mockInProject.permissions = { project_id: 'proj-uuid-1', project_role: 'VIEWER' }
    renderPage()
    expect(exportCard()).not.toBeNull()
  })

  it('asks for the role in the project only for a QA lead with one project selected', () => {
    const asked = () => {
      mockUseMyPermissions.mockClear()
      renderPage().unmount()
      return mockUseMyPermissions.mock.calls.some(([, options]) => options?.enabled !== false)
    }
    expect(asked()).toBe(false) // an administrator
    mockPermissions.isAdmin = false
    expect(asked()).toBe(true)
    expect(mockUseMyPermissions).toHaveBeenCalledWith('proj-uuid-1', { enabled: true })
    mockProjectStore.activeProjectId = 'all'
    expect(asked()).toBe(false)
  })

  it('All-Projects mode: no export read and no Export card; an ADMIN still has Import', () => {
    mockProjectStore.activeProject = null
    mockProjectStore.activeProjectId = 'all'
    renderPage()
    expect(exportCard()).toBeNull()
    expect(importCard()).not.toBeNull()
    expect(mockUseExports.mock.calls.every(([id]) => id === null)).toBe(true)
  })

  it("each card shows its read's error", () => {
    mockUseExports.mockImplementation(() => failedRead())
    mockUseImports.mockImplementation(() => failedRead())
    renderPage()
    expect(screen.getByText("Could not load this project's exports.")).toBeInTheDocument()
    expect(screen.getByText('Could not load your imports.')).toBeInTheDocument()
  })
})
