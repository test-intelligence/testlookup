/**
 * Tests for the rewritten AIAnalysisPanel component.
 *
 * Verifies:
 * - Idle state shows "Analyse Root Cause" button
 * - Loading state shows spinner and honest messaging
 * - Error state shows retry button and resets on click
 * - Result state renders real tools_used from backend
 * - Fast-path (empty tools_used) shows classifier message
 * - Re-analyse button resets to idle state
 */
import { cleanup, render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import AIAnalysisPanel from './AIAnalysisPanel'
import type { AnalysisResult } from '@/types/ai'

// ── Mocks ────────────────────────────────────────────────────────────────────

vi.mock('@/services/aiService', () => ({
  aiService: {
    analyze: vi.fn(),
    createJiraTicket: vi.fn(),
    getAnalysis: vi.fn().mockResolvedValue(null),
  },
}))

vi.mock('@/services/aiFeedbackService', () => ({
  aiFeedbackService: {
    submitFeedback: vi.fn().mockResolvedValue({ feedback_id: 'fb-1', message: 'ok' }),
    lookupAnalysis: vi.fn().mockResolvedValue({
      analysis_id: null, failure_category: null, analyzed_at: null,
    }),
  },
}))

vi.mock('react-hot-toast', () => ({
  default: {
    error: vi.fn(),
    success: vi.fn(),
  },
}))

// A human-review result shows the review control, which reads the case's review
// state; answered here (not reviewed yet) so no request leaves the test
// (src/test/networkGuard.ts).
vi.mock('@/services/testExecutionReviewService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/testExecutionReviewService')>()
  return {
    ...actual,
    testExecutionReviewService: { get: vi.fn(async () => null), upsert: vi.fn(), clear: vi.fn() },
  }
})

const permissions = vi.hoisted(() => ({ canTriggerLlm: true }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => permissions }))

// The deployment's AI mode: whether AI stays on this deployment.
const aiMode = vi.hoisted(() => ({
  data: undefined as undefined | { analysis_mode: string; ai_offline_mode: boolean },
}))
vi.mock('@/hooks/useAIConfig', () => ({ useAIConfig: () => ({ data: aiMode.data }) }))

const MOCK_ANALYSIS = {
  test_case_id: 'tc-1',
  root_cause_summary: 'Database connection pool exhausted at test execution time.',
  failure_category: 'INFRASTRUCTURE',
  backend_error_found: true,
  pod_issue_found: false,
  is_flaky: false,
  confidence_score: 92,
  recommended_actions: ['Investigate DB connection pool', 'Check recent infra changes'],
  evidence_references: [
    { source: 'splunk', reference_id: 'log-1', excerpt: 'ConnectionTimeoutException' },
  ],
  tools_used: ['fetch_allure_stacktrace', 'query_splunk_logs'],
  role_actions: {
    qa: 'Re-run the test in isolation and capture the full stack trace.',
    developer: 'Review connection pool config and recent code changes to DB layer.',
    sre: 'Check pod resource limits and recent deployment events.',
    release_manager: 'Hold release until infrastructure team confirms pool fix is deployed.',
  },
  confidence_why: {
    evidence_count: 1,
    data_sources: ['splunk'],
    is_llm_inference: true,
    investigation_depth: 'standard',
  },
  llm_provider: 'ollama',
  llm_model: 'qwen2.5:7b',
  requires_human_review: false,
}

const DEFAULT_PROPS = {
  testCaseId: 'tc-1',
  testName: 'testPaymentGatewayTimeout',
  runId: 'run-1',
}

// ── Tests ────────────────────────────────────────────────────────────────────

