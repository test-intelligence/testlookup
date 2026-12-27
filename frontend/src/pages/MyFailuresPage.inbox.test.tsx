/**
 * UX redesign P4 item 5 (§5 "Inbox", owner decision D4): /my-failures is the
 * Inbox, tabs Assigned to me · Approvals.
 *
 *   - layout: header (with the tabs) → toolbar → the assigned failures
 *     (`data-primary`); no Status column, no static status chip; two-line rows;
 *   - `?tab=approvals` selects Approvals: AI reports (the old /reviews body),
 *     quarantine proposals and test-case approvals, filtered by source
 *     (`?source=`), the waiting count in the tab label;
 *   - W06 DEF-06: a QA lead also sees the Defects source (promoted defects
 *     awaiting approval); anyone else never requests that QA_LEAD-only queue,
 *     sees no chip and no section, and `?source=defects` reads as All;
 *   - in All Projects mode Approvals shows the project prompt /reviews showed
 *     and asks for none of its queues;
 *   - links point at the new URLs (the run's Analysis tab, Flaky tests ›
 *     Proposed), not the redirected old ones.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MyFailureListResponse } from '@/types/myFailures'

const state = vi.hoisted(() => ({ projectId: 'p1' as string, isQaLead: true }))

const failures = vi.hoisted(() => ({
  list: vi.fn(), count: vi.fn(), getReassignOptions: vi.fn(), reassign: vi.fn(), updateTriageStatus: vi.fn(),
}))
vi.mock('@/services/myFailuresService', () => ({ myFailuresService: failures }))

const reviews = vi.hoisted(() => ({ list: vi.fn(), accept: vi.fn(), reject: vi.fn() }))
vi.mock('@/services/reviewService', () => ({ reviewService: reviews }))

const quarantine = vi.hoisted(() => ({ list: vi.fn(), stats: vi.fn(), approve: vi.fn(), reject: vi.fn(), release: vi.fn() }))
vi.mock('@/services/flakyQuarantineService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/flakyQuarantineService')>(), flakyQuarantineService: quarantine }))

const cases = vi.hoisted(() => ({ listCases: vi.fn(), transitionCase: vi.fn(), reviewAction: vi.fn(), listMyExecutions: vi.fn() }))
vi.mock('@/services/testManagementService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/testManagementService')>(), testManagementService: cases }))

const defects = vi.hoisted(() => ({ listPendingDefects: vi.fn(), reviewDefect: vi.fn() }))
vi.mock('@/services/defectPromotionService', () => ({ defectPromotionService: defects }))

// W21d ACT-02: Inbox › Activity's one read (`/activity/mine`).
const activity = vi.hoisted(() => ({ listMyActivity: vi.fn() }))
vi.mock('@/services/activityService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/activityService')>(),
  listMyActivity: activity.listMyActivity,
}))

// W23a FAIL-11: Inbox › Insights' one read; `calls` records every (projectId, range, includeDismissed,
// limit) it was asked with, `answer` builds the reply from them.
const insights = vi.hoisted(() => ({
  calls: [] as unknown[][],
  answer: null as null | ((includeDismissed: boolean) => unknown),
}))
vi.mock('@/hooks/useInsights', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/hooks/useInsights')>()),
  useInsights: (projectId: string | null, range: string, includeDismissed = false, limit?: number) => {
    insights.calls.push([projectId, range, includeDismissed, limit])
    const data = projectId && insights.answer ? insights.answer(includeDismissed) : null
    return { data, error: undefined, isLoading: false, mutate: async () => undefined }
  },
}))

vi.mock('@/hooks/useFeatureFlags', () => ({ useFeatureEnabled: () => false }))
vi.mock('@/hooks/useAgentActions', async () => (await import('@/test/agentActionMocks')).agentActionHookMocks())

vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isQaLead: state.isQaLead, canAccessManagement: state.isQaLead, isQaEngineer: true }),
}))

vi.mock('@/services/permissionsService', () => ({
  permissionsService: {
    getMine: async (project_id: string) => ({ project_id, project_role: state.isQaLead ? 'QA_LEAD' : 'QA_ENGINEER' }),
  },
}))

vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: vi.fn((selector: (s: Record<string, unknown>) => unknown) =>
    selector({
      activeProjectId: state.projectId,
      activeProject: state.projectId === '__ALL__' ? null : { id: 'p1', name: 'Checkout' },
      projects: [{ id: 'p1', name: 'Checkout' }],
      setActiveProject: vi.fn(),
    }),
  ),
}))

vi.mock('@/store/authStore', () => ({
  useAuthStore: vi.fn((selector: (s: { user: { username: string } | null }) => unknown) =>
    selector({ user: { username: 'qalead' } })),
}))

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

import MyFailuresPage from './MyFailuresPage'
import { makeMyActivityItem, makeMyActivityPage } from '@/test/activityLiveMocks'
import { myExecution } from '@/test/planRunMocks'
import type { MyExecution } from '@/types/test-management'

const FAILURE = {
  id: 'cc1',
  test_name: 'test_checkout_pays',
  suite_name: 'Checkout',
  status: 'BROKEN',
  severity: 'major',
  error_message: 'AssertionError: expected 200',
  last_failure_step: 'Click "Pay"',
  assignment_reason: 'via CODEOWNERS: src/checkout/**',
  created_at: new Date(Date.now() - 3_600_000).toISOString(),
  test_run_id: 'run-12345678',
  build_number: '42',
  run_seq: 7,
  project_id: 'p1',
  project_name: 'Checkout',
  navigation_url: '/runs/run-12345678/tests/cc1',
  class_name: null,
  failure_category: null,
  duration_ms: null,
  failure_count: 3,
}

const assigned = (items: MyFailureListResponse['items'], unresolved = items.length): MyFailureListResponse => ({
  items, total: items.length, page: 1, size: 25, pages: items.length > 0 ? 1 : 0, unresolved_total: unresolved,
})

function review(id: string) {
  return {
    id, project_id: 'p1', kind: 'report', subject_type: 'pipeline_run', subject_id: `pipe-${id}`,
    pipeline_run_id: `pipe-${id}`, test_run_id: `run-${id}`, workflow_type: 'deep', state: 'pending_review',
    reviewed: false, reviewed_at: null, reason_code: null, notes: null, evidence_bundle_sha256: null,
    superseded_by: null, created_at: '2026-09-12T10:00:00Z', requires_human_review: true,
    ai_disclaimer: 'AI-generated content. Verify before acting.', ai_disclaimer_version: 'v1',
  }
}

function proposal(id: string, status = 'PROPOSED') {
  return {
    id, project_id: 'p1', test_fingerprint: `fp-${id}`, test_name: `test_quarantine_${id}`, suite_name: 'Checkout',
    status, flip_rate: 0.3, flip_window_size: 10, owner_name: null, defect_id: null, defect_jira_key: null,
    stale: false, ready_to_promote: false, consecutive_passes: 0, reviewer_notes: null,
    updated_at: '2026-09-02T00:00:00Z',
  }
}

function pendingDefect(id: string) {
  return {
    defect_id: id, project_id: 'p1', title: `Defect ${id}`, severity: 'CRITICAL', component: 'checkout',
    owner_team: 'payments', created_at: '2026-09-12T10:00:00Z', policy_reasons: ['CRITICAL severity'],
    jira_project_key: 'QA', run_id: `run-${id}`, cluster_id: `cl-${id}`, ai_confidence_score: 88,
  }
}

function testCase(id: string, status: string) {
  return {
    id, project_id: 'p1', title: `Case ${id}`, test_type: 'functional', priority: 'high', severity: 'major',
    test_suite_id: null, status, version: 2, is_automated: false, automation_status: 'manual',
    ai_generated: false, created_at: '2026-09-01T00:00:00Z', updated_at: '2026-09-03T00:00:00Z',
  }
}

/** The reader's test cases to run (TM-5 X5); `on`: test plan runs are on. */
const executions = (items: MyExecution[], on = true) => ({
  items, total: items.length, page: 1, size: 25, pages: items.length ? 1 : 0, enabled: on, to_do: items.filter((row) => row.status === 'not_run').length,
})

