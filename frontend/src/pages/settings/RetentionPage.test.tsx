/**
 * Hermetic tests for the Retention & Purge settings page (PMF US-11.4 UI).
 *
 * Covers the load-bearing contract behaviours:
 *   - Non-admin → EmptyState, no form, zero fetches (in-component ADMIN gate).
 *   - All-Projects mode → select-a-project empty state, zero fetches.
 *   - Contract defaults render with the "Defaults" source badge; a custom
 *     policy shows "Customized".
 *   - Inline bounds validation blocks Save (per-field bounds AND the
 *     audit ≥ runs cross-rule).
 *   - PUT payload shape: partial — only the changed fields are sent.
 *   - Preview renders cutoffs + candidate counts incl. per-Mongo-collection.
 *   - Purge modal: confirm disabled until the typed name matches, sends
 *     confirmation_name; "Purge now" is disabled while the policy is disabled.
 *   - Failed GET → error state, NO form/Save (never render defaults over a
 *     failed fetch).
 *   - last_purge summary renders (when / mode / counts), nested counts as text.
 *   - W03 AIH-06 AI-history caps: defaults 20/10 and the summary line, bounds
 *     1–100, only a changed cap is sent, an older server's missing caps are
 *     "not reported" and never sent; the preview's "AI history versions" row.
 *
 * The service layer and project store are mocked; the REAL SWR hook runs
 * under an isolated SWRConfig so seeding/revalidation behaviour is covered.
 */
import { createElement } from 'react'
import { act, render, screen, waitFor, fireEvent, within } from '@testing-library/react'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { SWRConfig } from 'swr'

import type { RetentionPolicy } from '@/types/retention'
import { helpTopicParam } from '@/components/help/helpTopics'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import { policyWithSources } from '@/test/retentionExportMocks'

// ── mocks ───────────────────────────────────────────────────────────────────

const mockGet = vi.fn()
const mockUpdate = vi.fn()
const mockPreview = vi.fn()
const mockPurge = vi.fn()

vi.mock('@/services/retentionService', () => ({
  retentionService: {
    get: (...a: unknown[]) => mockGet(...a),
    update: (...a: unknown[]) => mockUpdate(...a),
    preview: (...a: unknown[]) => mockPreview(...a),
    purge: (...a: unknown[]) => mockPurge(...a),
  },
}))

// The storage panel and the activation nudge read their own endpoints (each has
// its own tests); answered here so no request leaves the test (src/test/networkGuard.ts).
vi.mock('@/hooks/useStorage', () => ({
  useProjectStorage: () => ({ data: undefined, error: undefined, isLoading: false, mutate: vi.fn() }),
  useDeletedProjectStorage: () => ({ data: undefined, mutate: vi.fn() }),
}))
// W22a: the Holds card's one read (its own tests are HoldsCard.test.tsx). The
// calls are recorded so the refusal / All-Projects pages can be shown to ask
// nothing (the hook's key stays null: the card is not mounted there).
const holdsHookCalls: Array<[string | null, string | undefined]> = []
vi.mock('@/hooks/useRetentionHolds', () => ({
  useRetentionHolds: (projectId: string | null, state?: string) => {
    holdsHookCalls.push([projectId, state])
    return {
      holds: [],
      total: 0,
      counts: { live: 0, expired: 0, released: 0 },
      isLoading: false,
      error: undefined,
      mutate: vi.fn(),
    }
  },
  refreshRetentionHolds: vi.fn(),
}))
// W22b (deliberate): the Deletion jobs card's one read (its own tests are
// DeletionJobsCard.test.tsx). Recorded so the refusal / All-Projects pages can
// be shown to ask nothing. The collapsed Instance defaults card issues no
// request, so its hook is NOT mocked (the network guard would catch one).
const jobsHookCalls: Array<string | null> = []
vi.mock('@/hooks/useDeletionJobs', () => ({
  useDeletionJobs: (projectId: string | null) => {
    jobsHookCalls.push(projectId)
    return { data: { jobs: [], total: 0 }, error: undefined, isLoading: false, mutate: vi.fn() }
  },
}))
vi.mock('@/hooks/useUIDismissals', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/hooks/useUIDismissals')>(),
  useUIDismissals: () => ({ data: undefined, mutate: vi.fn() }),
}))

let mockIsAdmin = true
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: mockIsAdmin }),
}))

// Project store: mutable state so tests can flip into All-Projects mode.
// ALL_PROJECTS_ID is the REAL constant (importActual) so the page's sentinel
// comparison is tested against the production value, not an invented one.
const storeState: {
  activeProjectId: string | null
  activeProject: { id: string; name: string } | null
  // The All-Projects prompt now renders a project picker instead of telling
  // the reader to go and find the top bar, so it selects these two as well.
  // A mock that stops at the fields the page used to read makes the component
  // crash on `projects.map` — which is the mock being out of date, not the
  // component being unsafe.
  projects: { id: string; name: string }[]
  setActiveProject: (p: { id: string; name: string } | null) => void
} = {
  activeProjectId: 'proj-1',
  activeProject: { id: 'proj-1', name: 'Checkout' },
  projects: [{ id: 'proj-1', name: 'Checkout' }],
  setActiveProject: vi.fn(),
}
vi.mock('@/store/projectStore', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/store/projectStore')>()
  const useProjectStore = (sel: (s: typeof storeState) => unknown) => sel(storeState)
  return { useProjectStore, ALL_PROJECTS_ID: actual.ALL_PROJECTS_ID }
})

const mockToastSuccess = vi.fn()
vi.mock('react-hot-toast', () => ({
  default: { success: (...a: unknown[]) => mockToastSuccess(...a), error: vi.fn() },
}))

// Lightweight stand-ins for shared UI so the test stays hermetic.
// Forwards the template props the page must pass (UX redesign P5).
vi.mock('@/components/ui/PageHeader', () => ({
  default: ({ title, compact, helpTopic }: { title: string; compact?: boolean; helpTopic?: string }) =>
    createElement('h1', { 'data-compact': compact ? 'true' : 'false', 'data-help-topic': helpTopic }, title),
}))
vi.mock('@/components/ui/LoadingSpinner', () => ({ default: () => createElement('div', null, 'loading') }))
vi.mock('@/components/ui/EmptyState', () => ({
  default: ({ title }: { title: string }) => createElement('div', null, title),
}))
vi.mock('react-router-dom', () => ({
  Link: ({ children }: { children: React.ReactNode }) => createElement('a', null, children),
}))
// The activation nudge and the storage footprint have their own tests. Real
// here, they read the user's dismissals, the nudge's kill-switch flag and the
// project's storage over HTTP (a real request from a unit test).
vi.mock('@/components/retention/RetentionActivationNudge', () => ({ default: () => null }))
vi.mock('@/components/retention/StoragePanel', () => ({ default: () => null }))

