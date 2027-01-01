/**
 * The history of a test strategy (TM-3 V2): every version, newest first, with
 * who saved it, what it changed, the version's whole text on request, and
 * "Restore this version".
 *
 * A restore is asked IN the card and saved as a NEW version: history is never
 * rewritten. It brings back the text; the status, the label and the approval
 * record stay, and the question says so.
 *
 * A strategy from before strategy history has no version until its first
 * change: the panel says so instead of showing an empty list.
 */
import { useMemo, useState } from 'react'
import { CheckCircle2, History } from 'lucide-react'
import toast from 'react-hot-toast'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { useStrategyHistory } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestStrategy, TestStrategyVersion } from '@/types/test-management'
import { fmtDateTime } from './format'
import { DiffOneSide, DiffPair } from './historyDiff'
import { olderVersionsNote } from './planHistoryModel'
import {
  diffStrategyVersions,
  strategyChangeLabel,
  strategyDocument,
  strategyFieldLabels,
  strategyStatusLabel,
  type StrategyFieldChange,
} from './strategyHistoryModel'

interface StrategyHistoryPanelProps {
  strategy: TestStrategy
  /** TESTER and above. */
  canRestore: boolean
  /** After a restore, and on Reload after a stale one: the host re-reads the strategy. */
  onChanged: () => void
}

export const STRATEGY_HISTORY_EMPTY_TITLE = 'No history yet'
export const STRATEGY_HISTORY_EMPTY_TEXT =
  'This strategy was created before strategy history. Its next change records the strategy as it stands, then the change.'
export const STRATEGY_HISTORY_FAILED = "This strategy's history could not be read"
const STALE_TEXT = 'This strategy changed since you opened it.'
const SOURCE_CHIPS: Record<string, string> = { ai: 'AI', api: 'API' }
const CHIP = 'rounded-full border border-[var(--color-border-light)] bg-[var(--color-bg-hover)] px-1.5 py-0.5 text-2xs font-semibold text-[var(--color-text-secondary)]'
const LINK_BUTTON = 'text-xs text-[var(--color-accent-ink)] hover:underline disabled:opacity-50 disabled:no-underline'

interface Notice {
  version: number
  text: string
  stale: boolean
}

function changeLines(change: StrategyFieldChange) {
  if (!change.added || !change.removed) {
    return [<DiffPair key={change.key} label={change.label} before={change.before} after={change.after} long={change.long} />]
  }
  if (change.added.length === 0 && change.removed.length === 0) {
    return [<DiffOneSide key={change.key} label={`${change.label}: same entries, new order`} />]
  }
  return [
    ...change.removed.map((entry, i) => (
      <DiffOneSide key={`${change.key}-removed-${i}`} label={`${change.label}, removed`} value={entry} tone="before" />
    )),
    ...change.added.map((entry, i) => (
      <DiffOneSide key={`${change.key}-added-${i}`} label={`${change.label}, added`} value={entry} />
    )),
  ]
}

function VersionDocument({ version }: { version: TestStrategyVersion }) {
  return (
    <div
      className="w-full rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] p-3 space-y-3"
      data-strategy-version-document={String(version.version)}
    >
      {strategyDocument(version).map((part) => (
        <div key={part.key}>
          <p className="m-0 mb-1 eyebrow uppercase text-[var(--color-text-muted)]">{part.label}</p>
          {part.lines.map((line, i) => (
            <p key={i} className="m-0 text-xs text-[var(--color-text-secondary)] whitespace-pre-wrap [overflow-wrap:anywhere]">{line}</p>
          ))}
        </div>
      ))}
    </div>
  )
}