/** The router's current URL, rendered so a test can read it. */
function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const currentUrl = () => screen.getByTestId('location').textContent

function renderPage(url = '/my-failures') {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/my-failures" element={<><MyFailuresPage /><LocationProbe /></>} />
          <Route path="/runs/:rid/tests/:cid" element={<div>RUN PAGE</div>} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  state.projectId = 'p1'
  state.isQaLead = true
  failures.list.mockResolvedValue(assigned([FAILURE], 12))
  reviews.list.mockResolvedValue([review('r1'), review('r2')])
  quarantine.list.mockResolvedValue([proposal('q1'), proposal('q2', 'QUARANTINED')])
  quarantine.stats.mockResolvedValue({
    detected: 0, proposed: 1, approved: 0, quarantined: 1, recheck_scheduled: 0, re_quarantined: 0,
    released: 0, rejected: 0, expired: 0, total_live: 2,
  })
  cases.listCases.mockImplementation((_project: string | null, params: { status?: string }) =>
    Promise.resolve({
      items: params.status === 'review_requested' ? [testCase('c1', 'review_requested')] : [testCase('c2', 'under_review')],
      total: 1, page: 1, size: 50, pages: 1,
    }),
  )
  defects.listPendingDefects.mockResolvedValue({ items: [pendingDefect('pd1')], total: 1, page: 1, page_size: 100 })
  cases.listMyExecutions.mockResolvedValue(executions([], false))
})