/** Contract defaults for an unconfigured project. */
function basePolicy(overrides: Partial<RetentionPolicy> = {}): RetentionPolicy {
  return {
    enabled: false,
    raw_events_days: 90,
    runs_days: 365,
    artifacts_days: 180,
    audit_days: 2555,
    ai_versions_per_run: 20,
    ai_versions_per_test: 10,
    source: 'default',
    last_purge: null,
    ...overrides,
  }
}

/** A policy read from a server that predates the W03 AI-history caps. */
function olderServerPolicy(overrides: Partial<RetentionPolicy> = {}): RetentionPolicy {
  const { ai_versions_per_run: _run, ai_versions_per_test: _test, ...rest } = basePolicy(overrides)
  return rest
}

function dayInput(field: string): HTMLInputElement {
  const el = document.getElementById(`retention-${field}`)
  if (!(el instanceof HTMLInputElement)) throw new Error(`no input for ${field}`)
  return el
}

function saveButton(): HTMLButtonElement {
  return screen.getByText('Save policy').closest('button') as HTMLButtonElement
}

let RetentionPage: (typeof import('./RetentionPage'))['default']

beforeAll(async () => {
  // Import once outside individual tests' 5-second budgets. Router 7's larger
  // transform graph can otherwise consume that budget only in the full suite.
  const pageModule = await import('./RetentionPage')
  RetentionPage = pageModule.default
}, 30_000)

function renderPage() {
  return render(
    createElement(
      SWRConfig,
      {
        value: {
          provider: () => new Map(),
          dedupingInterval: 0,
          shouldRetryOnError: false,
          revalidateOnFocus: false,
        },
      },
      createElement(RetentionPage),
    ),
  )
}