describe('AIAnalysisPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    permissions.canTriggerLlm = true
    aiMode.data = undefined
  })

  // Owner review 2026-10-10: the idle panel said "Powered by Ollama (local) --
  // no data leaves your network" from a build-time default, also on a
  // deployment that sends the failure to a cloud model.
  it('claims nothing leaves the network only when AI is offline', async () => {
    aiMode.data = { analysis_mode: 'llm', ai_offline_mode: true }
    render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
    expect(await screen.findByText(/no data leaves your network/)).toBeInTheDocument()
  })

  it('says the failure goes to the configured provider when AI is online', async () => {
    aiMode.data = { analysis_mode: 'llm', ai_offline_mode: false }
    render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
    expect(await screen.findByText(/the failure details are sent to it/)).toBeInTheDocument()
    expect(screen.queryByText(/no data leaves your network/)).toBeNull()
    expect(screen.queryByText(/Ollama/)).toBeNull()
  })

  it('makes no claim either way before the mode is known', async () => {
    render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
    expect(await screen.findByText(/Explains this failure/)).toBeInTheDocument()
    expect(screen.queryByText(/no data leaves your network/)).toBeNull()
  })

  it('a tester or viewer: told who it is for, and the QA-engineer-only analysis never asked for', async () => {
    // The read answered them 403 and toasted "Requires at least QA_ENGINEER
    // role" on every failed test they opened (browser E2E pass).
    permissions.canTriggerLlm = false
    const { aiService } = await import('@/services/aiService')
    render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
    expect(screen.getByText('Root cause analysis is available to QA engineers and above.')).toBeInTheDocument()
    // Issue 960: every member may read the short version, so say where it is.
    expect(document.querySelector('[data-ai-panel-restricted]')).toHaveTextContent('The History tab has a short version for each run.')
    expect(screen.queryByRole('button', { name: /Analyse Root Cause/i })).toBeNull()
    expect(aiService.getAnalysis).not.toHaveBeenCalled()
  })

  async function renderResolvedResult(analysis: Partial<AnalysisResult> = {}) {
    const { aiService } = await import('@/services/aiService')
    ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue({
      ...MOCK_ANALYSIS,
      ...analysis,
    })
    render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
    fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
    await waitFor(() => expect(screen.getByText(/%/)).toBeInTheDocument())
  }

  // Issue 995: the method ("Confidence + Why") and the Investigation Trail are inside the closed
  // "How this was worked out" section. The tests that read them open it first.
  async function renderOpened(analysis: Partial<AnalysisResult> = {}) {
    await renderResolvedResult(analysis)
    fireEvent.click(screen.getByRole('button', { name: 'How this was worked out' }))
  }

  describe('idle state', () => {
    it('shows Analyse Root Cause button', async () => {
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      expect(await screen.findByRole('button', { name: /Analyse Root Cause/i })).toBeInTheDocument()
    })

    it('shows the Root Cause Analysis heading, with no "AI" (D-13: the default engine is rules)', async () => {
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      expect(await screen.findByText('Root Cause Analysis')).toBeInTheDocument()
      expect(screen.queryByText(/\bAI\b/)).toBeNull()
    })
  })

  describe('loading state', () => {
    it('shows Investigating message and honest tool disclosure', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockImplementation(
        () => new Promise(() => {}), // never resolves
      )
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))

      await waitFor(() => {
        expect(screen.getByText(/Investigating/i)).toBeInTheDocument()
      })
      // D-13: the loading line named "the ReAct agent" whatever engine was set.
      expect(screen.getByText(/The checks it ran will be shown when it finishes/i)).toBeInTheDocument()
      expect(screen.queryByText(/ReAct/)).toBeNull()
    })
  })

  describe('error state', () => {
    it('shows Analysis Failed heading when backend throws', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockRejectedValue(
        new Error('LLM unavailable'),
      )
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))

      await waitFor(() => {
        expect(screen.getByText(/Analysis Failed/i)).toBeInTheDocument()
      })
      expect(screen.getByRole('button', { name: /Try Again/i })).toBeInTheDocument()
    })

    it('D-13: in Rules mode the error names no model and no Ollama', async () => {
      aiMode.data = { analysis_mode: 'rules', ai_offline_mode: true }
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('boom'))
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      expect(await screen.findByText(/check the server logs/i)).toBeInTheDocument()
      expect(screen.queryByText(/Ollama|LLM|language model|AI agent/)).toBeNull()
    })

    it('D-13: in LLM mode the error points at the configured model', async () => {
      aiMode.data = { analysis_mode: 'llm', ai_offline_mode: true }
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('boom'))
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      expect(await screen.findByText(/configured language model is running/i)).toBeInTheDocument()
      expect(screen.queryByText(/Ollama/)).toBeNull()
    })

    it('Try Again button returns to idle state', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockRejectedValue(new Error('fail'))
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))

      await waitFor(() => screen.getByRole('button', { name: /Try Again/i }))
      fireEvent.click(screen.getByRole('button', { name: /Try Again/i }))

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Analyse Root Cause/i })).toBeInTheDocument()
      })
    })
  })

  describe('result state', () => {
    it('renders confidence score', async () => {
      await renderResolvedResult()
      expect(screen.getByText('92%')).toBeInTheDocument()
    })

    it('renders failure category text', async () => {
      await renderResolvedResult()
      expect(screen.getByText('INFRASTRUCTURE')).toBeInTheDocument()
    })

    it('renders root cause summary', async () => {
      await renderResolvedResult()
      expect(
        screen.getByText('Database connection pool exhausted at test execution time.'),
      ).toBeInTheDocument()
    })

    it('renders actual investigation steps from tools_used', async () => {
      await renderOpened()
      // TOOL_LABELS['fetch_allure_stacktrace'] = 'Fetched stack trace'
      expect(screen.getByText('Fetched stack trace')).toBeInTheDocument()
      // TOOL_LABELS['query_splunk_logs'] = 'Queried Splunk logs'
      expect(screen.getByText('Queried Splunk logs')).toBeInTheDocument()
    })

    it('labels the memory recall step like the other tools, not with its raw name', async () => {
      await renderOpened({ tools_used: ['recall_similar_failures'] })
      expect(screen.getByText('Recalled similar failures')).toBeInTheDocument()
      expect(screen.queryByText('recall similar failures')).not.toBeInTheDocument()
    })

    it('shows fast-path message when tools_used is empty', async () => {
      await renderOpened({
        tools_used: [],
        confidence_why: { evidence_count: 0, data_sources: [], is_llm_inference: false, investigation_depth: 'fast_path' },
      })
      expect(screen.getAllByText(/Fast-path classifier/i).length).toBeGreaterThan(0)
      expect(screen.getByText(/Deterministic path/i)).toBeInTheDocument()
    })

    it('shows recommended actions', async () => {
      await renderResolvedResult()
      expect(screen.getByText('Investigate DB connection pool')).toBeInTheDocument()
    })

    // D-157: this test used to pin the bug ("Re-analyse button resets to idle state"): the click only
    // cleared the result and the user had to press "Analyse Root Cause" as well.
    it('D-157: Analyse again (it read Re-analyse until issue 991) on a stored analysis sends the analysis request in one click', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.getAnalysis as ReturnType<typeof vi.fn>).mockResolvedValueOnce(MOCK_ANALYSIS)
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockImplementation(() => new Promise(() => {}))
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: 'Analyse again' }))
      expect(aiService.analyze).toHaveBeenCalledTimes(1)
      expect(aiService.analyze).toHaveBeenCalledWith(expect.objectContaining({ test_case_id: 'tc-1' }))
      expect(await screen.findByText(/Investigating/i)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /Analyse Root Cause/i })).toBeNull()
    })

    it('Create Jira Defect button is disabled when requires_human_review is true', async () => {
      await renderResolvedResult({ requires_human_review: true })
      const jiraButton = screen.getByRole('button', { name: /Create Jira Defect/i })
      expect(jiraButton).toBeDisabled()
    })

    it('Create Jira Defect button is disabled when no project key provided', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue(MOCK_ANALYSIS)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)  // no projectKey prop
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))

      await waitFor(() => screen.getByText('92%'))
      const jiraButton = screen.getByRole('button', { name: /Create Jira Defect/i })
      expect(jiraButton).toBeDisabled()
    })
  })

  describe('ConfidencePanel', () => {
    it('shows "Confidence + Why" heading', async () => {
      await renderOpened()
      expect(screen.getByText('Confidence + Why')).toBeInTheDocument()
    })

    it('the chip reads "Confidence: high" for 92%, in the one wording (issue 992)', async () => {
      await renderOpened()
      expect(screen.getByText('Confidence: high')).toBeInTheDocument()
      cleanup()
      await renderOpened({ confidence_score: 65 })
      expect(screen.getByText('Confidence: medium')).toBeInTheDocument()
    })

    it('shows Investigation Trail heading', async () => {
      await renderOpened()
      expect(screen.getByText('Investigation Trail')).toBeInTheDocument()
    })

    it('sizes the trail steps from the panel, not the screen, and keeps each label inside its box', async () => {
      await renderOpened()
      const steps = screen.getByTestId('investigation-trail-steps')
      // xl:grid-cols-4 made four ~70 px columns in the run page's ~450 px test pane at 1280.
      expect(steps.className).toContain('grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]')
      expect(steps.className).not.toMatch(/\b(sm|md|lg|xl|2xl):grid-cols-/)
      const boxes = [...steps.querySelectorAll<HTMLElement>('[data-trail-step]')]
      expect(boxes.map((box) => box.textContent)).toEqual(['Fetched stack trace', 'Queried Splunk logs', '1 evidence item', 'AI summary generated'])
      for (const box of boxes) {
        expect(box.className).toContain('min-w-0')
        expect(box.querySelector('p')?.className).toContain('[overflow-wrap:anywhere]')
      }
    })

    it('counts the trail evidence in the plural for anything but one', async () => {
      await renderOpened({ confidence_why: { ...MOCK_ANALYSIS.confidence_why, investigation_depth: 'standard', evidence_count: 3 } })
      expect(screen.getAllByText('3 evidence items')).toHaveLength(3)
    })

    it('shows Standard investigation label for standard depth', async () => {
      await renderOpened()
      expect(screen.getByText('Standard investigation')).toBeInTheDocument()
    })

    it('shows Fast-path classifier label when investigation_depth is fast_path', async () => {
      await renderOpened({
        tools_used: [],
        confidence_why: { evidence_count: 0, data_sources: [], is_llm_inference: false, investigation_depth: 'fast_path' },
      })
      expect(screen.getAllByText('Fast-path classifier').length).toBeGreaterThan(0)
    })

    it('shows Deep investigation label for deep depth', async () => {
      await renderOpened({
        confidence_why: { ...MOCK_ANALYSIS.confidence_why, investigation_depth: 'deep' },
      })
      expect(screen.getByText('Deep investigation')).toBeInTheDocument()
    })

    it('shows LLM inference label when is_llm_inference is true', async () => {
      await renderOpened()
      expect(screen.getByText(/LLM inference used/i)).toBeInTheDocument()
    })

    it('shows Deterministic label when is_llm_inference is false', async () => {
      await renderOpened({
        tools_used: [],
        confidence_why: { evidence_count: 0, data_sources: [], is_llm_inference: false, investigation_depth: 'fast_path' },
      })
      expect(screen.getByText(/Deterministic path/i)).toBeInTheDocument()
    })

    it('shows evidence count badge', async () => {
      await renderOpened()
      // This badge, the trail's evidence step and the trail's chip: all three in the singular.
      expect(screen.getAllByText('1 evidence item')).toHaveLength(3)
      expect(screen.queryByText('1 evidence items')).not.toBeInTheDocument()
    })

    it('shows data source badge for splunk', async () => {
      await renderOpened()
      expect(screen.getByText('Splunk')).toBeInTheDocument()
    })

    it('shows "No evidence gathered" when evidence_count is 0 and no data_sources', async () => {
      await renderOpened({
        tools_used: [],
        confidence_why: { evidence_count: 0, data_sources: [], is_llm_inference: false, investigation_depth: 'fast_path' },
      })
      expect(screen.getByText('No evidence gathered')).toBeInTheDocument()
    })

    it('shows high-confidence explanation for score >= 80', async () => {
      await renderOpened()
      // US-15.1 copy audit: this used to read "the root cause is
      // well-supported", asserting the cause was known.
      expect(screen.getByText(/High confidence.*suggestion is well-supported/i)).toBeInTheDocument()
      expect(screen.queryByText(/root cause is well-supported/i)).not.toBeInTheDocument()
    })

    it('shows medium-confidence explanation for score between 60 and 79', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue({
        ...MOCK_ANALYSIS,
        confidence_score: 65,
      })
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      await waitFor(() => expect(screen.getByText('65%')).toBeInTheDocument())
      fireEvent.click(screen.getByRole('button', { name: 'How this was worked out' }))
      expect(screen.getByText(/Medium confidence.*some evidence gathered/i)).toBeInTheDocument()
    })

    it('shows low-confidence explanation for score < 60', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue({
        ...MOCK_ANALYSIS,
        confidence_score: 40,
      })
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      await waitFor(() => expect(screen.getByText('40%')).toBeInTheDocument())
      fireEvent.click(screen.getByRole('button', { name: 'How this was worked out' }))
      expect(screen.getByText(/Low confidence.*insufficient telemetry/i)).toBeInTheDocument()
    })

    it('derives confidence_why from tools_used when field is absent', async () => {
      const { role_actions: _ra, confidence_why: _cw, ...withoutConfidenceWhy } = MOCK_ANALYSIS
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue(withoutConfidenceWhy)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      await waitFor(() => expect(screen.getByText('92%')).toBeInTheDocument())
      fireEvent.click(screen.getByRole('button', { name: 'How this was worked out' }))
      // Should still render — no crash, confidence score visible
      expect(screen.getByText('Confidence + Why')).toBeInTheDocument()
    })
  })

  // ── US-15.1 shared trust chrome ────────────────────────────────────────
  describe('AI trust chrome', () => {
    it('renders the AI-suggested badge and hedged root-cause heading', async () => {
      await renderResolvedResult()
      expect(screen.getByTestId('ai-suggested-badge')).toBeInTheDocument()
      expect(screen.getByText('Suggested root cause')).toBeInTheDocument()
      expect(screen.queryByText('Root Cause Summary')).not.toBeInTheDocument()
    })

    it('renders exactly one confidence figure, with its basis chip', async () => {
      await renderResolvedResult()
      expect(screen.getAllByText('92%')).toHaveLength(1)
      expect(screen.getByTestId('ai-basis-chip')).toHaveTextContent('estimated')
    })

    it('renders the routing provenance from llm_provider / llm_model', async () => {
      await renderResolvedResult()
      // Issue 998: the provider by its product name.
      expect(screen.getByTestId('ai-provenance')).toHaveTextContent('Ollama · qwen2.5:7b')
    })

    it('shows the fallback notice when the backend reports one', async () => {
      await renderResolvedResult({
        provenance: {
          mode_used: 'rules',
          mode_requested: 'llm',
          fallback_from: 'llm',
          fallback_reason: 'Ollama was unreachable.',
        },
      })
      expect(screen.getByTestId('ai-fallback-notice')).toHaveTextContent(
        /The LLM \(AI Agent\) engine was unavailable.*the Rules-Based engine/,
      )
    })

    it('degrades silently when no provenance block is present', async () => {
      const { llm_provider: _p, llm_model: _m, ...withoutProvenance } = MOCK_ANALYSIS
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue(withoutProvenance)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      await waitFor(() => expect(screen.getByText('92%')).toBeInTheDocument())
      expect(screen.queryByTestId('ai-provenance')).not.toBeInTheDocument()
      expect(screen.queryByTestId('ai-fallback-notice')).not.toBeInTheDocument()
    })

    it('renders the low-confidence state when the backend flags it', async () => {
      await renderResolvedResult({ low_confidence: true })
      expect(screen.getByTestId('ai-low-confidence')).toBeInTheDocument()
    })

    it('omits confirm/correct when the response carries no analysis_id', async () => {
      await renderResolvedResult()
      expect(screen.queryByTestId('ai-feedback-actions')).not.toBeInTheDocument()
    })

    it('submits confirm feedback through aiFeedbackService when an id exists', async () => {
      const { aiFeedbackService } = await import('@/services/aiFeedbackService')
      await renderResolvedResult({ analysis_id: 'an-42' })
      fireEvent.click(screen.getByRole('button', { name: /Confirm/i }))
      await waitFor(() =>
        expect(aiFeedbackService.submitFeedback).toHaveBeenCalledWith('an-42', {
          rating: 'correct',
        }),
      )
    })

    it('opens the shared correction form from the Correct button, in the panel (W27a: no longer a modal)', async () => {
      await renderResolvedResult({ analysis_id: 'an-42' })
      fireEvent.click(screen.getByRole('button', { name: /Correct/i }))
      expect(await screen.findByRole('region', { name: /Correct classification/i })).toBeInTheDocument()
    })

    it('D-06: a saved correction re-reads the stored analysis and the card shows it without reopening', async () => {
      const { aiService } = await import('@/services/aiService')
      const flaky = {
        ...MOCK_ANALYSIS,
        analysis_id: 'an-42',
        failure_category: 'FLAKY',
        is_flaky: true,
        recommended_actions: ['Quarantine test until fixed'],
      }
      const corrected = {
        ...flaky,
        failure_category: 'PRODUCT_BUG',
        is_flaky: false,
        confidence_score: 95,
        recommended_actions: ['File a product defect'],
        confidence_why: { ...MOCK_ANALYSIS.confidence_why, confidence_basis: 'human_corrected' as const },
        provenance: { mode_used: 'human_corrected' },
      }
      const getAnalysis = aiService.getAnalysis as ReturnType<typeof vi.fn>
      getAnalysis.mockResolvedValueOnce(flaky).mockResolvedValueOnce(corrected)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      expect(await screen.findByText(/High Flakiness/)).toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: /^Correct$/i }))
      fireEvent.click(await screen.findByRole('radio', { name: /Product Bug/i }))
      fireEvent.click(screen.getByRole('button', { name: /Record correction/i }))

      expect(await screen.findByText('PRODUCT BUG')).toBeInTheDocument()
      expect(screen.queryByText(/High Flakiness/)).not.toBeInTheDocument()
      expect(screen.queryByText('Quarantine test until fixed')).not.toBeInTheDocument()
      expect(screen.getByTestId('ai-provenance')).toHaveTextContent('Produced by Human review')
      expect(screen.getByTestId('ai-basis-chip')).toHaveTextContent('human-corrected')
      expect(getAnalysis).toHaveBeenCalledTimes(2)
      expect(screen.queryByRole('region', { name: /Correct classification/i })).not.toBeInTheDocument()
    })

    it('S-A-1: the header prints no "unknown · unknown" when the read has no provider or model', async () => {
      await renderResolvedResult({
        llm_provider: 'unknown',
        llm_model: 'unknown',
        provenance: { mode_used: null, mode_requested: 'auto', fallback_reason: 'llm_error' },
      })
      expect(screen.queryByText(/unknown/)).not.toBeInTheDocument()
      expect(screen.getByTestId('ai-provenance')).toHaveTextContent('No engine answered')
    })

    it('D-13: a rules result reads "Triage result" with no "AI Triage", no "AI-suggested", no "unknown · unknown"', async () => {
      await renderResolvedResult({
        llm_provider: 'unknown',
        llm_model: 'unknown',
        tools_used: [],
        confidence_why: { evidence_count: 0, data_sources: [], is_llm_inference: false, investigation_depth: 'fast_path' },
        provenance: { mode_used: 'rules' },
      })
      expect(screen.getByText('Triage result')).toBeInTheDocument()
      expect(screen.queryByText(/AI Triage/)).toBeNull()
      expect(screen.queryByText(/unknown · unknown/)).toBeNull()
      expect(screen.queryByText(/unknown/)).toBeNull()
      expect(screen.getByTestId('ai-suggested-badge')).toHaveTextContent('Rule-based suggestion')
      expect(screen.getByTestId('ai-suggested-badge')).not.toHaveTextContent(/\bAI\b/)
      expect(screen.getByRole('region', { name: 'Rule-based suggestion' })).toBeInTheDocument()
      // The subtitle under the title names the engine; no provider / model for a rules answer.
      expect(screen.getByText('Triage result').nextElementSibling).toHaveTextContent(/^Produced by Rules-Based$/)
    })

    it('D-13: an LLM result names the engine and the model under the title and keeps "AI-suggested"', async () => {
      await renderResolvedResult({ provenance: { mode_used: 'llm' } })
      expect(screen.getByText('Triage result')).toBeInTheDocument()
      expect(screen.getByText('Triage result').nextElementSibling).toHaveTextContent(/^Produced by LLM \(AI Agent\) · Ollama · qwen2\.5:7b$/)
      expect(screen.getByTestId('ai-suggested-badge')).toHaveTextContent('AI-suggested')
    })

    it('D-13: the review control says a person confirmed the result, not "the AI verdict"', async () => {
      await renderResolvedResult({ requires_human_review: true })
      fireEvent.click(await screen.findByRole('button', { name: /Pending Human Review/i }))
      expect(screen.getByText('A person confirmed this result.')).toBeInTheDocument()
      expect(screen.queryByText(/AI verdict/)).toBeNull()
    })

    it('renders evidence through the chrome', async () => {
      await renderResolvedResult()
      expect(screen.getByTestId('ai-evidence')).toHaveTextContent('ConnectionTimeoutException')
    })
  })

  describe('RoleActionsPanel', () => {
    it('shows Role-Aware Actions heading when role actions are present', async () => {
      await renderResolvedResult()
      expect(screen.getByText('Role-Aware Actions')).toBeInTheDocument()
    })

    it('renders QA Engineer role card', async () => {
      await renderResolvedResult()
      expect(screen.getAllByText('QA')).toHaveLength(2)
      expect(screen.getByText('Re-run the test in isolation and capture the full stack trace.')).toBeInTheDocument()
    })

    it('renders Developer role card', async () => {
      await renderResolvedResult()
      expect(screen.getAllByText('Developer')).toHaveLength(2)
      expect(screen.getByText('Review connection pool config and recent code changes to DB layer.')).toBeInTheDocument()
    })

    it('renders SRE / Platform role card', async () => {
      await renderResolvedResult()
      expect(screen.getAllByText('SRE')).toHaveLength(2)
      expect(screen.getByText('Check pod resource limits and recent deployment events.')).toBeInTheDocument()
    })

    it('renders Release Manager role card', async () => {
      await renderResolvedResult()
      expect(screen.getAllByText('Release Manager')).toHaveLength(2)
      expect(screen.getByText('Hold release until infrastructure team confirms pool fix is deployed.')).toBeInTheDocument()
    })

    it('does not render Role-Aware Actions when all role actions are empty', async () => {
      await renderResolvedResult({
        role_actions: { qa: '', developer: '', sre: '', release_manager: '' },
      })
      expect(screen.queryByText('Role-Aware Actions')).not.toBeInTheDocument()
    })

    it('omits a role card when that role action is empty', async () => {
      await renderResolvedResult({
        role_actions: {
          qa: 'Re-run the test.',
          developer: '',
          sre: '',
          release_manager: '',
        },
      })
      expect(screen.getByText('Role-Aware Actions')).toBeInTheDocument()
      expect(screen.getAllByText('QA')).toHaveLength(2)
      expect(screen.queryAllByText('Developer')).toHaveLength(0)
      expect(screen.queryAllByText('SRE')).toHaveLength(0)
      expect(screen.queryAllByText('Release Manager')).toHaveLength(0)
    })

    it('does not render Role-Aware Actions when role_actions is absent', async () => {
      const { role_actions: _ra, ...withoutRoleActions } = MOCK_ANALYSIS
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue(withoutRoleActions)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      await waitFor(() => expect(screen.getByText('92%')).toBeInTheDocument())
      expect(screen.queryByText('Role-Aware Actions')).not.toBeInTheDocument()
    })
  })
  // Issue 995: the pane leads with the cause, one confidence figure and the next action; how the
  // result was reached (the method, the trail, the host's step-flip report) is one closed section.
  describe('the answer first, the working collapsed (issue 995)', () => {
    const follows = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    const section = () => screen.getByRole('button', { name: 'How this was worked out' })

    it('the cause, the one confidence figure and the next action come before the collapsed section', async () => {
      await renderResolvedResult()
      const figure = screen.getByTestId('ai-confidence')
      const cause = screen.getByText('Database connection pool exhausted at test execution time.')
      const next = screen.getByTestId('next-action')
      expect(next).toHaveTextContent('Next action')
      expect(next).toHaveTextContent('Investigate DB connection pool')
      expect(follows(figure, cause)).toBe(true)
      expect(follows(cause, next)).toBe(true)
      expect(follows(next, section())).toBe(true)
      // What follows the section: the per-role actions, the other actions, the evidence.
      expect(follows(section(), screen.getByText('Role-Aware Actions'))).toBe(true)
      expect(follows(section(), screen.getByTestId('other-actions'))).toBe(true)
      expect(follows(section(), screen.getByTestId('ai-evidence'))).toBe(true)
    })

    it('is closed at first, so one confidence statement is on screen; a click opens the method, the trail and the step-flip report', async () => {
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue(MOCK_ANALYSIS)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} stepFlakiness={<p>step 3 flips</p>} />)
      fireEvent.click(await screen.findByRole('button', { name: /Analyse Root Cause/i }))
      await waitFor(() => expect(screen.getByText('92%')).toBeInTheDocument())

      expect(section()).toHaveAttribute('aria-expanded', 'false')
      expect(screen.getAllByTestId('ai-confidence')).toHaveLength(1)
      expect(screen.queryByText('Confidence + Why')).toBeNull()
      expect(screen.queryByText(/High confidence/)).toBeNull()
      expect(screen.queryByText('Investigation Trail')).toBeNull()
      expect(screen.queryByText('step 3 flips')).toBeNull()

      fireEvent.click(section())
      expect(section()).toHaveAttribute('aria-expanded', 'true')
      const inside = within(screen.getByTestId('how-worked-out'))
      expect(inside.getByText('Confidence + Why')).toBeInTheDocument()
      expect(inside.getByText('Standard investigation')).toBeInTheDocument()
      expect(inside.getByText('Investigation Trail')).toBeInTheDocument()
      expect(inside.getByText('Cross-run step flakiness')).toBeInTheDocument()
      expect(inside.getByText('step 3 flips')).toBeInTheDocument()
      // Still one figure: the opened method says the level in words.
      expect(screen.getAllByText('92%')).toHaveLength(1)

      fireEvent.click(section())
      expect(screen.queryByText('Investigation Trail')).toBeNull()
    })

    it('without a step-flip report from the host the section holds the method and the trail only', async () => {
      await renderOpened()
      expect(screen.queryByText('Cross-run step flakiness')).toBeNull()
      expect(screen.getByText('Investigation Trail')).toBeInTheDocument()
    })

    it('the next action is the first recommended action, and the list below holds the others only', async () => {
      await renderResolvedResult()
      const others = screen.getByTestId('other-actions')
      expect(others).toHaveTextContent('Other recommended actions')
      expect(within(others).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Check recent infra changes'])
      expect(screen.getAllByText('Investigate DB connection pool')).toHaveLength(1)
    })

    it('one recommended action: it is the next action and there is no list of others', async () => {
      await renderResolvedResult({ recommended_actions: ['Guard the pool size'] })
      expect(screen.getByTestId('next-action')).toHaveTextContent('Guard the pool size')
      expect(screen.queryByTestId('other-actions')).toBeNull()
    })

    it('no recommended action: the next action is the first role action; none at all shows no block', async () => {
      await renderResolvedResult({ recommended_actions: [], role_actions: { qa: '', developer: 'Review the pool config.', sre: 'Check limits.', release_manager: '' } })
      expect(screen.getByTestId('next-action')).toHaveTextContent('Review the pool config.')
      cleanup()
      await renderResolvedResult({ recommended_actions: [], role_actions: { qa: '', developer: '', sre: '', release_manager: '' } })
      expect(screen.queryByTestId('next-action')).toBeNull()
      expect(section()).toBeInTheDocument()
    })

    it('tells the host when the section is on screen: not before an analysis, yes with one, not while the card is folded', async () => {
      const onExplained = vi.fn()
      const { aiService } = await import('@/services/aiService')
      ;(aiService.analyze as ReturnType<typeof vi.fn>).mockResolvedValue(MOCK_ANALYSIS)
      render(<AIAnalysisPanel {...DEFAULT_PROPS} onExplained={onExplained} />)
      const analyse = await screen.findByRole('button', { name: /Analyse Root Cause/i })
      expect(onExplained).toHaveBeenLastCalledWith(false)
      expect(onExplained).not.toHaveBeenCalledWith(true)
      fireEvent.click(analyse)
      await waitFor(() => expect(screen.getByText('92%')).toBeInTheDocument())
      expect(onExplained).toHaveBeenLastCalledWith(true)
      // The card's own fold (the chevron beside "Triage result") takes the section off the screen.
      fireEvent.click(document.querySelector('button.btn-ghost') as HTMLElement)
      expect(screen.queryByRole('button', { name: 'How this was worked out' })).toBeNull()
      expect(onExplained).toHaveBeenLastCalledWith(false)
    })
  })
})