const tab = (name: RegExp) => screen.getByRole('tab', { name })

// W27 PAN-04: a row's Update status / Reassign open IN THE PAGE, under that row.
describe('Inbox — the row forms open under their row', () => {
  const OTHER = { ...FAILURE, id: 'cc2', test_name: 'test_refund_twice', navigation_url: '/runs/run-12345678/tests/cc2' }
  const rowOf = (name: string) =>
    (screen.getAllByText(name).map((el) => el.closest('tr')).find((tr) => tr && !tr.hasAttribute('data-in-page-row')) as HTMLElement)

  beforeEach(() => {
    failures.list.mockResolvedValue(assigned([FAILURE, OTHER]))
    failures.getReassignOptions.mockResolvedValue({
      suite_owner: { user_id: 'u-dana', username: 'dana', full_name: 'Dana Whitfield', email: 'dana@example.test' },
      qa_engineers: [{ user_id: 'u-priya', username: 'priya', full_name: 'Priya Nair', email: 'priya@example.test' }],
    })
  })

  it('Update status renders in td[colspan="7"] right after its row, named by its heading; Escape closes it; no modal', async () => {
    renderPage()
    await screen.findByText('test_refund_twice')
    fireEvent.click(within(rowOf('test_checkout_pays')).getByRole('button', { name: 'Update status' }))
    const form = screen.getByRole('region', { name: 'Update triage status' })
    const formRow = form.closest('tr') as HTMLElement
    expect(formRow).toHaveAttribute('data-in-page-row')
    expect(formRow.previousElementSibling).toBe(rowOf('test_checkout_pays'))
    expect(formRow.querySelector('td')).toHaveAttribute('colspan', '7')
    expect(document.querySelector('[aria-modal]')).toBeNull()
    expect(screen.queryByRole('dialog')).toBeNull()
    // A click inside the form does not open the row's test page (the row's own click).
    fireEvent.click(within(form).getByRole('radio', { name: /^Flaky test/ }))
    expect(currentUrl()).toBe('/my-failures')
    fireEvent.keyDown(within(form).getByRole('radio', { name: /^Flaky test/ }), { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'Update triage status' })).toBeNull()
    expect(failures.updateTriageStatus).not.toHaveBeenCalled()
  })

  it("Reassign on another row while a status is picked asks first; Discard changes opens it under that row", async () => {
    renderPage()
    await screen.findByText('test_refund_twice')
    fireEvent.click(within(rowOf('test_checkout_pays')).getByRole('button', { name: 'Update status' }))
    const triage = screen.getByRole('region', { name: 'Update triage status' })
    fireEvent.click(within(triage).getByRole('radio', { name: /^Defect created/ }))

    fireEvent.click(within(rowOf('test_refund_twice')).getByRole('button', { name: 'Reassign' }))
    expect(within(triage).getByRole('group', { name: 'Discard your changes to "Update triage status"?' })).toBeInTheDocument()
    expect(failures.getReassignOptions).not.toHaveBeenCalled()
    fireEvent.click(within(triage).getByRole('button', { name: 'Discard changes' }))

    const reassign = screen.getByRole('region', { name: 'Reassign failure' })
    expect((reassign.closest('tr') as HTMLElement).previousElementSibling).toBe(rowOf('test_refund_twice'))
    expect(screen.queryByRole('region', { name: 'Update triage status' })).toBeNull()
    // The options are read only once the form opens, for that row.
    await waitFor(() => expect(failures.getReassignOptions).toHaveBeenCalledWith('cc2'))
    expect(await within(reassign).findByRole('radio', { name: /Dana Whitfield/ })).toBeChecked()
  })
})