describe('RetentionPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockIsAdmin = true
    storeState.activeProjectId = 'proj-1'
    storeState.activeProject = { id: 'proj-1', name: 'Checkout' }
    mockGet.mockResolvedValue(basePolicy())
    mockUpdate.mockResolvedValue(basePolicy({ source: 'custom' }))
    mockPreview.mockResolvedValue({
      cutoffs: {
        raw_events: '2026-05-04T00:00:00Z',
        runs: '2025-08-02T00:00:00Z',
        artifacts: '2026-02-03T00:00:00Z',
        audit: '2019-08-05T00:00:00Z',
      },
      candidates: {
        runs: 42,
        test_cases: 900,
        mongo_docs: { pipeline_events: 15, ingest_payloads: 7 },
        minio_objects: 12,
        event_archive_rows: 250,
        audit_rows: 3,
        compliance_packs_expired: 1,
      },
    })
    mockPurge.mockResolvedValue({ queued: true })
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows the admin-required empty state (no form, zero fetches) for non-admins', async () => {
    mockIsAdmin = false
    await renderPage()

    expect(await screen.findByText('Admin access required')).toBeTruthy()
    expect(mockGet).not.toHaveBeenCalled()
    expect(screen.queryByText('Save policy')).toBeNull()
    expect(screen.queryByText('Purge now')).toBeNull()
  })

  it('renders the select-a-project empty state in All-Projects mode without fetching', async () => {
    const { ALL_PROJECTS_ID } = await import('@/store/projectStore')
    // Guard against the mock drifting from the production sentinel.
    expect(ALL_PROJECTS_ID).toBe('all')
    storeState.activeProjectId = ALL_PROJECTS_ID
    storeState.activeProject = null
    await renderPage()

    expect(await screen.findByText('Select a project')).toBeTruthy()
    expect(mockGet).not.toHaveBeenCalled()
    expect(screen.queryByText('Save policy')).toBeNull()
  })

  it('renders the contract defaults with the "Defaults" source badge', async () => {
    await renderPage()

    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    expect(screen.getByText('Defaults')).toBeTruthy()
    expect(screen.queryByText('Customized')).toBeNull()
    expect(dayInput('raw_events_days').value).toBe('90')
    expect(dayInput('runs_days').value).toBe('365')
    expect(dayInput('artifacts_days').value).toBe('180')
    expect(dayInput('audit_days').value).toBe('2555')
  })

  it('W40 F-1: each card title is the panel title role (14 px sentence case), never the 13 px uppercase look', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    for (const name of ['Retention policy', 'Purge preview', 'Danger zone']) {
      const heading = screen.getByRole('heading', { level: 2, name })
      for (const cls of PANEL_TITLE_CLASS.split(' ')) expect(heading.classList).toContain(cls)
      expect(heading.className).not.toMatch(/uppercase|tracking-/)
    }
    // The Danger zone keeps its status colour: the h2 inherits its header's (the icon reads it too).
    const danger = screen.getByRole('heading', { level: 2, name: 'Danger zone' })
    expect(danger.classList).toContain('!text-inherit')
    expect(danger.parentElement?.className).toContain('text-[var(--status-failed-ink)]')
  })

  it('W32 (F-W25d-4, D-5): the Raw events and Audit trail help say what each clock deletes — no provenance rows, no pipeline event log on the raw clock', async () => {
    const view = renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    const text = view.container.textContent ?? ''
    expect(text).not.toMatch(/provenance/i)
    expect(text).not.toContain('Mongo pipeline event logs')
    expect(
      screen.getByText('Raw ingestion payloads and live-stream event documents in MongoDB, and event_archive rows. Cheapest class to keep short.'),
    ).toBeTruthy()
    expect(
      screen.getByText('Audit and activity logs, decision reports, deletion jobs and the pipeline event log. At least 365 days, and never shorter than Runs & analysis.'),
    ).toBeTruthy()
  })

  it('shows the "Customized" badge when the policy source is custom', async () => {
    mockGet.mockResolvedValue(basePolicy({ source: 'custom', runs_days: 400 }))
    await renderPage()

    await waitFor(() => expect(screen.getByText('Customized')).toBeTruthy())
    expect(dayInput('runs_days').value).toBe('400')
  })

  it('blocks Save on out-of-bounds values with an inline error', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    // raw_events lower bound is 7.
    fireEvent.change(dayInput('raw_events_days'), { target: { value: '5' } })
    expect(screen.getByText('Raw events must be between 7 and 3650 days')).toBeTruthy()
    expect(saveButton().disabled).toBe(true)

    fireEvent.click(saveButton())
    expect(mockUpdate).not.toHaveBeenCalled()

    // Back in bounds → error clears, Save re-enables (the field changed).
    fireEvent.change(dayInput('raw_events_days'), { target: { value: '30' } })
    expect(screen.queryByText('Raw events must be between 7 and 3650 days')).toBeNull()
    expect(saveButton().disabled).toBe(false)
  })

  it('blocks Save when audit_days < runs_days (cross-rule)', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    // Both within their own bounds, but audit (370) < runs (400).
    fireEvent.change(dayInput('runs_days'), { target: { value: '400' } })
    fireEvent.change(dayInput('audit_days'), { target: { value: '370' } })

    expect(
      screen.getByText('Audit trail must be kept at least as long as Runs & analysis'),
    ).toBeTruthy()
    expect(saveButton().disabled).toBe(true)
    fireEvent.click(saveButton())
    expect(mockUpdate).not.toHaveBeenCalled()
  })

  it('PUTs only the changed fields', async () => {
    mockUpdate.mockResolvedValue(
      basePolicy({ enabled: true, runs_days: 400, source: 'custom' }),
    )
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.change(dayInput('runs_days'), { target: { value: '400' } })

    await act(async () => {
      fireEvent.click(saveButton())
    })

    expect(mockUpdate).toHaveBeenCalledTimes(1)
    const [projectId, payload] = mockUpdate.mock.calls[0]
    expect(projectId).toBe('proj-1')
    expect(payload).toEqual({ enabled: true, runs_days: 400 })

    // The saved response re-seeds the form and badge.
    await waitFor(() => expect(screen.getByText('Customized')).toBeTruthy())
    expect(mockToastSuccess).toHaveBeenCalledWith('Retention policy saved')
  })

  it('disables Save when nothing changed', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    expect(saveButton().disabled).toBe(true)
    expect(saveButton().title).toBe('No changes to save')
  })

  it('renders preview cutoffs and candidate counts incl. per-Mongo-collection docs', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())

    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })

    expect(mockPreview).toHaveBeenCalledWith('proj-1')
    await waitFor(() => expect(screen.getByText('Test runs')).toBeTruthy())
    expect(screen.getByText('42')).toBeTruthy()
    expect(screen.getByText('900')).toBeTruthy()
    expect(screen.getByText('Expired compliance packs')).toBeTruthy()
    // Per-collection Mongo doc counts.
    expect(screen.getByText('pipeline_events')).toBeTruthy()
    expect(screen.getByText('15')).toBeTruthy()
    expect(screen.getByText('ingest_payloads')).toBeTruthy()
    expect(screen.getByText('7')).toBeTruthy()
    // Honest note: counts are point-in-time.
    expect(screen.getByText(/numbers may differ slightly/)).toBeTruthy()
  })

  it('W25d HYG-02: no "Provenance rows" row; an older server that still sends the key gets nothing extra', async () => {
    const CURRENT = {
      cutoffs: { raw_events: '2026-05-04T00:00:00Z', runs: '2025-08-02T00:00:00Z', artifacts: '2026-02-03T00:00:00Z', audit: '2019-08-05T00:00:00Z' },
      candidates: {
        runs: 42, test_cases: 900, mongo_docs: { raw_allure_json: 15 }, minio_objects: 12, event_archive_rows: 250,
        audit_rows: 3, compliance_packs_expired: 1, evidence_artifact_rows: 2, memory_entries_expired: 4,
        analysis_cache_entries: 0, search_index_documents: 0, ai_history_versions: 0, search_usage_rows: 0,
        shadow_pairs_unlabelled: 0, export_archives_expired: 0,
      },
      unmeasured: [],
    }
    const previewRows = async () => {
      const view = renderPage()
      await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
      await act(async () => {
        fireEvent.click(screen.getByText('Preview purge'))
      })
      await waitFor(() => expect(screen.getByText('Test runs')).toBeTruthy())
      const rows = Array.from(view.container.querySelectorAll('tbody tr')).map((tr) => tr.textContent)
      view.unmount()
      return rows
    }
    mockPreview.mockResolvedValue(CURRENT)
    const current = await previewRows()
    expect(current.some((row) => /provenance/i.test(row ?? ''))).toBe(false)
    expect(current).toContain('Audit rows3')
    expect(current[current.indexOf('Audit rows3') + 1]).toBe('Expired compliance packs1')
    expect(current).toContain('Mongo docs — raw_allure_json15')
    expect(current.join(' | ')).not.toMatch(/not measured/)

    // A pre-W25d server: the same answer plus `provenance_rows` — no row for it, nothing else moves.
    mockPreview.mockResolvedValue({ ...CURRENT, candidates: { ...CURRENT.candidates, provenance_rows: 5 } })
    const older = await previewRows()
    expect(older).toEqual(current)
    expect(screen.queryByText('Provenance rows')).toBeNull()
  })

  it('renders "not measured" for a store the purge could not reach', async () => {
    // RET-D15. `analysis_cache_entries` and `search_index_documents` come from
    // stores that can be down independently of Postgres, and both used to
    // report 0 on an outage — indistinguishable from "nothing to delete" on
    // the screen an ADMIN authorises an irreversible cross-store purge from.
    mockPreview.mockResolvedValue({
      cutoffs: {
        raw_events: '2026-05-04T00:00:00Z',
        runs: '2025-08-02T00:00:00Z',
        artifacts: '2026-02-03T00:00:00Z',
        audit: '2019-08-05T00:00:00Z',
      },
      candidates: {
        runs: 42,
        test_cases: 900,
        mongo_docs: {},
        minio_objects: 12,
        event_archive_rows: 250,
        audit_rows: 3,
        compliance_packs_expired: 1,
        evidence_artifact_rows: 2,
        memory_entries_expired: 4,
        analysis_cache_entries: null,
        search_index_documents: null,
        ai_history_versions: 3,
        search_usage_rows: 0,
        shadow_pairs_unlabelled: 0,
        // W22b (deliberate): a current server counts the retained deletion archives too.
        export_archives_expired: 0,
      },
      unmeasured: ['analysis_cache_entries', 'search_index_documents'],
    })
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })

    await waitFor(() => expect(screen.getByText('Analysis-cache entries')).toBeTruthy())
    expect(screen.getAllByText('not measured').length).toBe(2)
  })

  it('shows a real zero as 0, not as "not measured"', async () => {
    // The other half of the rule. If an outage and an empty store both
    // rendered "not measured" the distinction would be lost again, just in the
    // opposite direction.
    mockPreview.mockResolvedValue({
      cutoffs: {
        raw_events: '2026-05-04T00:00:00Z',
        runs: '2025-08-02T00:00:00Z',
        artifacts: '2026-02-03T00:00:00Z',
        audit: '2019-08-05T00:00:00Z',
      },
      candidates: {
        runs: 42,
        test_cases: 900,
        mongo_docs: {},
        minio_objects: 12,
        event_archive_rows: 250,
        audit_rows: 3,
        compliance_packs_expired: 1,
        evidence_artifact_rows: 2,
        memory_entries_expired: 4,
        analysis_cache_entries: 0,
        search_index_documents: 0,
        ai_history_versions: 0,
        search_usage_rows: 0,
        shadow_pairs_unlabelled: 0,
        // W22b (deliberate): a current server counts the retained deletion archives too.
        export_archives_expired: 0,
      },
      unmeasured: [],
    })
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })

    await waitFor(() => expect(screen.getByText('Analysis-cache entries')).toBeTruthy())
    expect(screen.queryByText('not measured')).toBeNull()
  })

  it('surfaces a preview failure as an inline error', async () => {
    mockPreview.mockRejectedValue(new Error('boom'))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())

    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })

    await waitFor(() => expect(screen.getByText(/boom/)).toBeTruthy())
    expect(screen.queryByText('Test runs')).toBeNull()
  })

  it('disables "Purge now" (with an explanatory title) while the policy is disabled', async () => {
    mockGet.mockResolvedValue(basePolicy({ enabled: false }))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Purge now')).toBeTruthy())

    const purgeButton = screen.getByText('Purge now').closest('button') as HTMLButtonElement
    expect(purgeButton.disabled).toBe(true)
    expect(purgeButton.title).toBe(
      'Enable and save the retention policy first — purging is blocked while the policy is disabled',
    )
    fireEvent.click(purgeButton)
    expect(screen.queryByText('Purge old data now')).toBeNull()
  })

  it('purge modal: confirm disabled until the typed name matches, sends confirmation_name', async () => {
    mockGet.mockResolvedValue(basePolicy({ enabled: true }))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Purge now')).toBeTruthy())

    fireEvent.click(screen.getByText('Purge now'))
    expect(screen.getByText('Purge old data now')).toBeTruthy()

    const confirm = screen.getByText('Queue purge').closest('button') as HTMLButtonElement
    expect(confirm.disabled).toBe(true)

    // Wrong name keeps it disabled.
    const input = screen.getByPlaceholderText('Checkout')
    fireEvent.change(input, { target: { value: 'checkout' } })
    expect(confirm.disabled).toBe(true)
    fireEvent.click(confirm)
    expect(mockPurge).not.toHaveBeenCalled()

    // Exact match enables it; the typed name is sent as confirmation_name.
    fireEvent.change(input, { target: { value: 'Checkout' } })
    expect(confirm.disabled).toBe(false)
    await act(async () => {
      fireEvent.click(confirm)
    })

    expect(mockPurge).toHaveBeenCalledWith('proj-1', 'Checkout')
    expect(mockToastSuccess).toHaveBeenCalledWith(
      'Purge queued — check back for the audit record',
    )
    // Modal closed after the 202.
    expect(screen.queryByText('Purge old data now')).toBeNull()
  })

  // W29a UIX-01 (L2): the destructive button is the shared .btn-danger (solid
  // red + white on the light themes; white on the 15 % tint was 1.26:1 on Lab).
  it('purge: "Queue purge" is the shared destructive button, with no hand-written colours', async () => {
    mockGet.mockResolvedValue(basePolicy({ enabled: true }))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Purge now')).toBeTruthy())
    fireEvent.click(screen.getByText('Purge now'))

    const confirm = screen.getByText('Queue purge').closest('button') as HTMLButtonElement
    expect(confirm.classList.contains('btn-danger')).toBe(true)
    expect(confirm.className).not.toMatch(/text-white|status-failed|rounded\b|px-3/)
  })

  it('renders an error state without the form when the GET fails', async () => {
    mockGet.mockRejectedValue(new Error('network down'))
    await renderPage()

    await waitFor(() =>
      expect(screen.getByText(/Could not load the retention policy/)).toBeTruthy(),
    )
    // The form is withheld: a Save from a defaults-seeded form would wipe a
    // working policy with defaults.
    expect(screen.queryByText('Save policy')).toBeNull()
    expect(screen.queryByText('Purge now')).toBeNull()
    expect(screen.getByText('Retry')).toBeTruthy()

    // Retry refetches; a successful response swaps in the real form.
    mockGet.mockResolvedValue(basePolicy({ source: 'custom' }))
    await act(async () => {
      fireEvent.click(screen.getByText('Retry'))
    })
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    expect(screen.getByText('Customized')).toBeTruthy()
  })

  // ── The settings page template (UX redesign P5) ─────────────────────────
  function expectCompactHeader() {
    const heading = screen.getByRole('heading', { level: 1, name: 'Retention & purge' })
    expect(heading).toHaveAttribute('data-compact', 'true')
    expect(heading).toHaveAttribute('data-help-topic', helpTopicParam('/settings/retention'))
  }

  it('uses the compact header with the route help topic on the policy page', async () => {
    const { container } = await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    expectCompactHeader()
    // The full content column: the max-w-3xl cap is gone, and the policy form
    // keeps its two-column field grid.
    expect(container.querySelector('.max-w-3xl')).toBeNull()
    expect(dayInput('raw_events_days').closest('.grid')).toHaveClass('sm:grid-cols-2')
  })

  it('uses the same header in All-Projects mode and in the load-error state', async () => {
    const { ALL_PROJECTS_ID } = await import('@/store/projectStore')
    storeState.activeProjectId = ALL_PROJECTS_ID
    storeState.activeProject = null
    const first = await renderPage()
    await screen.findByText('Select a project')
    expectCompactHeader()
    first.unmount()

    storeState.activeProjectId = 'proj-1'
    storeState.activeProject = { id: 'proj-1', name: 'Checkout' }
    mockGet.mockRejectedValue(new Error('network down'))
    await renderPage()
    await waitFor(() => expect(screen.getByText(/Could not load the retention policy/)).toBeTruthy())
    expectCompactHeader()
  })

  it('renders the last_purge summary (when, mode, counts)', async () => {
    mockGet.mockResolvedValue(
      basePolicy({
        enabled: true,
        last_purge: {
          at: '2026-07-30T02:00:00Z',
          mode: 'scheduled',
          counts: { test_runs: 12, minio_objects: 4 },
        },
      }),
    )
    await renderPage()

    await waitFor(() => expect(screen.getByText(/Last purge:/)).toBeTruthy())
    expect(screen.getByText('(scheduled)')).toBeTruthy()
    expect(screen.getByText('test_runs')).toBeTruthy()
    expect(screen.getByText('minio_objects')).toBeTruthy()
  })

  it('renders the purge counts the server nests by store as text, never "[object Object]"', async () => {
    mockGet.mockResolvedValue(
      basePolicy({
        enabled: true,
        last_purge: {
          at: '2026-07-30T02:00:00Z',
          mode: 'execute',
          counts: {
            postgres: { runs: 3, test_case_audit_rows: 1200 },
            ai_history: { analysis_versions_cascaded: 40, analysis_versions_over_cap: 2, run_versions_over_cap: 1 },
            analysis_cache: { redis: null, semantic: 4 },
            minio: {},
          },
        },
      }),
    )
    const { container } = await renderPage()
    await waitFor(() => expect(screen.getByText(/Last purge:/)).toBeTruthy())
    expect(container.textContent).not.toContain('[object Object]')
    const items = Array.from(container.querySelectorAll('li')).map((li) => li.textContent)
    expect(items).toContain('postgres: runs: 3, test_case_audit_rows: 1,200')
    expect(items).toContain('ai_history: analysis_versions_cascaded: 40, analysis_versions_over_cap: 2, run_versions_over_cap: 1')
    expect(items).toContain('analysis_cache: redis: not measured, semantic: 4')
    expect(items).toContain('minio: none')
  })

  // ── W03 AIH-06: the AI-history caps ─────────────────────────────────────
  it('shows the AI-history caps (defaults 20 / 10) and says what they keep', async () => {
    const { container } = await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    expect(container.querySelector('[data-retention-ai-summary]')?.textContent).toBe(
      'Analysis history: keep 20 versions per run, 10 per test.',
    )
    expect(dayInput('ai_versions_per_run').value).toBe('20')
    expect(dayInput('ai_versions_per_test').value).toBe('10')
    expect(dayInput('ai_versions_per_run').min).toBe('1')
    expect(dayInput('ai_versions_per_run').max).toBe('100')
    expect(screen.getByText('Analysis versions kept per run (per kind)')).toBeTruthy()
    expect(screen.getByText('Analysis versions kept per test result')).toBeTruthy()
    expect(
      screen.getByText(
        'Oldest are pruned first; version 1 and any version cited by a published decision report are never pruned.',
      ),
    ).toBeTruthy()
    // The caps never depend on scheduled purging being on.
    expect(screen.getByText(/even while scheduled purging is off/)).toBeTruthy()
  })

  it('bounds each cap to 1–100 whole versions and blocks Save outside them', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    for (const bad of ['0', '101', '2.5']) {
      fireEvent.change(dayInput('ai_versions_per_run'), { target: { value: bad } })
      expect(
        screen.getByText(
          bad === '2.5'
            ? 'Analysis versions kept per run (per kind) must be a whole number of versions'
            : 'Analysis versions kept per run (per kind) must be between 1 and 100 versions',
        ),
      ).toBeTruthy()
      expect(saveButton().disabled).toBe(true)
    }
    fireEvent.click(saveButton())
    expect(mockUpdate).not.toHaveBeenCalled()

    fireEvent.change(dayInput('ai_versions_per_run'), { target: { value: '1' } })
    fireEvent.change(dayInput('ai_versions_per_test'), { target: { value: '100' } })
    expect(screen.queryByText(/must be between 1 and 100 versions/)).toBeNull()
    expect(saveButton().disabled).toBe(false)
  })

  it('PUTs only the cap that changed', async () => {
    mockUpdate.mockResolvedValue(basePolicy({ ai_versions_per_run: 3, source: 'custom' }))
    const { container } = await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    fireEvent.change(dayInput('ai_versions_per_run'), { target: { value: '3' } })
    await act(async () => {
      fireEvent.click(saveButton())
    })

    expect(mockUpdate).toHaveBeenCalledTimes(1)
    expect(mockUpdate.mock.calls[0][1]).toEqual({ ai_versions_per_run: 3 })
    // The summary reads the SAVED policy.
    await waitFor(() =>
      expect(container.querySelector('[data-retention-ai-summary]')?.textContent).toBe(
        'Analysis history: keep 3 versions per run, 10 per test.',
      ),
    )
  })

  it('an older server without caps: "not reported", the inputs disabled, the caps never sent', async () => {
    mockGet.mockResolvedValue(olderServerPolicy())
    mockUpdate.mockResolvedValue(olderServerPolicy({ runs_days: 400, source: 'custom' }))
    const { container } = await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())

    expect(container.querySelector('[data-retention-ai-summary]')?.textContent).toBe(
      'Analysis history caps: not reported by this server.',
    )
    expect(dayInput('ai_versions_per_run').disabled).toBe(true)
    expect(dayInput('ai_versions_per_run').value).toBe('')
    expect(dayInput('ai_versions_per_test').disabled).toBe(true)
    // Nothing reported is nothing changed: no spurious Save.
    expect(saveButton().disabled).toBe(true)

    fireEvent.change(dayInput('runs_days'), { target: { value: '400' } })
    await act(async () => {
      fireEvent.click(saveButton())
    })
    expect(mockUpdate.mock.calls[0][1]).toEqual({ runs_days: 400 })
  })

  it('the preview lists the AI history versions, and "not measured" from an older server', async () => {
    const PREVIEW = {
      cutoffs: {
        raw_events: '2026-05-04T00:00:00Z',
        runs: '2025-08-02T00:00:00Z',
        artifacts: '2026-02-03T00:00:00Z',
        audit: '2019-08-05T00:00:00Z',
      },
      candidates: {
        runs: 1, test_cases: 2, mongo_docs: {}, minio_objects: 3, event_archive_rows: 4, audit_rows: 5,
        compliance_packs_expired: 7, evidence_artifact_rows: 8, memory_entries_expired: 9,
        analysis_cache_entries: 10, search_index_documents: 11, ai_history_versions: 12,
      },
      unmeasured: [],
    }
    mockPreview.mockResolvedValue(PREVIEW)
    const first = await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    await waitFor(() => expect(screen.getByText('Analysis history versions')).toBeTruthy())
    const row = screen.getByText('Analysis history versions').closest('tr') as HTMLElement
    expect(row.textContent).toBe('Analysis history versions12')
    first.unmount()

    const { ai_history_versions: _dropped, ...older } = PREVIEW.candidates
    mockPreview.mockResolvedValue({ ...PREVIEW, candidates: older })
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    await waitFor(() => expect(screen.getByText('Analysis history versions')).toBeTruthy())
    expect((screen.getByText('Analysis history versions').closest('tr') as HTMLElement).textContent).toBe(
      'Analysis history versionsnot measured',
    )
  })

  it('W12 SRCH-05: the preview lists the search usage rows, and "not measured" from an older server', async () => {
    const PREVIEW = {
      cutoffs: {
        raw_events: '2026-05-04T00:00:00Z',
        runs: '2025-08-02T00:00:00Z',
        artifacts: '2026-02-03T00:00:00Z',
        audit: '2019-08-05T00:00:00Z',
      },
      candidates: {
        runs: 1, test_cases: 2, mongo_docs: {}, minio_objects: 3, event_archive_rows: 4, audit_rows: 5,
        compliance_packs_expired: 7, evidence_artifact_rows: 8, memory_entries_expired: 9,
        analysis_cache_entries: 10, search_index_documents: 11, ai_history_versions: 12, search_usage_rows: 1234,
        shadow_pairs_unlabelled: 56,
        // W22b (deliberate): a current server counts the retained deletion archives too.
        export_archives_expired: 0,
      },
      unmeasured: [],
    }
    const label = 'Search usage rows (kept 30 days)'
    mockPreview.mockResolvedValue(PREVIEW)
    const first = await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    await waitFor(() => expect(screen.getByText(label)).toBeTruthy())
    const rows = Array.from(first.container.querySelectorAll('tbody tr')).map(tr => tr.textContent)
    expect(rows.indexOf(`${label}1,234`)).toBe(rows.indexOf('Analysis history versions12') + 1)
    expect(screen.queryByText('not measured')).toBeNull()
    first.unmount()

    const { search_usage_rows: _dropped, ...older } = PREVIEW.candidates
    mockPreview.mockResolvedValue({ ...PREVIEW, candidates: older })
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    await waitFor(() => expect(screen.getByText(label)).toBeTruthy())
    expect((screen.getByText(label).closest('tr') as HTMLElement).textContent).toBe(`${label}not measured`)
  })

  it('W16 AGT-13: the preview lists the unlabelled shadow pairs last, and "not measured" from an older server', async () => {
    const PREVIEW = {
      cutoffs: {
        raw_events: '2026-05-04T00:00:00Z',
        runs: '2025-08-02T00:00:00Z',
        artifacts: '2026-02-03T00:00:00Z',
        audit: '2019-08-05T00:00:00Z',
      },
      candidates: {
        runs: 1, test_cases: 2, mongo_docs: {}, minio_objects: 3, event_archive_rows: 4, audit_rows: 5,
        compliance_packs_expired: 7, evidence_artifact_rows: 8, memory_entries_expired: 9,
        analysis_cache_entries: 10, search_index_documents: 11, ai_history_versions: 12, search_usage_rows: 13,
        shadow_pairs_unlabelled: 2048,
      },
      unmeasured: [],
    }
    const label = 'Unlabelled shadow pairs (kept 30 days)'
    mockPreview.mockResolvedValue(PREVIEW)
    const first = await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    await waitFor(() => expect(screen.getByText(label)).toBeTruthy())
    const rows = Array.from(first.container.querySelectorAll('tbody tr')).map(tr => tr.textContent)
    expect(rows.indexOf(`${label}2,048`)).toBe(rows.indexOf('Search usage rows (kept 30 days)13') + 1)
    first.unmount()

    const { shadow_pairs_unlabelled: _dropped, ...older } = PREVIEW.candidates
    mockPreview.mockResolvedValue({ ...PREVIEW, candidates: older })
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    await waitFor(() => expect(screen.getByText(label)).toBeTruthy())
    expect((screen.getByText(label).closest('tr') as HTMLElement).textContent).toBe(`${label}not measured`)
  })

  /**
   * W27b PAN-06 (R1): the typed confirmation opens in the page, inside the
   * Danger zone right under the Manual purge row and above the last-purge
   * summary — never a modal. It keeps its typed field; Escape closes it (focus
   * back on Purge now) except while the purge is being queued.
   */
  it('purge: the typed form opens inside the Danger zone, under Manual purge, above the last purge', async () => {
    mockGet.mockResolvedValue(
      basePolicy({ enabled: true, last_purge: { at: '2026-07-30T02:00:00Z', mode: 'scheduled', counts: {} } }),
    )
    await renderPage()
    await waitFor(() => expect(screen.getByText('Purge now')).toBeTruthy())
    const trigger = screen.getByText('Purge now').closest('button') as HTMLButtonElement
    trigger.focus()
    fireEvent.click(trigger)

    const form = screen.getByRole('region', { name: 'Purge old data now' })
    const zone = document.querySelector('section[aria-labelledby="retention-danger-heading"]') as HTMLElement
    expect(zone.contains(form)).toBe(true)
    expect(trigger.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(form.compareDocumentPosition(screen.getByText(/Last purge:/)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(document.querySelector('[aria-modal]')).toBeNull()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(document.activeElement).toBe(screen.getByPlaceholderText('Checkout'))

    fireEvent.keyDown(screen.getByPlaceholderText('Checkout'), { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'Purge old data now' })).toBeNull()
    expect(document.activeElement).toBe(trigger)
    expect(mockPurge).not.toHaveBeenCalled()
  })

  it('purge: while the purge is being queued, Escape is swallowed and the X is disabled', async () => {
    let answer: () => void = () => undefined
    mockPurge.mockReturnValue(new Promise<void>((resolve) => { answer = () => resolve() }))
    mockGet.mockResolvedValue(basePolicy({ enabled: true }))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Purge now')).toBeTruthy())
    fireEvent.click(screen.getByText('Purge now'))
    const form = screen.getByRole('region', { name: 'Purge old data now' })
    fireEvent.change(screen.getByPlaceholderText('Checkout'), { target: { value: 'Checkout' } })
    fireEvent.click(screen.getByText('Queue purge').closest('button') as HTMLButtonElement)
    await waitFor(() => expect(mockPurge).toHaveBeenCalledTimes(1))

    fireEvent.keyDown(form, { key: 'Escape' })
    expect(screen.getByRole('region', { name: 'Purge old data now' })).toBe(form)
    expect(within(form).getByRole('button', { name: 'Close' })).toBeDisabled()

    await act(async () => { answer() })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Purge old data now' })).toBeNull())
    expect(mockPurge).toHaveBeenCalledTimes(1)
    expect(mockPurge).toHaveBeenCalledWith('proj-1', 'Checkout')
    expect(mockToastSuccess).toHaveBeenCalledWith('Purge queued — check back for the audit record')
  })
})

