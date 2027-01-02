/**
 * The test case body (UX redesign P4, `02-design-spec.md` §5 "Test case"):
 * chips → the error + stack trace + AI root cause (`data-primary`) → tabs
 * History · Steps · Details (`?tab=`), and the `compact` shape the Run page
 * opens in a side panel.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import TestCaseBody from './TestCaseBody'
import { useTestCase, useTestCaseHistory, useTestStepFlips, useTestSteps } from '@/hooks/useRuns'
import { useSimilarFailures } from '@/hooks/useSimilarFailures'
import { useHttpExchanges } from '@/hooks/useHttpExchanges'
import { useAuthStore } from '@/store/authStore'

vi.mock('@/hooks/useRuns', () => ({
  useTestCase: vi.fn(),
  useTestSteps: vi.fn(() => ({ data: undefined, isLoading: false })),
  useTestCaseHistory: vi.fn(() => ({ data: undefined, isLoading: false })),
  useTestStepFlips: vi.fn(() => ({ data: undefined, isLoading: false })),
}))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: vi.fn((selector: (s: unknown) => unknown) =>
    selector({ activeProjectId: 'proj-1', activeProject: { id: 'proj-1', name: 'Project One' } })),
}))
const roleHere = vi.fn()
const getRun = vi.fn()
vi.mock('@/services/runsService', () => ({ runsService: { get: (id: string) => getRun(id) } }))
vi.mock('@/services/permissionsService', () => ({ permissionsService: { getMine: (id: string) => roleHere(id) } }))
// The AI panel fetches its stored analysis; here it only has to be where it belongs. `aiPanel.explains`
// stands for "an analysis is shown": the panel then tells its host so and holds the host's step-flip
// report in its collapsed section (issue 995).
const aiPanel = vi.hoisted(() => ({ explains: false }))
vi.mock('@/components/ai/AIAnalysisPanel', async () => {
  const { useEffect } = await import('react')
  function PanelStub({ testCaseId, stepFlakiness, onExplained }: {
    testCaseId: string
    stepFlakiness?: React.ReactNode
    onExplained?: (shown: boolean) => void
  }) {
    useEffect(() => { onExplained?.(aiPanel.explains) }, [onExplained])
    return (
      <div data-testid="ai-panel">
        AI analysis of {testCaseId}
        {aiPanel.explains && <div data-testid="panel-step-flakiness">{stepFlakiness}</div>}
      </div>
    )
  }
  return { default: PanelStub }
})
// W12 SRCH-01: the Similar failures tab's read (asked only while the tab is open).
vi.mock('@/hooks/useSimilarFailures', () => ({
  useSimilarFailures: vi.fn(() => ({
    data: {
      items: [{
        test_case_id: 'near-1', test_run_id: 'run-9', test_name: 'checkout total rounds tax', suite_name: 'Checkout',
        status: 'FAILED', failure_count: 2, last_run_date: '2026-09-18T09:00:00Z', relevance_score: 0.82,
      }],
      total: 1,
      query: 'checkout total includes tax',
      semantic_status: 'ok',
    },
    error: undefined,
    isLoading: false,
  })),
}))
// W23d AGT-14: the HTTP exchanges tab's read (asked only while the tab is open).
vi.mock('@/hooks/useHttpExchanges', () => ({
  useHttpExchanges: vi.fn(() => ({
    data: { items: [], total: 0, dropped: 0, run_cap_reached: false },
    error: undefined,
    isLoading: false,
    mutate: vi.fn(),
  })),
}))

const ERROR ='AssertionError: expected total 108.00 but was 100.00'
const TRACE = `${ERROR}\n    at com.example.checkout.TotalSpec.checkoutTotalIncludesTax(TotalSpec.java:42)`

function failedCase(over: Record<string, unknown> = {}) {
  return {
    id: 'test-1',
    test_name: 'checkout total includes tax',
    full_name: 'com.example.checkout.TotalSpec.checkoutTotalIncludesTax',
    class_name: 'TotalSpec',
    suite_name: 'Checkout',
    status: 'FAILED',
    duration_ms: 4_210,
    severity: 'critical',
    feature: 'Totals',
    owner: 'payments-team',
    created_at: '2026-09-18T10:00:00Z',
    tags: ['smoke', 'checkout'],
    error_message: ERROR,
    has_attachments: false,
    identity: { test_case_id: 'test-1', fingerprint: 'fp-checkout-total', history_id: 'hist-1' },
    execution: { status: 'FAILED', error_message: ERROR, stack_trace: TRACE, step_count: 3, failure_category: 'PRODUCT_BUG' },
    provenance: { parser_format: 'junit', parser_version: '2.4.1', format: 'junit' },
    ...over,
  }
}

function setCase(tc: unknown) {
  vi.mocked(useTestCase).mockReturnValue({ data: tc, isLoading: false } as never)
}

function Where() {
  const { search } = useLocation()
  return <output data-testid="search">{search}</output>
}

function renderBody(path = '/runs/run-1/tests/test-1', compact = false) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/runs/:runId/tests/:testId"
          element={<><TestCaseBody runId="run-1" testId="test-1" compact={compact} /><Where /></>}
        />
      </Routes>
    </MemoryRouter>,
  )
}

const primary = () => document.querySelector('[data-primary]') as HTMLElement
const tablist = () => screen.getByRole('tablist', { name: 'Test case sections' })
const follows = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)

beforeEach(() => {
  aiPanel.explains = false
  setCase(failedCase())
  vi.mocked(useTestSteps).mockClear()
  vi.mocked(useTestCaseHistory).mockClear()
  vi.mocked(useTestStepFlips).mockClear()
  vi.mocked(useSimilarFailures).mockClear()
  vi.mocked(useHttpExchanges).mockClear()
})

describe('TestCaseBody — the answer first (P4)', () => {
  it('shows the earlier failure alongside a passing rerun', () => {
    setCase(failedCase({ status: 'PASSED', error_message: null, execution: { status: 'PASSED', previous_status: 'FAILED' } }))
    renderBody()
    const chips = document.querySelector('[data-test-case-chips]') as HTMLElement
    expect(chips).toHaveTextContent('Passed')
    expect(chips).toHaveTextContent('Earlier in this run')
    expect(chips).toHaveTextContent('FAILED')
  })

  it('puts the chips, then the error + stack trace + AI root cause, before the tabs', () => {
    renderBody()
    const chips = document.querySelector('[data-test-case-chips]') as HTMLElement
    expect(document.querySelectorAll('[data-primary]')).toHaveLength(1)
    expect(follows(chips, primary())).toBe(true)
    expect(follows(primary(), tablist())).toBe(true)
    // The chips: suite, class, status, duration, tags.
    for (const text of ['Checkout', 'TotalSpec', 'Failed', '4.2s', 'smoke', 'checkout']) {
      expect(within(chips).getAllByText(text, { exact: true }).length, text).toBeGreaterThan(0)
    }
    // The answer: the error, the trace (under a plain title, not `<Class>.java`), the AI root cause.
    expect(within(primary()).getByText(ERROR, { selector: '[data-test-case-error]' })).toBeInTheDocument()
    expect(within(primary()).getByText('Stack trace')).toBeInTheDocument()
    expect(within(primary()).getByText(/TotalSpec\.java:42/)).toBeInTheDocument()
    expect(within(primary()).getByTestId('ai-panel')).toHaveTextContent('AI analysis of test-1')
    expect(screen.queryByText('TotalSpec.java')).toBeNull()
  })

  it('without a stack trace the error message is the log, under its own name', () => {
    setCase(failedCase({ execution: { status: 'FAILED', error_message: ERROR } }))
    renderBody()
    expect(within(primary()).getByText('Error message')).toBeInTheDocument()
    expect(primary().querySelector('[data-test-case-error]')).toBeNull()
    expect(within(primary()).getByText(ERROR)).toBeInTheDocument()
  })

  it('a passed test: no AI analysis is offered', () => {
    setCase(failedCase({ status: 'PASSED', error_message: null, execution: { status: 'PASSED' } }))
    renderBody()
    expect(within(primary()).queryByTestId('ai-panel')).toBeNull()
    expect(within(primary()).getByText('Analysis is only available for failed or broken tests')).toBeInTheDocument()
  })

  it('deletes the metadata grid that repeated the chips (§5): its fields live in Details', () => {
    renderBody()
    expect(screen.queryByText('Run Date')).toBeNull()
    expect(screen.queryByText('payments-team')).toBeNull()
    fireEvent.click(within(tablist()).getByRole('tab', { name: /Details/ }))
    const result = screen.getByRole('region', { name: 'This result' })
    for (const text of ['critical', 'Totals', 'payments-team', 'PRODUCT_BUG', 'test-1']) {
      expect(within(result).getByText(text), text).toBeInTheDocument()
    }
    expect(within(result).getByRole('link', { name: 'run-1' })).toHaveAttribute('href', '/runs/run-1')
  })

  // W29d UIX-04c: ThisResult's labels are the scale's eyebrow (11 px, was 10), and leading-tight keeps
  // each label | value baseline row from growing 1 px on CI's DejaVu (contract §1.7 fit remedy 4).
  it("Details: ThisResult's labels carry eyebrow leading-tight and no arbitrary size", () => {
    renderBody('/runs/run-1/tests/test-1?tab=details')
    const result = screen.getByRole('region', { name: 'This result' })
    for (const text of ['Result ID', 'Run', 'Severity', 'Owner', 'Failure category']) {
      const label = within(result).getByText(text, { exact: true })
      expect(label, text).toHaveClass('eyebrow', 'leading-tight', 'uppercase')
      expect(label.className, text).not.toMatch(/text-\[\d|tracking-/)
    }
  })
})

describe('TestCaseBody — the tabs (?tab=)', () => {
  it('History is the default: the cross-run history and the step-flip report; the step tree is not asked for', () => {
    renderBody()
    expect(within(tablist()).getByRole('tab', { name: /History/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('No cross-run history available for this test.')).toBeInTheDocument()
    expect(screen.getByText('Cross-run step flakiness')).toBeInTheDocument()
    expect(useTestCaseHistory).toHaveBeenCalledWith('run-1', 'test-1')
    expect(useTestStepFlips).toHaveBeenCalledWith('run-1', 'test-1')
    expect(useTestSteps).not.toHaveBeenCalled()
  })

  // Issue 995: the step-flip report is in the root cause card's collapsed section while the card shows
  // an analysis, and nowhere twice.
  it('while the root cause card shows an analysis, the step-flip report is in the card and not in History', async () => {
    aiPanel.explains = true
    renderBody()
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Cross-run step flakiness' })).toBeNull())
    expect(screen.getAllByText('Not enough cross-run step history to detect step-level flakiness yet.')).toHaveLength(1)
    expect(within(screen.getByTestId('panel-step-flakiness')).getByText('Not enough cross-run step history to detect step-level flakiness yet.')).toBeInTheDocument()
    expect(useTestStepFlips).toHaveBeenCalledWith('run-1', 'test-1')
    // The rest of History stays.
    expect(screen.getByText('No cross-run history available for this test.')).toBeInTheDocument()
  })

  it('a passed test keeps the step-flip report in History (it has no root cause card)', () => {
    aiPanel.explains = true
    setCase(failedCase({ status: 'PASSED', error_message: null, execution: { status: 'PASSED' } }))
    renderBody()
    expect(screen.getByRole('heading', { name: 'Cross-run step flakiness' })).toBeInTheDocument()
  })

  it('?tab=steps opens Steps (the step count in its label), and asks for the step tree', () => {
    renderBody('/runs/run-1/tests/test-1?tab=steps')
    const steps = within(tablist()).getByRole('tab', { name: /Steps/ })
    expect(steps).toHaveAttribute('aria-selected', 'true')
    expect(steps).toHaveTextContent('Steps3')
    expect(screen.getByRole('tabpanel')).toHaveAttribute('data-test-case-tab', 'steps')
    expect(useTestSteps).toHaveBeenCalledWith('run-1', 'test-1')
    expect(screen.queryByText('Cross-run step flakiness')).toBeNull()
  })

  it('?tab=details opens Details: the ids, the fingerprint, the parser', () => {
    renderBody('/runs/run-1/tests/test-1?tab=details')
    expect(within(tablist()).getByRole('tab', { name: /Details/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('fp-checkout-total')).toBeInTheDocument()
    expect(screen.getByText('hist-1')).toBeInTheDocument()
    expect(screen.getByText('2.4.1')).toBeInTheDocument()
  })

  it('a click writes ?tab=, and the default tab has the clean URL', () => {
    renderBody()
    fireEvent.click(within(tablist()).getByRole('tab', { name: /Details/ }))
    expect(screen.getByTestId('search')).toHaveTextContent('?tab=details')
    fireEvent.click(within(tablist()).getByRole('tab', { name: /History/ }))
    expect(screen.getByTestId('search')).toHaveTextContent(/^$/)
  })

  it('an unknown ?tab= reads as History', () => {
    renderBody('/runs/run-1/tests/test-1?tab=analysis')
    expect(within(tablist()).getByRole('tab', { name: /History/ })).toHaveAttribute('aria-selected', 'true')
  })
})

describe('TestCaseBody — compact (the Run page\'s side panel)', () => {
  it('has no data-primary (the host page has its own), shows the full name, and keeps the tab out of the URL', () => {
    renderBody('/runs/run-1/tests/test-1?tab=tests', true)
    expect(document.querySelector('[data-primary]')).toBeNull()
    expect(document.querySelector('[data-test-case-body]')).toHaveAttribute('data-compact', 'true')
    expect(screen.getByText('com.example.checkout.TotalSpec.checkoutTotalIncludesTax')).toBeInTheDocument()
    // The host's ?tab=tests is not ours: History is selected, and a click leaves the URL alone.
    expect(within(tablist()).getByRole('tab', { name: /History/ })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(within(tablist()).getByRole('tab', { name: /Steps/ }))
    expect(within(tablist()).getByRole('tab', { name: /Steps/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('search')).toHaveTextContent('?tab=tests')
  })

  it('still answers first: the error and the AI root cause precede the tabs', () => {
    renderBody('/runs/run-1/tests/test-1', true)
    const answer = screen.getByRole('region', { name: 'Failure and root cause' })
    expect(follows(answer, tablist())).toBe(true)
    expect(within(answer).getByTestId('ai-panel')).toBeInTheDocument()
  })

  // Issue 995: a long trace above the cause pushed the cause off a 900 px window in the ~450 px pane.
  it('leads with the error, then the root cause, and puts the stack trace after them', () => {
    renderBody('/runs/run-1/tests/test-1', true)
    const answer = screen.getByRole('region', { name: 'Failure and root cause' })
    const error = within(answer).getByText(ERROR, { selector: '[data-test-case-error]' })
    const cause = within(answer).getByTestId('ai-panel')
    const trace = within(answer).getByText('Stack trace')
    expect(follows(error, cause)).toBe(true)
    expect(follows(cause, trace)).toBe(true)
    expect([...answer.querySelectorAll('[data-answer-block]')].map((el) => el.getAttribute('data-answer-block')))
      .toEqual(['error', 'cause', 'trace'])
    // The pane's error line has no heading of its own; the full page's "Error and stack trace" is not here.
    expect(within(answer).getAllByRole('heading').map((h) => h.textContent)).toEqual(['Root cause'])
  })

  it('without a stack trace: the error still leads, and its full text is the log under the root cause', () => {
    setCase(failedCase({ execution: { status: 'FAILED', error_message: ERROR } }))
    renderBody('/runs/run-1/tests/test-1', true)
    const answer = screen.getByRole('region', { name: 'Failure and root cause' })
    const error = answer.querySelector('[data-test-case-error]') as HTMLElement
    expect(error).toHaveTextContent(ERROR)
    expect(follows(error, within(answer).getByTestId('ai-panel'))).toBe(true)
    expect(follows(within(answer).getByTestId('ai-panel'), within(answer).getByText('Error message'))).toBe(true)
  })

  it('the full page keeps the error and its trace together, before the root cause', () => {
    renderBody()
    expect([...primary().querySelectorAll('[data-answer-block]')].map((el) => el.getAttribute('data-answer-block')))
      .toEqual(['error', 'cause'])
    expect(within(primary()).getByRole('heading', { name: 'Error and stack trace' })).toBeInTheDocument()
    expect(follows(within(primary()).getByText('Stack trace'), within(primary()).getByTestId('ai-panel'))).toBe(true)
  })

  it('renders its own loading and not-found states (no page around it)', () => {
    vi.mocked(useTestCase).mockReturnValue({ data: undefined, isLoading: false } as never)
    renderBody('/runs/run-1/tests/test-1', true)
    expect(screen.getByText('Test case not found')).toBeInTheDocument()
  })
})

// Browser E2E pass (2026-10-08): "📎 Attachments available — open via Allure
// report link", and no such link exists anywhere in the app.
describe('TestCaseBody — attachments', () => {
  const notice = () => document.querySelector('[data-test-case-attachments]')

  it('points to the Steps tab when attachments are stored, and opens it', () => {
    setCase(failedCase({
      has_attachments: true,
      attachments: [{ id: 'a1', name: 'screenshot.png' }, { id: 'a2', name: 'console.log' }],
    }))
    renderBody()
    expect(notice()).toHaveTextContent('📎 2 attachments, in the Steps tab')
    expect(notice()).not.toHaveTextContent(/Allure/)
    fireEvent.click(screen.getByRole('button', { name: 'in the Steps tab' }))
    expect(screen.getByTestId('search')).toHaveTextContent('tab=steps')
  })

  it('says none were stored when the report listed attachments but none came with the result', () => {
    setCase(failedCase({ has_attachments: true }))
    renderBody()
    expect(notice()).toHaveTextContent("📎 Its report listed attachments; none were stored with this result.")
  })

  it('says nothing when there are none', () => {
    setCase(failedCase())
    renderBody()
    expect(notice()).toBeNull()
  })
})

// W12 SRCH-01: Similar failures is a fourth tab on the FULL page of a FAILED
// or BROKEN result (`?tab=similar`), mounted only while open — the page's load
// asks nothing new, and the Run page's compact pane (`run-test-pane`) is
// unchanged.
describe('TestCaseBody — Similar failures (W12)', () => {
  const tabNames = () => within(tablist()).getAllByRole('tab').map((tab) => tab.textContent)

  it.each(['FAILED', 'BROKEN'])('a %s result on the full page has the tab, and asks nothing until it opens', (status) => {
    setCase(failedCase({ status, execution: { status, error_message: ERROR, stack_trace: TRACE, step_count: 3 } }))
    renderBody()
    expect(tabNames()).toEqual(['History', 'Steps3', 'Details', 'HTTP exchanges', 'Similar failures'])
    expect(useSimilarFailures).not.toHaveBeenCalled()

    fireEvent.click(within(tablist()).getByRole('tab', { name: 'Similar failures' }))
    expect(screen.getByTestId('search')).toHaveTextContent('?tab=similar')
    expect(screen.getByRole('tabpanel')).toHaveAttribute('data-test-case-tab', 'similar')
    expect(useSimilarFailures).toHaveBeenCalledWith('test-1', true)
    const link = screen.getByRole('link', { name: 'checkout total rounds tax' })
    expect(link).toHaveAttribute('href', '/runs/run-9/tests/near-1')
    expect(screen.getByText(/Checkout · FAILED · rel 0\.82 ·/)).toBeInTheDocument()
  })

  it('?tab=similar opens it directly on a failed result', () => {
    renderBody('/runs/run-1/tests/test-1?tab=similar')
    expect(within(tablist()).getByRole('tab', { name: 'Similar failures' })).toHaveAttribute('aria-selected', 'true')
    expect(useSimilarFailures).toHaveBeenCalledWith('test-1', true)
  })

  it('a passed result has no such tab, and ?tab=similar reads as History', () => {
    setCase(failedCase({ status: 'PASSED', error_message: null, execution: { status: 'PASSED', step_count: 3 } }))
    renderBody('/runs/run-1/tests/test-1?tab=similar')
    expect(tabNames()).toEqual(['History', 'Steps3', 'Details', 'HTTP exchanges'])
    expect(within(tablist()).getByRole('tab', { name: /History/ })).toHaveAttribute('aria-selected', 'true')
    expect(useSimilarFailures).not.toHaveBeenCalled()
  })

  it('the compact pane (the Run page) has no Similar failures tab', () => {
    renderBody('/runs/run-1/tests/test-1?tab=similar', true)
    expect(tabNames()).toEqual(['History', 'Steps3', 'Details'])
    expect(useSimilarFailures).not.toHaveBeenCalled()
  })
})

// W23d AGT-14: HTTP exchanges is a tab on the FULL page of every result
// (`?tab=http`), after Details and before Similar failures, mounted only while
// open — the page's load asks nothing new, and the compact pane
// (`run-test-pane`) keeps its tab strip.
describe('TestCaseBody — HTTP exchanges (W23d)', () => {
  const tabNames = () => within(tablist()).getAllByRole('tab').map((tab) => tab.textContent)

  it('the full page has the tab and asks nothing until it opens; a click opens it and asks with enabled = true', () => {
    renderBody()
    expect(within(tablist()).getByRole('tab', { name: 'HTTP exchanges' })).toBeInTheDocument()
    expect(useHttpExchanges).not.toHaveBeenCalled()

    fireEvent.click(within(tablist()).getByRole('tab', { name: 'HTTP exchanges' }))
    expect(screen.getByTestId('search')).toHaveTextContent('?tab=http')
    expect(screen.getByRole('tabpanel')).toHaveAttribute('data-test-case-tab', 'http')
    expect(useHttpExchanges).toHaveBeenCalledWith('run-1', 'test-1', true)
    expect(screen.getByText('No HTTP exchanges were captured for this test.')).toBeInTheDocument()
  })

  it('?tab=http opens it directly, on a passed result too', () => {
    setCase(failedCase({ status: 'PASSED', error_message: null, execution: { status: 'PASSED', step_count: 3 } }))
    renderBody('/runs/run-1/tests/test-1?tab=http')
    expect(within(tablist()).getByRole('tab', { name: 'HTTP exchanges' })).toHaveAttribute('aria-selected', 'true')
    expect(useHttpExchanges).toHaveBeenCalledWith('run-1', 'test-1', true)
  })

  it('the compact pane has no HTTP exchanges tab, and ?tab=http asks nothing there', () => {
    renderBody('/runs/run-1/tests/test-1?tab=http', true)
    expect(tabNames()).toEqual(['History', 'Steps3', 'Details'])
    expect(within(tablist()).getByRole('tab', { name: /History/ })).toHaveAttribute('aria-selected', 'true')
    expect(useHttpExchanges).not.toHaveBeenCalled()
  })
})

describe("TestCaseBody — Triage evidence is for the QA engineers of the run's project", () => {
  beforeEach(() => {
    roleHere.mockReset()
    getRun.mockReset().mockResolvedValue({ id: 'run-1', project_id: 'proj-2' }) // the top bar has proj-1
    useAuthStore.setState({ user: { id: 'u1', role: 'QA_ENGINEER' } as never })
  })
  afterEach(() => useAuthStore.setState({ user: null }))
  const show = () => render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter><TestCaseBody runId="run-1" testId="test-1" /></MemoryRouter>
    </SWRConfig>,
  )
  const evidence = () => within(tablist()).queryByRole('tab', { name: 'Triage evidence' })

  it("asks for the role in the run's project, not in the one picked in the top bar", async () => {
    roleHere.mockResolvedValue({ project_id: 'proj-2', project_role: 'QA_ENGINEER' })
    show()
    await waitFor(() => expect(evidence()).not.toBeNull())
    expect(getRun).toHaveBeenCalledExactlyOnceWith('run-1')
    expect(roleHere).toHaveBeenCalledExactlyOnceWith('proj-2')
  })

  it('leaves the tab out below that role', async () => {
    roleHere.mockResolvedValue({ project_id: 'proj-2', project_role: 'TESTER' })
    show()
    await waitFor(() => expect(roleHere).toHaveBeenCalledWith('proj-2'))
    expect(evidence()).toBeNull()
  })
})
