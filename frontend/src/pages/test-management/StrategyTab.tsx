import { Suspense, lazy, useEffect, useRef, useState } from 'react'
import { BarChart2, CheckCircle2, ChevronRight, ChevronUp, Clock, Download, FileText, History, Sparkles } from 'lucide-react'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import SignatureList from '@/components/testManagement/SignatureList'
import { useSigning } from '@/components/testManagement/useSigning'
import { usePermissions } from '@/hooks/usePermissions'
import { useStrategies } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestStrategy } from '@/types/test-management'
import type { AiTaskEnd, FollowAiTask } from './aiTasks'
import { PRIORITY_COLORS, fmtDate } from './format'
import StrategyApproveForm from './StrategyApproveForm'
import { approvalLine } from './strategyHistoryModel'
import { ModalWrap, StatusPill } from './tmUi'

// Read only when History is opened (TM-3 V2).
const StrategyHistoryPanel = lazy(() => import('./StrategyHistoryPanel'))

// ─── Tab: Strategy (under More ▾ since UX redesign P4) ───────────────────────
//
// Generate Strategy opens in the page (W27b PAN-05), under the tab's header
// row, through `ModalWrap`'s in-page section.

export const STRATEGY_STALE = 'This strategy changed since you opened it. It has been reloaded: check it, then set the status again.'
const GENERATION_FAILED = 'Strategy generation failed'
const GENERATION_UNKNOWN = 'No answer about the new strategy yet. Check this tab again later.'

interface GenerateStrategyModalProps { projectId: string; onStarted: (taskId: string) => void; onClose: () => void }

function GenerateStrategyModal({ projectId, onStarted, onClose }: GenerateStrategyModalProps) {
  const [context, setContext] = useState('')
  const [strategyName, setStrategyName] = useState('')
  const [loading, setLoading] = useState(false)
  // The context field takes focus when the form opens, as it did in the modal
  // (its autoFocus). The in-page section moves focus to its FIRST field (the
  // optional name) when it mounts, and again when React StrictMode re-runs its
  // effects; this runs after that.
  const contextRef = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    contextRef.current?.focus()
  }, [])

  const handleGenerate = async () => {
    if (!context.trim()) { toast.error('Project context is required'); return }
    setLoading(true)
    try {
      const { task_id } = await testManagementService.aiGenerateStrategyAsync({
        project_id: projectId,
        project_context: context.trim(),
        strategy_name: strategyName || undefined,
      })
      toast.success(
        'Strategy is being generated in the background and will appear in the list shortly.',
        { duration: 7000 }
      )
      onStarted(task_id)
      onClose()
    } catch {
      toast.error(GENERATION_FAILED)
      setLoading(false)
    }
  }

  return (
    <ModalWrap onClose={onClose} title="Generate Test Strategy with AI">
      <div className="space-y-4">
        <div>
          <label htmlFor="tm-field-16" className="block text-xs text-[var(--color-text-muted)] mb-1">Strategy Name (optional)</label>
          <input id="tm-field-16" className="input w-full" value={strategyName} onChange={e => setStrategyName(e.target.value)} placeholder="e.g. v2.0 Release Strategy" />
        </div>
        <div>
          <label htmlFor="tm-field-17" className="block text-xs text-[var(--color-text-muted)] mb-1">Project Context *</label>
          <textarea id="tm-field-17"
            ref={contextRef}
            className="input w-full h-40 resize-none"
            value={context}
            onChange={e => setContext(e.target.value)}
            placeholder="Describe your project: technology stack, team size, release cadence, key features, compliance requirements, known risks, etc. The more context, the better the strategy."
            disabled={loading}
            autoFocus
          />
        </div>
        <div className="bg-[var(--color-bg-secondary)]/80 rounded-lg px-3 py-2 flex items-start gap-2 text-xs text-[var(--color-text-muted)]">
          <Clock className="h-3.5 w-3.5 mt-0.5 flex-shrink-0 text-[var(--color-text-muted)]" />
          <span>Covers objectives, scope, test types, risk assessment, entry/exit criteria, environments, and automation approach. Runs in the background — typically 1–2 minutes.</span>
        </div>
        <div className="flex justify-end gap-3 pt-2 border-t border-[var(--color-border)]">
          <button onClick={onClose} disabled={loading} className="btn-secondary">Cancel</button>
          <button onClick={handleGenerate} disabled={loading || !context.trim()} className="btn-primary flex items-center gap-2">
            {loading ? <LoadingSpinner size="sm" /> : <Sparkles className="h-4 w-4" />}
            {loading ? 'Submitting…' : 'Generate & Save'}
          </button>
        </div>
      </div>
    </ModalWrap>
  )
}