// ── W22a: the keep-last floor, the Holds card, the preview's kept lines ──────

describe('RetentionPage — W22a holds and the keep-last floor', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    holdsHookCalls.length = 0
    mockIsAdmin = true
    storeState.activeProjectId = 'proj-1'
    storeState.activeProject = { id: 'proj-1', name: 'Checkout' }
    mockGet.mockResolvedValue(basePolicy({ keep_last_runs: 10 }))
    mockUpdate.mockResolvedValue(basePolicy({ keep_last_runs: 25, source: 'custom' }))
  })

  it('a QA lead (non-admin) gets the refusal page and the Holds card asks nothing', async () => {
    mockIsAdmin = false
    await renderPage()
    expect(await screen.findByText('Admin access required')).toBeTruthy()
    expect(holdsHookCalls).toEqual([])
    expect(document.querySelector('[data-retention-holds-card]')).toBeNull()
  })

  it('All-Projects mode mounts no Holds card', async () => {
    storeState.activeProjectId = 'all'
    storeState.activeProject = null
    await renderPage()
    expect(await screen.findByText('Select a project')).toBeTruthy()
    expect(holdsHookCalls).toEqual([])
  })

  it('mounts the Holds card between the policy form and the preview, for the project', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    const card = document.querySelector('[data-retention-holds-card]') as HTMLElement
    expect(card).toBeTruthy()
    expect(holdsHookCalls[0]).toEqual(['proj-1', 'live'])
    const policyForm = screen.getByText('Save policy').closest('section') as HTMLElement
    const previewSection = screen.getByText('Purge preview').closest('section') as HTMLElement
    expect(policyForm.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(card.compareDocumentPosition(previewSection) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(card).getByText('No live holds.')).toBeTruthy()
  })

  it('shows the floor field with the saved value, between the day windows and the AI caps', async () => {
    mockGet.mockResolvedValue(basePolicy({ keep_last_runs: 25 }))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    expect(dayInput('keep_last_runs').value).toBe('25')
    const floor = document.querySelector('[data-retention-floor]') as HTMLElement
    const caps = document.querySelector('[data-retention-ai-caps]') as HTMLElement
    expect(dayInput('audit_days').compareDocumentPosition(floor) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(floor.compareDocumentPosition(caps) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(floor).getByText(/0 keeps only those/)).toBeTruthy()
  })

  it('an older server without keep_last_runs shows the default 10 and never sends it unchanged', async () => {
    mockGet.mockResolvedValue(basePolicy())
    mockUpdate.mockResolvedValue(basePolicy({ runs_days: 400, source: 'custom' }))
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    expect(dayInput('keep_last_runs').value).toBe('10')
    fireEvent.change(dayInput('runs_days'), { target: { value: '400' } })
    await act(async () => {
      fireEvent.click(saveButton())
    })
    expect(mockUpdate.mock.calls[0][1]).toEqual({ runs_days: 400 })
  })

  it('PUTs keep_last_runs only when it changed', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    expect(saveButton().disabled).toBe(true)

    fireEvent.change(dayInput('keep_last_runs'), { target: { value: '25' } })
    await act(async () => {
      fireEvent.click(saveButton())
    })
    expect(mockUpdate).toHaveBeenCalledTimes(1)
    expect(mockUpdate.mock.calls[0]).toEqual(['proj-1', { keep_last_runs: 25 }])
    await waitFor(() => expect(dayInput('keep_last_runs').value).toBe('25'))
  })

  it('accepts 0 and refuses 1001 / a fraction with the bounds sentence', async () => {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
    fireEvent.change(dayInput('keep_last_runs'), { target: { value: '1001' } })
    expect(screen.getByText('Keep the last 0 to 1000 runs (a whole number).')).toBeTruthy()
    expect(saveButton().disabled).toBe(true)
    fireEvent.change(dayInput('keep_last_runs'), { target: { value: '2.5' } })
    expect(saveButton().disabled).toBe(true)
    fireEvent.change(dayInput('keep_last_runs'), { target: { value: '0' } })
    expect(screen.queryByText('Keep the last 0 to 1000 runs (a whole number).')).toBeNull()
    expect(saveButton().disabled).toBe(false)
  })

  it("the preview lists what holds and the floor keep, and the reference warnings", async () => {
    mockPreview.mockResolvedValue({
      cutoffs: { raw_events: '2026-05-04T00:00:00Z', runs: '2025-08-02T00:00:00Z', artifacts: '2026-02-03T00:00:00Z', audit: '2019-08-05T00:00:00Z' },
      candidates: { runs: 4, test_cases: 9, mongo_docs: {}, minio_objects: 0, event_archive_rows: 0, audit_rows: 0, compliance_packs_expired: 0 },
      holds: {
        project_held: false, runs_kept: 5, packs_kept: 0,
        active: [{ hold_id: 'h1', entity_type: 'release', entity_id: 'r1', entity_label: 'release 2026-Q4', reason: 'Audit Q4 sentinel', expires_at: null, runs_kept: 5, packs_kept: 0 }],
      },
      floor: { keep_last_runs: 10, runs_kept: 10, latest_passed_kept: true, suites_kept: 2 },
      references_broken: [{ table: 'run_baselines', column: 'baseline_run_id', count: 3, label: '3 runs lose their baseline link' }],
      references_measured: true,
    })
    await renderPage()
    await waitFor(() => expect(screen.getByText('Preview purge')).toBeTruthy())
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    const kept = await waitFor(() => document.querySelector('[data-retention-preview-kept]') as HTMLElement)
    expect(within(kept).getByText('Kept by hold: Audit Q4 sentinel — 5 runs, 0 packs')).toBeTruthy()
    expect(within(kept).getByText('Kept by the floor: 10 runs (the newest 10, the latest passing run, the latest passing run of 2 suites)')).toBeTruthy()
    expect(within(kept).getByText('3 runs lose their baseline link')).toBeTruthy()
  })
})