export default function StrategyHistoryPanel({ strategy, canRestore, onChanged }: StrategyHistoryPanelProps) {
  const { data, error, isLoading, mutate } = useStrategyHistory(strategy.id)
  const [reading, setReading] = useState<ReadonlySet<number>>(() => new Set())
  const [confirming, setConfirming] = useState<number | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)

  const ordered = useMemo(
    () => (Array.isArray(data) ? [...data].sort((a, b) => b.version - a.version) : []),
    [data],
  )
  // The strategy can be a poll behind its history: the newest of the two is the version to restore onto.
  const currentVersion = Math.max(strategy.version ?? 1, ordered[0]?.version ?? 1)

  if (isLoading && !data) return <div className="flex justify-center py-8"><LoadingSpinner /></div>
  if (error || !Array.isArray(data)) {
    return <p className="m-0 py-4 text-center text-sm text-[var(--color-text-muted)]" role="alert">{STRATEGY_HISTORY_FAILED}</p>
  }
  if (ordered.length === 0) {
    return <EmptyState icon={<History className="h-8 w-8" />} title={STRATEGY_HISTORY_EMPTY_TITLE} description={STRATEGY_HISTORY_EMPTY_TEXT} />
  }

  const toggleDocument = (n: number) => {
    setReading((current) => {
      const next = new Set(current)
      if (next.has(n)) next.delete(n)
      else next.add(n)
      return next
    })
  }

  const restore = async (n: number) => {
    setRestoring(true)
    setNotice(null)
    try {
      const result = await testManagementService.restoreStrategy(strategy.id, { version: n, expected_version: currentVersion })
      if (!result.restored) {
        setNotice({ version: n, text: `The text of v${n} is the current text: nothing to restore.`, stale: false })
        return
      }
      toast.success(`Restored v${n} as v${result.strategy.version ?? currentVersion + 1}`)
      await mutate()
      onChanged()
    } catch (err) {
      const stale = (err as { response?: { status?: number } } | null)?.response?.status === 409
      setNotice({ version: n, text: stale ? STALE_TEXT : errorSentence(err, 'This version could not be restored.'), stale })
    } finally {
      setConfirming(null)
      setRestoring(false)
    }
  }

  const olderNote = olderVersionsNote(ordered)
  return (
    <div className="space-y-3" data-strategy-history="">
      {ordered.map((v, index) => {
        const previous = ordered[index + 1]
        const changes = previous ? diffStrategyVersions(previous, v) : []
        const changedOnly = previous ? [] : strategyFieldLabels(v.changed_fields)
        const chip = v.source ? SOURCE_CHIPS[v.source] : undefined
        const isCurrent = v.version === currentVersion
        const isApproved = v.version === strategy.approved_version
        const open = reading.has(v.version)
        return (
          <div key={v.id} data-strategy-history-version={String(v.version)} className="bg-[var(--color-bg-secondary)] rounded-lg p-4 space-y-2">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-sm font-medium text-[var(--color-text)]">v{v.version} — {strategyChangeLabel(v.change_type)}</span>
              {v.version_label && <span className="text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{v.version_label}</span>}
              <span className="text-xs text-[var(--color-text-muted)]">{fmtDateTime(v.created_at)}</span>
              {v.changed_by_name && (
                <span className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">by {v.changed_by_name}</span>
              )}
              {chip && <span className={CHIP} data-history-source={v.source ?? ''}>{chip}</span>}
              {isApproved && (
                <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--ui-success-ink)]" data-strategy-approved-version="">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> Approved version
                </span>
              )}
              {isCurrent && <span className="text-2xs text-[var(--color-text-faint)]">current</span>}
            </div>

            {v.change_summary && (
              <p className="m-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">{v.change_summary}</p>
            )}

            {changes.length > 0 && (
              <div data-history-changes="">
                <p className="m-0 mb-1 eyebrow uppercase text-[var(--color-text-muted)]">What changed</p>
                <ul className="m-0 space-y-1 pl-0 list-none text-xs text-[var(--color-text)]" data-testid={`strategy-history-changes-v${v.version}`}>
                  {changes.flatMap(changeLines)}
                </ul>
              </div>
            )}
            {changedOnly.length > 0 && (
              <p className="m-0 text-2xs text-[var(--color-text-muted)]">Changed: {changedOnly.join(', ')}</p>
            )}

            <div className="flex flex-wrap items-center gap-3">
              <button type="button" className={LINK_BUTTON} aria-expanded={open} onClick={() => toggleDocument(v.version)}>
                {open ? 'Hide the text' : 'Show the text'}
              </button>
              {canRestore && v.version < currentVersion && (
                <button
                  type="button"
                  className={LINK_BUTTON}
                  disabled={restoring}
                  onClick={() => { setNotice(null); setConfirming(v.version) }}
                >
                  Restore this version
                </button>
              )}
            </div>

            {open && <VersionDocument version={v} />}

            {confirming === v.version && (
              <InlineConfirm
                message={(
                  <>
                    Restore the text of v{v.version} as a new version? The status stays {strategyStatusLabel(strategy.status)}
                    {strategy.version_label ? <> and the label stays {strategy.version_label}</> : null}.
                  </>
                )}
                confirmLabel="Restore"
                busy={restoring}
                onConfirm={() => void restore(v.version)}
                onCancel={() => setConfirming(null)}
                testId="strategy-restore-confirm"
              />
            )}

            {notice && notice.version === v.version && (
              <div
                role={notice.stale ? 'alert' : 'status'}
                className="flex flex-wrap items-center gap-2 text-xs text-[var(--color-text-secondary)]"
                data-history-restore-notice=""
              >
                <span className="[overflow-wrap:anywhere]">{notice.text}</span>
                {notice.stale && (
                  <button
                    type="button"
                    className="btn-secondary text-xs px-3 py-1"
                    onClick={() => { setNotice(null); void mutate(); onChanged() }}
                  >
                    Reload
                  </button>
                )}
              </div>
            )}
          </div>
        )
      })}
      {olderNote && <p className="text-xs text-[var(--color-text-muted)]" data-strategy-history-older="">{olderNote}</p>}
    </div>
  )
}