interface StrategyTabProps {
  projectId: string | null
  /** The page's: a generation is followed on every tab, until the page is left. */
  followAiTask: FollowAiTask
}

// Hoisted to module scope (was defined inside StrategyTab) so it isn't a
// component re-created every render — react-hooks/static-components. The
// accordion open-state is passed in rather than closed over.
function AccordionSection({
  id, title, expandedSection, setExpandedSection, children,
}: {
  id: string
  title: string
  expandedSection: string | null
  setExpandedSection: (v: string | null) => void
  children: React.ReactNode
}) {
  return (
    <div className="border border-[var(--color-border)] rounded-lg overflow-hidden">
      <button
        className="w-full flex items-center justify-between p-4 text-left hover:bg-[var(--color-bg-hover)]/50 transition-colors"
        onClick={() => setExpandedSection(expandedSection === id ? null : id)}
      >
        <span className="text-sm font-medium text-[var(--color-text)]">{title}</span>
        {expandedSection === id
          ? <ChevronUp className="h-4 w-4 text-[var(--color-text-muted)]" />
          : <ChevronRight className="h-4 w-4 text-[var(--color-text-muted)]" />
        }
      </button>
      {expandedSection === id && (
        <div className="p-4 border-t border-[var(--color-border)] bg-[var(--color-bg-secondary)]/40">
          {children}
        </div>
      )}
    </div>
  )
}