describe('Inbox — Assigned to me', () => {
  it('puts the failures first: header and tabs, toolbar, then [data-primary]; no other tab bar or Disclosure before it', async () => {
    const { container } = renderPage()
    await screen.findByText('test_checkout_pays')
    const primaries = container.querySelectorAll('[data-primary]')
    expect(primaries).toHaveLength(1)
    const primary = primaries[0]
    expect(within(primary as HTMLElement).getByRole('table', { name: 'Assigned failures' })).toBeInTheDocument()
    const pageTabs = within(container.querySelector('[data-page-header]') as HTMLElement).getByRole('tablist', { name: 'Inbox' })
    expect(pageTabs.compareDocumentPosition(primary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    for (const other of container.querySelectorAll('[role="tablist"], [data-disclosure]')) {
      if (other === pageTabs) continue
        expect(other.compareDocumentPosition(primary) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
    }
    expect(screen.getByRole('heading', { level: 1, name: 'Inbox' })).toBeInTheDocument()
  })

  it('has no Status column and no static status chip (§5 Delete)', async () => {
    renderPage()
    await screen.findByText('test_checkout_pays')
    expect(screen.queryByRole('columnheader', { name: 'Status' })).toBeNull()
    expect(screen.queryByText('FAILED, BROKEN')).toBeNull()
    expect(screen.queryByText('BROKEN')).toBeNull()
  })

  it('draws a row in two lines: the test over its error, failing step and assignment reason', async () => {
    renderPage()
    const name = await screen.findByText('test_checkout_pays')
    const cell = name.closest('td') as HTMLElement
    expect(cell.children).toHaveLength(2)
    const detail = cell.querySelector('[data-row-detail]') as HTMLElement
    expect(detail).toHaveTextContent('AssertionError: expected 200 · failed at: Click "Pay" · via CODEOWNERS: src/checkout/**')
    expect(detail).toHaveAttribute('title', 'AssertionError: expected 200 · failed at: Click "Pay" · via CODEOWNERS: src/checkout/**')
    // The run cell: Run #N over its time, one line each. S-E-3: the run id is the
    // time line's tooltip, never printed as a slug.
    const run = screen.getByText('Run #7').closest('td') as HTMLElement
    expect(run).toHaveTextContent(/Run #7.+/)
    expect(run).not.toHaveTextContent(/run-1234/)
    expect(run.querySelector('[title="run-12345678"]')).not.toBeNull()
  })

  // Browser E2E pass (2026-10-08): a lead opens on the team scope, and the tab
  // read "Assigned to me 62" over the team's 62 while none were theirs (the
  // sidebar badge said 0). The tab and the count are named for the list shown.
  it('a lead opens on the team: the tab is "Team failures" with the team count, selected by default', async () => {
    renderPage()
    await waitFor(() => expect(tab(/^Team failures/)).toHaveTextContent('Team failures12'))
    expect(tab(/^Team failures/)).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('tab', { name: /^Assigned to me/ })).toBeNull()
    expect(screen.getByText('unresolved')).toBeInTheDocument()
    expect(failures.list).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'team' }))
  })

  it('a lead who picks Mine: "Assigned to me", with their own count', async () => {
    renderPage()
    await screen.findByText('test_checkout_pays')
    failures.list.mockResolvedValue(assigned([FAILURE], 3))
    fireEvent.click(screen.getByText('mine'))
    await waitFor(() => expect(tab(/^Assigned to me/)).toHaveTextContent('Assigned to me3'))
    expect(screen.getByText('assigned')).toBeInTheDocument()
    expect(failures.list).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'mine' }))
  })

  it('anyone else sees only their own: "Assigned to me"', async () => {
    state.isQaLead = false
    renderPage()
    await waitFor(() => expect(tab(/^Assigned to me/)).toHaveTextContent('Assigned to me12'))
    expect(screen.queryByRole('tab', { name: /^Team failures/ })).toBeNull()
  })

  it('keeps the shared window control: picking 24h re-fetches page 1', async () => {
    renderPage()
    await screen.findByText('test_checkout_pays')
    fireEvent.click(screen.getByRole('radio', { name: '24h' }))
    await waitFor(() => expect(failures.list).toHaveBeenCalledWith(expect.objectContaining({ days: 1, page: 1 })))
  })
})