// ── W22b: markers, the window / pause, the jobs card, the instance card ─────

describe('RetentionPage — W22b inheritance, schedule and jobs', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    jobsHookCalls.length = 0
    mockIsAdmin = true
    storeState.activeProjectId = 'proj-1'
    storeState.activeProject = { id: 'proj-1', name: 'Checkout' }
    mockGet.mockResolvedValue(policyWithSources())
    mockUpdate.mockResolvedValue(policyWithSources())
  })

  async function ready() {
    await renderPage()
    await waitFor(() => expect(screen.getByText('Save policy')).toBeTruthy())
  }

  function markerOf(field: string): HTMLElement {
    const el = document.querySelector(`[data-retention-inherited="${field}"]`)
    if (!(el instanceof HTMLElement)) throw new Error(`no marker for ${field}`)
    return el
  }

  async function save() {
    await act(async () => {
      fireEvent.click(saveButton())
    })
  }

  it('a QA lead gets the refusal page and NO jobs request', async () => {
    mockIsAdmin = false
    await renderPage()
    expect(await screen.findByText('Admin access required')).toBeTruthy()
    expect(jobsHookCalls).toEqual([])
    expect(document.querySelector('[data-deletion-jobs]')).toBeNull()
    expect(document.querySelector('[data-retention-instance-defaults]')).toBeNull()
  })

  it('mounts the jobs card between Delete by criteria and the Danger zone, and the instance card last', async () => {
    await ready()
    expect(jobsHookCalls[0]).toBe('proj-1')
    const jobs = document.querySelector('[data-deletion-jobs]') as HTMLElement
    const criteria = screen.getByText('Delete by criteria').closest('section') as HTMLElement
    const danger = document.querySelector('section[aria-labelledby="retention-danger-heading"]') as HTMLElement
    const instance = document.querySelector('[data-retention-instance-defaults]') as HTMLElement
    expect(criteria.compareDocumentPosition(jobs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(jobs.compareDocumentPosition(danger) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(danger.compareDocumentPosition(instance) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('shows no marker and no schedule field without field_sources (an older server)', async () => {
    mockGet.mockResolvedValue(basePolicy())
    await ready()
    expect(document.querySelector('[data-retention-inherited]')).toBeNull()
    expect(document.querySelector('[data-retention-schedule]')).toBeNull()
    expect(dayInput('runs_days').disabled).toBe(false)
  })

  it('marks each field by its source; an inherited input shows the value, disabled', async () => {
    await ready()
    expect(within(markerOf('runs_days')).getByText('180 days (instance default)')).toBeTruthy()
    expect(within(markerOf('raw_events_days')).getByText('Project value')).toBeTruthy()
    expect(within(markerOf('keep_last_runs')).getByText('10 runs (default)')).toBeTruthy()
    expect(within(markerOf('enabled')).getByText('Off (default)')).toBeTruthy()
    expect(dayInput('runs_days').value).toBe('180')
    expect(dayInput('runs_days').disabled).toBe(true)
    expect(dayInput('raw_events_days').disabled).toBe(false)
    expect(dayInput('keep_last_runs').disabled).toBe(true)
    expect(saveButton().disabled).toBe(true)
  })

  it('Reset to inherited sends the field in inherit, never as a value', async () => {
    mockGet.mockResolvedValue(policyWithSources({ raw_events_days: 30 }))
    await ready()
    fireEvent.click(within(markerOf('raw_events_days')).getByRole('button', { name: 'Reset to inherited' }))
    expect(dayInput('raw_events_days').value).toBe('90')
    expect(dayInput('raw_events_days').disabled).toBe(true)
    await save()
    expect(mockUpdate.mock.calls[0]).toEqual(['proj-1', { inherit: ['raw_events_days'] }])
  })

  it('Override sends the inherited value as the project value, even unchanged', async () => {
    await ready()
    fireEvent.click(within(markerOf('runs_days')).getByRole('button', { name: 'Override' }))
    expect(dayInput('runs_days').disabled).toBe(false)
    await save()
    expect(mockUpdate.mock.calls[0]).toEqual(['proj-1', { runs_days: 180 }])
  })

  it('sends the window only when it changed', async () => {
    const own = policyWithSources()
    own.field_sources = { ...own.field_sources, purge_window_start_utc: 'project' }
    mockGet.mockResolvedValue(own)
    mockUpdate.mockResolvedValue(own)
    await ready()
    const select = document.getElementById('retention-purge_window_start_utc') as HTMLSelectElement
    expect(select.disabled).toBe(false)
    fireEvent.change(dayInput('raw_events_days'), { target: { value: '60' } })
    await save()
    expect(mockUpdate.mock.calls[0]).toEqual(['proj-1', { raw_events_days: 60 }])
    fireEvent.change(select, { target: { value: '3' } })
    await save()
    expect(mockUpdate.mock.calls[1]).toEqual(['proj-1', { purge_window_start_utc: 3 }])
  })

  it('pauses with its own PUT, disabled while the form has unsaved changes', async () => {
    await ready()
    const pause = screen.getByRole('button', { name: 'Pause 7 days' })
    fireEvent.change(dayInput('raw_events_days'), { target: { value: '60' } })
    expect(pause).toBeDisabled()
    fireEvent.change(dayInput('raw_events_days'), { target: { value: '90' } })
    expect(pause).toBeEnabled()
    await act(async () => {
      fireEvent.click(pause)
    })
    expect(mockUpdate.mock.calls[0]).toEqual(['proj-1', { pause_days: 7 }])
  })

  it('the preview lists the retained deletion archives, "not measured" from an older server', async () => {
    mockPreview.mockResolvedValue({
      cutoffs: { raw_events: '2026-05-04T00:00:00Z', runs: '2025-08-02T00:00:00Z', artifacts: '2026-02-03T00:00:00Z', audit: '2019-08-05T00:00:00Z' },
      candidates: { runs: 1, test_cases: 2, mongo_docs: {}, minio_objects: 0, event_archive_rows: 0, audit_rows: 0, compliance_packs_expired: 0, export_archives_expired: 2 },
    })
    await ready()
    await act(async () => {
      fireEvent.click(screen.getByText('Preview purge'))
    })
    const label = 'Retained deletion archives'
    await waitFor(() => expect(screen.getByText(label)).toBeTruthy())
    expect((screen.getByText(label).closest('tr') as HTMLElement).textContent).toBe(`${label}2`)
  })
})