/** The strategy's own text, one section per part that has any. */
function StrategySections({ strategy, expandedSection, setExpandedSection }: {
  strategy: TestStrategy
  expandedSection: string | null
  setExpandedSection: (v: string | null) => void
}) {
  return (
    <>
      {strategy.objective && (
        <AccordionSection id="objective" title="Objective" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          <p className="text-sm text-[var(--color-text-secondary)] whitespace-pre-wrap">{strategy.objective}</p>
        </AccordionSection>
      )}
      {(strategy.scope || strategy.out_of_scope) && (
        <AccordionSection id="scope" title="Scope" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          {strategy.scope && (
            <div className="mb-3">
              <p className="text-xs text-[var(--color-text-muted)] uppercase tracking-wider mb-1">In Scope</p>
              <p className="text-sm text-[var(--color-text-secondary)] whitespace-pre-wrap">{strategy.scope}</p>
            </div>
          )}
          {strategy.out_of_scope && (
            <div>
              <p className="text-xs text-[var(--color-text-muted)] uppercase tracking-wider mb-1">Out of Scope</p>
              <p className="text-sm text-[var(--color-text-secondary)] whitespace-pre-wrap">{strategy.out_of_scope}</p>
            </div>
          )}
        </AccordionSection>
      )}
      {strategy.test_types && strategy.test_types.length > 0 && (
        <AccordionSection id="test_types" title="Test Types" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr>
                  <th className="th text-left">Type</th>
                  <th className="th text-left">Priority</th>
                  <th className="th text-left">Tools</th>
                  <th className="th text-right">Coverage Target</th>
                </tr>
              </thead>
              <tbody>
                {strategy.test_types.map((tt, i) => (
                  <tr key={i} className="table-row">
                    <td className="td font-medium text-[var(--color-text)] capitalize">{tt.type}</td>
                    <td className="td"><StatusPill status={tt.priority} map={PRIORITY_COLORS} /></td>
                    <td className="td text-[var(--color-text-muted)]">{tt.tools.join(', ')}</td>
                    <td className="td text-right tabular-nums text-[var(--color-text)]">{tt.coverage_target_pct}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </AccordionSection>
      )}
      {strategy.risk_assessment && strategy.risk_assessment.length > 0 && (
        <AccordionSection id="risks" title="Risk Assessment" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          <div className="space-y-2">
            {strategy.risk_assessment.map((r, i) => (
              <div key={i} className="bg-[var(--color-bg-secondary)] rounded-lg p-3 grid grid-cols-2 gap-3 text-sm">
                <div className="col-span-2 font-medium text-[var(--color-text)]">{r.risk}</div>
                <div><span className="text-xs text-[var(--color-text-muted)]">Likelihood: </span><span className="text-[var(--color-text-secondary)] capitalize">{r.likelihood}</span></div>
                <div><span className="text-xs text-[var(--color-text-muted)]">Impact: </span><span className="text-[var(--color-text-secondary)] capitalize">{r.impact}</span></div>
                <div className="col-span-2 text-xs text-[var(--color-text-muted)]"><span className="text-[var(--color-text-muted)]">Mitigation: </span>{r.mitigation}</div>
              </div>
            ))}
          </div>
        </AccordionSection>
      )}
      {Boolean(strategy.entry_criteria?.length || strategy.exit_criteria?.length) && (
        <AccordionSection id="criteria" title="Entry / Exit Criteria" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          <div className="grid grid-cols-2 gap-4">
            {strategy.entry_criteria && strategy.entry_criteria.length > 0 && (
              <div>
                <p className="text-xs text-[var(--color-text-muted)] uppercase tracking-wider mb-2">Entry Criteria</p>
                <ul className="space-y-1">
                  {strategy.entry_criteria.map((c, i) => (
                    <li key={i} className="flex items-center gap-2 text-xs text-[var(--color-text-secondary)]">
                      <CheckCircle2 className="h-3.5 w-3.5 text-[var(--status-passed-ink)] flex-shrink-0" />{c}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {strategy.exit_criteria && strategy.exit_criteria.length > 0 && (
              <div>
                <p className="text-xs text-[var(--color-text-muted)] uppercase tracking-wider mb-2">Exit Criteria</p>
                <ul className="space-y-1">
                  {strategy.exit_criteria.map((c, i) => (
                    <li key={i} className="flex items-center gap-2 text-xs text-[var(--color-text-secondary)]">
                      <CheckCircle2 className="h-3.5 w-3.5 text-[var(--color-text-secondary)] flex-shrink-0" />{c}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </AccordionSection>
      )}
      {strategy.environments && strategy.environments.length > 0 && (
        <AccordionSection id="envs" title="Test Environments" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          <div className="grid grid-cols-3 gap-3">
            {strategy.environments.map((env, i) => (
              <div key={i} className="bg-[var(--color-bg-secondary)] rounded-lg p-3">
                <p className="text-sm font-medium text-[var(--color-text)]">{env.name}</p>
                <p className="text-xs text-[var(--color-text-muted)] capitalize mt-0.5">{env.type}</p>
                <p className="text-xs text-[var(--color-text-muted)] mt-1">{env.purpose}</p>
              </div>
            ))}
          </div>
        </AccordionSection>
      )}
      {strategy.automation_approach && (
        <AccordionSection id="automation" title="Automation Approach" expandedSection={expandedSection} setExpandedSection={setExpandedSection}>
          <p className="text-sm text-[var(--color-text-secondary)] whitespace-pre-wrap">{strategy.automation_approach}</p>
        </AccordionSection>
      )}
    </>
  )
}

export default function StrategyTab({ projectId, followAiTask }: StrategyTabProps) {
  const [showGenerate, setShowGenerate] = useState(false)
  const [expandedSection, setExpandedSection] = useState<string | null>('objective')
  const [showHistory, setShowHistory] = useState(false)
  const [updatingStatus, setUpdatingStatus] = useState(false)
  /** The version the approval form was opened on: another one on the page closes it. */
  const [approving, setApproving] = useState<number | null>(null)
  const [downloadingFormat, setDownloadingFormat] = useState<'word' | 'pdf' | null>(null)
  const { data: strategies, error, isLoading, mutate } = useStrategies()
  // S-D-2: the API's floors (`test_management_strategies.py`): generating
  // spends model budget (QA_ENGINEER); a status is a sign-off (QA_LEAD in the
  // project; the instance role is the closest signal the client has).
  const { hasRole, isQaLead } = usePermissions()
  const canGenerate = Boolean(projectId) && hasRole('QA_ENGINEER')

  const strategy = strategies?.[0] as TestStrategy | undefined
  const approval = strategy ? approvalLine(strategy) : null
  // TM-4 A5: in a project that requires it, an approval is signed in a form of its own.
  const signing = useSigning(strategy?.project_id, 'approve')
  const revision = strategy?.version ?? 0

  /** The new strategy is read, or the page says why there is none. */
  const generationEnded = (end: AiTaskEnd) => {
    if (end.status === 'success') void mutate()
    else if (end.status === 'failure') toast.error(end.error || GENERATION_FAILED, { duration: 7000 })
    else toast.error(GENERATION_UNKNOWN)
  }

  const handleStatusChange = async (newStatus: string) => {
    if (!strategy) return
    setUpdatingStatus(true)
    try {
      // TM-3 V2: the version on the page, so an approval is never given to a text nobody here has read.
      await testManagementService.updateStrategy(strategy.id, {
        status: newStatus,
        ...(strategy.version ? { expected_version: strategy.version } : {}),
        ...(newStatus === 'approved' && signing.signature ? { signature: signing.signature } : {}),
      })
      setApproving(null)
      mutate()
      toast.success('Strategy status updated')
    } catch (err) {
      const refusal = (err as { response?: { status?: number; data?: { detail?: unknown } } } | null)?.response
      // A 409 in words is about the signature: the account has nothing to sign with.
      if (refusal?.status === 409 && typeof refusal.data?.detail !== 'string') {
        toast.error(STRATEGY_STALE, { duration: 7000 })
        mutate()
      } else toast.error(errorSentence(err, 'Failed to update status'))
    } finally {
      signing.settled()
      setUpdatingStatus(false)
    }
  }

  const chooseStatus = (next: string) => {
    if (next === 'approved' && signing.required) setApproving(revision)
    else {
      setApproving(null)
      void handleStatusChange(next)
    }
  }

  const handleStrategyDownload = async (format: 'word' | 'pdf') => {
    if (!strategy) return
    setDownloadingFormat(format)
    try {
      if (format === 'word') {
        await testManagementService.downloadStrategyWord(strategy.id)
      } else {
        await testManagementService.downloadStrategyPdf(strategy.id)
      }
    } catch {
      toast.error(`Failed to export strategy as ${format.toUpperCase()}`)
    } finally {
      setDownloadingFormat(null)
    }
  }

  return (
    <>
      <div className="space-y-4">
        {canGenerate && (
          <div className="flex items-center justify-end">
            <button onClick={() => setShowGenerate(true)} className="btn-primary flex items-center gap-2">
              <Sparkles className="h-4 w-4" /> Generate Strategy
            </button>
          </div>
        )}

        {/* In the page (W27b PAN-05): under the header row, above the strategy. Every close re-reads. */}
        {showGenerate && projectId && canGenerate && (
          <GenerateStrategyModal
            projectId={projectId}
            onStarted={taskId => followAiTask(taskId, generationEnded)}
            onClose={() => { setShowGenerate(false); mutate() }}
          />
        )}

        {isLoading ? (
          <div className="flex items-center justify-center h-48"><LoadingSpinner size="lg" /></div>
        ) : error && !strategies ? (
          <DataUnavailable error={error} onRetry={() => void mutate()} />
        ) : !strategy ? (
          <EmptyState
            icon={<BarChart2 className="h-10 w-10" />}
            title="No test strategy"
            description={projectId ? "Generate a comprehensive AI-powered test strategy for your project" : "No test strategies found across all projects"}
            action={canGenerate ? (
              <button onClick={() => setShowGenerate(true)} className="btn-primary flex items-center gap-2">
                <Sparkles className="h-4 w-4" /> Generate Strategy
              </button>
            ) : undefined}
          />
        ) : (
          <div className="space-y-3">
            {/* Header card */}
            <div className="card">
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="text-base font-semibold text-[var(--color-text)]">{strategy.name}</h3>
                  <div className="flex items-center gap-3 mt-1">
                    {isQaLead ? (
                      <select
                        value={strategy.status}
                        onChange={e => chooseStatus(e.target.value)}
                        disabled={updatingStatus}
                        aria-label="Strategy status"
                        className="bg-[var(--color-bg-secondary)] border border-[var(--color-border)] text-[var(--color-text-secondary)] text-xs rounded px-2 py-1 focus:outline-none focus:ring-1 focus:ring-[var(--color-ring)]"
                      >
                        {['draft', 'active', 'suspended', 'closed', 'review', 'approved'].map(s => (
                          <option key={s} value={s} className="capitalize">{s.charAt(0).toUpperCase() + s.slice(1)}</option>
                        ))}
                      </select>
                    ) : (
                      <span
                        data-testid="strategy-status-readonly"
                        className="bg-[var(--color-bg-secondary)] border border-[var(--color-border)] text-[var(--color-text-secondary)] text-xs rounded-full px-2 py-0.5"
                      >
                        {strategy.status.charAt(0).toUpperCase() + strategy.status.slice(1)}
                      </span>
                    )}
                    {strategy.version ? (
                      <span className="text-xs font-medium text-[var(--color-text-secondary)]" data-testid="strategy-version">Version {strategy.version}</span>
                    ) : null}
                    {strategy.version_label && (
                      <span className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]" data-testid="strategy-label">Label {strategy.version_label}</span>
                    )}
                    {strategy.ai_generated && (
                      <span className="text-xs text-[var(--color-purple-ink)] flex items-center gap-1">
                        <Sparkles className="h-3 w-3" /> AI Generated
                      </span>
                    )}
                    <span className="text-xs text-[var(--color-text-muted)]">Created {fmtDate(strategy.created_at)}</span>
                  </div>
                  {approval && (
                    <p className="m-0 mt-2 text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]" data-testid="strategy-approval">
                      {approval.text}
                      {approval.changedSince && (
                        <span className="font-medium text-[var(--ui-warning-ink)]"> · {approval.changedSince}</span>
                      )}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2 flex-shrink-0">
                  <button
                    onClick={() => setShowHistory(!showHistory)}
                    aria-pressed={showHistory}
                    className="btn-secondary flex items-center gap-1.5 text-xs whitespace-nowrap"
                  >
                    <History className="h-3.5 w-3.5" />
                    {showHistory ? 'Back to strategy' : 'History'}
                  </button>
                  <button
                    onClick={() => handleStrategyDownload('word')}
                    disabled={downloadingFormat !== null}
                    className="btn-secondary flex items-center gap-1.5 text-xs whitespace-nowrap"
                    title="Export strategy to Word"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {downloadingFormat === 'word' ? 'Exporting…' : 'Word'}
                  </button>
                  <button
                    onClick={() => handleStrategyDownload('pdf')}
                    disabled={downloadingFormat !== null}
                    className="btn-secondary flex items-center gap-1.5 text-xs whitespace-nowrap"
                    title="Export strategy to PDF"
                  >
                    <FileText className="h-3.5 w-3.5" />
                    {downloadingFormat === 'pdf' ? 'Exporting…' : 'PDF'}
                  </button>
                </div>
              </div>
              {approving === revision && signing.required && (
                <StrategyApproveForm strategy={strategy} signing={signing} onCancel={() => setApproving(null)} onApprove={() => handleStatusChange('approved')} />
              )}
              <div className="mt-3 empty:hidden"><SignatureList kind="strategies" id={strategy.id} revision={revision} /></div>
            </div>

            {showHistory ? (
              <Suspense fallback={<div className="flex justify-center py-8"><LoadingSpinner /></div>}>
                {/* TESTER and above, the API's floor for a restore. */}
                <StrategyHistoryPanel key={strategy.id} strategy={strategy} canRestore={hasRole('TESTER')} onChanged={() => { void mutate() }} />
              </Suspense>
            ) : (
              <StrategySections strategy={strategy} expandedSection={expandedSection} setExpandedSection={setExpandedSection} />
            )}
          </div>
        )}
      </div>
    </>
  )
}