describe('Inbox — Approvals (?tab=approvals)', () => {
  it('?tab=approvals selects Approvals and renders the four sources under "All" for a QA lead', async () => {
    const { container } = renderPage('/my-failures?tab=approvals')
    expect(tab(/^Approvals/)).toHaveAttribute('aria-selected', 'true')
    const primary = container.querySelector('[data-primary]') as HTMLElement
    expect(within(primary).getByRole('region', { name: 'Run reports' })).toBeInTheDocument()
    expect(within(primary).getByRole('region', { name: 'Quarantine proposals' })).toBeInTheDocument()
    expect(within(primary).getByRole('region', { name: 'Test cases' })).toBeInTheDocument()
    const defectRegion = await within(primary).findByRole('region', { name: 'Defects' })
    expect(await within(defectRegion).findByText('Defect pd1')).toBeInTheDocument()
    expect(within(defectRegion).getByRole('link', { name: 'Open Defects' })).toHaveAttribute('href', '/defects')
    expect(defects.listPendingDefects).toHaveBeenCalledWith('p1', 1, 100)
    expect(await screen.findAllByTestId('review-row')).toHaveLength(2)
    expect(await screen.findByText('test_quarantine_q1')).toBeInTheDocument()
    // Only the proposal is an approval; the quarantined request is not.
    expect(screen.queryByText('test_quarantine_q2')).toBeNull()
    expect(await screen.findByText('Case c1')).toBeInTheDocument()
    expect(screen.getByText('Case c2')).toBeInTheDocument()
    // The assigned list is not on this tab.
    expect(screen.queryByRole('table', { name: 'Assigned failures' })).toBeNull()
  })

  it('counts what is waiting in the tab label and per source (2 reports + 1 proposal + 2 cases + 1 defect)', async () => {
    renderPage()
    await waitFor(() => expect(tab(/^Approvals/)).toHaveTextContent('Approvals6'))
    fireEvent.click(tab(/^Approvals/))
    expect(currentUrl()).toBe('/my-failures?tab=approvals')
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Run reports 2' })).toBeInTheDocument())
    expect(screen.getByRole('radio', { name: 'Quarantine proposals 1' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Test cases 2' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Defects 1' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'All 6' })).toHaveAttribute('aria-checked', 'true')
  })

  it("counts the defects queue by the server's total, not the page's length", async () => {
    defects.listPendingDefects.mockResolvedValue({ items: [pendingDefect('pd1')], total: 120, page: 1, page_size: 100 })
    renderPage('/my-failures?tab=approvals')
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Defects 120' })).toBeInTheDocument())
    expect(tab(/^Approvals/)).toHaveTextContent('Approvals125')
  })

  it('a QA engineer gets no Defects source, never requests that queue, and counts the other three', async () => {
    state.isQaLead = false
    const { container } = renderPage('/my-failures?tab=approvals')
    await waitFor(() => expect(tab(/^Approvals/)).toHaveTextContent('Approvals5'))
    expect(screen.getByRole('radio', { name: 'All 5' })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /^Defects/ })).toBeNull()
    expect(within(container.querySelector('[data-primary]') as HTMLElement).queryByRole('region', { name: 'Defects' })).toBeNull()
    expect(defects.listPendingDefects).not.toHaveBeenCalled()
  })

  it('?source=defects narrows a QA lead to the defects queue', async () => {
    renderPage('/my-failures?tab=approvals&source=defects')
    expect(await screen.findByText('Defect pd1')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Defects/ })).toHaveAttribute('aria-checked', 'true')
    expect(screen.queryByRole('region', { name: 'Run reports' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Test cases' })).toBeNull()
  })

  it('?source=defects reads as All for anyone but a QA lead', async () => {
    state.isQaLead = false
    renderPage('/my-failures?tab=approvals&source=defects')
    const sources = screen.getByRole('radiogroup', { name: 'Approval source' })
    expect(within(sources).getByRole('radio', { name: /^All/ })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('region', { name: 'Run reports' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Defects' })).toBeNull()
    await waitFor(() => expect(tab(/^Approvals/)).toHaveTextContent('Approvals5'))
    expect(defects.listPendingDefects).not.toHaveBeenCalled()
  })

  it('approves a defect from the inbox: the row leaves and the count drops', async () => {
    defects.reviewDefect.mockResolvedValue({
      defect_id: 'pd1', approval_status: 'approved', message: 'Defect approved successfully.',
      jira_ticket: null, jira_url: null, jira_status: 'not_filed', jira_reason: 'offline_mode',
    })
    renderPage('/my-failures?tab=approvals&source=defects')
    await screen.findByText('Defect pd1')
    defects.listPendingDefects.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 100 })
    await act(async () => {
      fireEvent.click(screen.getByTestId('defect-approve'))
    })
    expect(defects.reviewDefect).toHaveBeenCalledWith('pd1', { action: 'approve' })
    expect(screen.queryByText('Defect pd1')).toBeNull()
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Defects 0' })).toBeInTheDocument())
    expect(tab(/^Approvals/)).toHaveTextContent('Approvals5')
  })

  it('filters by source, kept in ?source=', async () => {
    renderPage('/my-failures?tab=approvals&source=quarantine')
    expect(await screen.findByText('test_quarantine_q1')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Run reports' })).toBeNull()
    expect(screen.queryByRole('region', { name: 'Test cases' })).toBeNull()
    fireEvent.click(screen.getByRole('radio', { name: /^Run reports/ }))
    expect(currentUrl()).toBe('/my-failures?tab=approvals&source=reports')
    expect(await screen.findAllByTestId('review-row')).toHaveLength(2)
    expect(screen.queryByRole('region', { name: 'Quarantine proposals' })).toBeNull()
  })

  it('links to the new URLs: a report to its run\'s Analysis tab, proposals to Flaky tests › Proposed', async () => {
    renderPage('/my-failures?tab=approvals')
    const [first] = await screen.findAllByRole('link', { name: 'Open report' })
    expect(first).toHaveAttribute('href', '/runs/run-r1?tab=analysis')
    expect(screen.getByRole('link', { name: 'Open in Flaky tests' })).toHaveAttribute('href', '/flaky?tab=proposed')
    for (const link of screen.getAllByRole('link')) {
      expect(link.getAttribute('href')).not.toMatch(/\/intelligence|\/reviews|\/quarantine|\/flaky-coach/)
    }
  })

  it('accepts an AI report from the inbox', async () => {
    reviews.accept.mockResolvedValue({})
    renderPage('/my-failures?tab=approvals&source=reports')
    const [accept] = await screen.findAllByTestId('review-accept')
    fireEvent.click(accept)
    await act(async () => {
      fireEvent.click(screen.getByTestId('review-confirm'))
    })
    expect(reviews.accept).toHaveBeenCalledWith('r1', undefined)
  })

  it('decides a test case with an audit note', async () => {
    cases.reviewAction.mockResolvedValue(testCase('c1', 'approved'))
    renderPage('/my-failures?tab=approvals&source=cases')
    const row = (await screen.findByText('Case c1')).closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: 'Approve' }))
    const dialog = screen.getByRole('region', { name: 'Approve' })
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Steps are complete' } })
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    })
    expect(cases.reviewAction).toHaveBeenCalledWith('c1', 'approve', 'Steps are complete')
    await waitFor(() => expect(screen.queryByText('Case c1')).toBeNull())
  })

  it('approves a quarantine proposal from the inbox', async () => {
    quarantine.approve.mockResolvedValue({})
    renderPage('/my-failures?tab=approvals&source=quarantine')
    await screen.findByText('test_quarantine_q1')
    fireEvent.click(screen.getByTestId('quarantine-approve'))
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Confirm approve' }))
    })
    expect(quarantine.approve).toHaveBeenCalledWith('q1', { notes: undefined })
  })

  it('shows the project prompt in All Projects mode and asks for no queue', async () => {
    state.projectId = '__ALL__'
    renderPage('/my-failures?tab=approvals')
    expect(screen.getByText('Select a project')).toBeInTheDocument()
    expect(tab(/^Approvals/)).toHaveTextContent(/^Approvals$/)
    await waitFor(() => expect(failures.list).toHaveBeenCalled())
    expect(reviews.list).not.toHaveBeenCalled()
    expect(quarantine.list).not.toHaveBeenCalled()
    expect(cases.listCases).not.toHaveBeenCalled()
    expect(defects.listPendingDefects).not.toHaveBeenCalled()
  })

  it('opens the reports help section on the Approvals tab', () => {
    renderPage('/my-failures?tab=approvals')
    const help = screen.getByRole('button', { name: 'Help: Inbox' })
    expect(help).toHaveAttribute('data-help-topic', 'reports')
    expect(help).toHaveAttribute('data-help-anchor', 'the-decision-report-is-verified-before-publication')
  })
})

// W21d ACT-02: Inbox › Activity, for EVERY role. Its read happens only while
// the tab is open, so the default tab issues no new request.
describe('Inbox — the Activity tab (ACT-02)', () => {
  beforeEach(() => {
    activity.listMyActivity.mockResolvedValue(makeMyActivityPage({
      items: [makeMyActivityItem({
        involvement: 'mentioned',
        project_id: 'p1',
        summary: 'Ana commented on test case Login works',
      })],
      total: 3,
      projects: 1,
    }))
  })

  it('is the third tab, has no count, and nothing reads /activity/mine until it is opened', async () => {
    renderPage()
    await screen.findByText('test_checkout_pays')
    const tabs = screen.getAllByRole('tab')
    // W23a FAIL-11: four tabs since Insights joined LAST; Activity keeps its place.
    expect(tabs).toHaveLength(4)
    expect(tabs[2]).toHaveTextContent(/^Activity$/)
    expect(activity.listMyActivity).not.toHaveBeenCalled()

    fireEvent.click(tab(/^Activity/))
    expect(await screen.findByText('Ana commented on test case Login works')).toBeInTheDocument()
    expect(currentUrl()).toBe('/my-failures?tab=activity')
    expect(activity.listMyActivity).toHaveBeenCalledWith(expect.objectContaining({ view: 'all', project_id: 'p1' }))
    expect(screen.getByText(/^3 events in the last /)).toBeInTheDocument()
    expect(within(screen.getByRole('feed')).getByText('Mentioned you')).toBeInTheDocument()
    expect(screen.getByText(/^What you did and what involves you .* across Checkout\.$/)).toBeInTheDocument()
    expect(tabs[2]).toHaveTextContent(/^Activity$/)
  })

  it('every role opens it: a non-lead in All Projects reads every project and sees each row\'s project', async () => {
    state.isQaLead = false
    state.projectId = '__ALL__'
    renderPage('/my-failures?tab=activity')
    expect(await screen.findByText('Ana commented on test case Login works')).toBeInTheDocument()
    expect(activity.listMyActivity.mock.calls[0][0]).not.toHaveProperty('project_id')
    expect(document.querySelector('[data-activity-project]')?.textContent).toBe('Checkout')
    expect(screen.getByText(/across all your projects\.$/)).toBeInTheDocument()
  })
})

// W23a FAIL-11 (contract §2.1 D-2 / §4.1): Inbox › Insights, the fourth tab. Its read happens only
// while it is open, so an Inbox load issues no new request; it carries no count.
describe('Inbox — the Insights tab (FAIL-11)', () => {
  beforeEach(async () => {
    insights.calls = []
    const { insight, insightList } = await import('@/test/insightCadenceMocks')
    const open = insight({ id: 'open-1', title: 'Flaky tests rising in suite Payments sentinel (1 → 4)', kind: 'flake_rising', severity: 'medium', run_path: null })
    const dismissed = insight({ id: 'gone-1', title: 'Suite Payments sentinel is 2.4× slower than its previous 20 runs',
      dismissed_at: new Date(Date.now() - 3_600_000).toISOString(), dismissed_by_name: 'Alice Lead' })
    insights.answer = (includeDismissed) => {
      const items = includeDismissed ? [open, dismissed] : [open]
      return { ...insightList(items), total: items.length, dismissed_total: 1 }
    }
  })

  it('is the fourth tab, last, with no count; nothing reads insights until it is opened', async () => {
    renderPage()
    await screen.findByText('test_checkout_pays')
    const tabs = screen.getAllByRole('tab')
    expect(tabs.map((t) => t.textContent?.replace(/\d+$/, ''))).toEqual(['Team failures', 'Approvals', 'Activity', 'Insights'])
    expect(tabs[3]).toHaveTextContent(/^Insights$/)
    expect(insights.calls).toEqual([])

    fireEvent.click(tab(/^Insights/))
    expect(await screen.findByText('Flaky tests rising in suite Payments sentinel (1 → 4)')).toBeInTheDocument()
    expect(currentUrl()).toBe('/my-failures?tab=insights')
    expect(insights.calls[insights.calls.length - 1]).toEqual(['p1', '7d', false, 100])
    expect(document.querySelector('[data-insights-showing]')).toHaveTextContent('Showing 1 of 1')
    expect(screen.getByText(/^Patterns across runs in Checkout: slower tests and suites/)).toBeInTheDocument()
    expect(tabs[3]).toHaveTextContent(/^Insights$/)
  })

  it('Show dismissed (n) asks with include_dismissed and shows who dismissed', async () => {
    renderPage('/my-failures?tab=insights')
    await screen.findByText('Flaky tests rising in suite Payments sentinel (1 → 4)')
    expect(screen.queryByText(/^Dismissed by Alice Lead/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show dismissed (1)' }))
    expect(insights.calls[insights.calls.length - 1]).toEqual(['p1', '7d', true, 100])
    expect(await screen.findByText(/^Dismissed by Alice Lead · /)).toBeInTheDocument()
    expect(document.querySelector('[data-insights-showing]')).toHaveTextContent('Showing 2 of 2')
  })

  it('All Projects: the project prompt, and no project read', async () => {
    state.projectId = '__ALL__'
    renderPage('/my-failures?tab=insights')
    expect(await screen.findByText('Select a project')).toBeInTheDocument()
    // The header's subtitle and the prompt say the same sentence.
    expect(screen.getAllByText('Insights belong to one project: pick it to see them.')).toHaveLength(2)
    expect(insights.calls.every(([projectId]) => projectId === null)).toBe(true)
  })
})

// TM-5 X5: the test cases of open test plan runs that are assigned to the reader.
describe('Inbox › My executions', () => {
  const MINE = [myExecution(1, 'Pay by card'), myExecution(2, 'Refund an order', { status: 'failed' })]

  it('is offered where test plan runs are on, with what is still to run as its count', async () => {
    cases.listMyExecutions.mockResolvedValue(executions(MINE))
    renderPage()
    expect(await screen.findByRole('tab', { name: /My executions/ })).toHaveTextContent('My executions1')
    expect(cases.listMyExecutions).toHaveBeenCalledWith({ project_id: 'p1', to_do: true, page: 1, size: 25 })
    fireEvent.click(tab(/My executions/))
    expect(await screen.findByRole('button', { name: 'Pay by card' })).toBeInTheDocument()
    expect(currentUrl()).toBe('/my-failures?tab=executions')
    expect(screen.getByText('Test cases of open test plan runs assigned to you across Checkout.')).toBeInTheDocument()
  })

  it('is not offered where they are off, and its address then shows the assigned failures', async () => {
    renderPage('/my-failures?tab=executions')
    expect(await screen.findByText('test_checkout_pays')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: /My executions/ })).toBeNull()
    expect(tab(/Team failures/)).toHaveAttribute('aria-selected', 'true')
  })

  it('All Projects asks for every project of the reader', async () => {
    state.projectId = '__ALL__'
    cases.listMyExecutions.mockResolvedValue(executions(MINE))
    renderPage('/my-failures?tab=executions')
    expect(await screen.findByRole('button', { name: 'Pay by card' })).toBeInTheDocument()
    expect(cases.listMyExecutions.mock.calls.every(([params]) => !('project_id' in params))).toBe(true)
  })
})
