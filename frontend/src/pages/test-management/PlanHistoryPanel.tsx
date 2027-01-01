/**
 * The History tab of a test plan (TM-3 V1): every version, newest first, with
 * who made the change, what it changed (the plan's fields before → after; the
 * test cases added, removed or moved to another case version), the version's
 * own test cases on request, and "Restore this version".
 *
 * A restore is asked IN the card (`InlineConfirm`) and saved as a NEW version:
 * history is never rewritten. Before it asks, the panel reads the old version's
 * items and the plan's items as they are now, so the question says what the
 * restore adds and removes, and how many removed items have a recorded result
 * (a result is deleted with its item). The plan's status and actual dates are
 * not restored.
 *
 * A plan from before plan history has no version until its first change: the
 * panel says so instead of showing an empty list.
 *
 * Everything is React text. The before → after rows are `historyDiff.tsx`'s,
 * shared with a test case's History tab.
 */
import { useMemo, useState } from 'react'
import { History } from 'lucide-react'
import toast from 'react-hot-toast'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { usePlanHistory } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlan, TestPlanVersion, TestPlanVersionDetail } from '@/types/test-management'
import { fmtDateTime } from './format'
import { DiffPair } from './historyDiff'
import {
  diffPlanFields,
  itemChangeLines,
  planChangeLabel,
  planFieldLabels,
  olderVersionsNote,
  restoredToast,
  restorePreview,
  restoreSentences,
  type PlanItemChangeLine,
} from './planHistoryModel'

interface PlanHistoryPanelProps {
  plan: TestPlan
  /** TESTER and above. */
  canRestore: boolean
  /** TM-5: with test plan runs on, a removed test case's result stays in its run. */
  runsOn?: boolean
  /** After a restore, and on Reload after a stale one: the host re-reads the plan and its items. */
  onChanged: () => void
}

const SOURCE_CHIPS: Record<string, string> = { ai: 'AI', api: 'API' }
const LINK_BUTTON = 'text-xs text-[var(--color-accent-ink)] hover:underline disabled:opacity-50 disabled:no-underline'
const NAMED_ENTRIES = 8

export const PLAN_HISTORY_EMPTY_TITLE = 'No history yet'
export const PLAN_HISTORY_EMPTY_TEXT =
  'This plan was created before plan history. Its next change records the plan as it stands, then the change.'
export const PLAN_HISTORY_FAILED = "This plan's history could not be read"
const STALE_TEXT = 'This plan changed since you opened it.'

interface Notice {
  version: number
  text: string
  stale: boolean
}

interface Confirming {
  version: number
  sentences: string[]
}

type Loaded = TestPlanVersionDetail | 'failed' | 'loading'

function statusOf(error: unknown): number | undefined {
  return (error as { response?: { status?: number } } | null)?.response?.status
}

function ItemChanges({ lines }: { lines: PlanItemChangeLine[] }) {
  return (
    <ul className="m-0 space-y-1 pl-0 list-none text-xs text-[var(--color-text)]" data-plan-history-items-changed="">
      {lines.map((line) => {
        const shown = line.entries.slice(0, NAMED_ENTRIES)
        const more = line.more + (line.entries.length - shown.length)
        return (
          <li key={line.kind} className="[overflow-wrap:anywhere]" data-plan-history-change={line.kind}>
            <span className="font-medium text-[var(--color-text-secondary)]">{line.label}</span>
            {shown.length > 0 && <>: {shown.join(', ')}</>}
            {shown.length > 0 && more > 0 && <span className="text-[var(--color-text-muted)]"> and {more} more</span>}
          </li>
        )
      })}
    </ul>
  )
}

function VersionItems({ loaded, version }: { loaded: Loaded; version: number }) {
  if (loaded === 'loading') return <div className="flex justify-center py-2"><LoadingSpinner size="sm" /></div>
  if (loaded === 'failed') {
    return <p className="m-0 text-xs text-[var(--color-text-muted)]">The test cases of v{version} could not be read</p>
  }
  if (loaded.items.length === 0) {
    return <p className="m-0 text-xs text-[var(--color-text-muted)]">No test cases in v{version}.</p>
  }
  return (
    <ol className="m-0 pl-0 list-none space-y-1 text-xs text-[var(--color-text-secondary)]">
      {loaded.items.map((item, index) => (
        <li key={item.test_case_id} className="[overflow-wrap:anywhere]" data-plan-version-item="">
          <span className="font-mono text-[var(--color-text-muted)]">#{index + 1}</span>{' '}
          <span className="text-[var(--color-text)]">{item.test_case_title ?? 'Deleted test case'}</span>
          <span className="text-[var(--color-text-muted)]">
            {typeof item.pinned_case_version === 'number' ? ` · pinned v${item.pinned_case_version}` : ' · follows the case'}
            {item.test_case_title === null || item.test_case_title === undefined ? ' · no longer in the project' : ''}
          </span>
        </li>
      ))}
    </ol>
  )
}

export default function PlanHistoryPanel({ plan, canRestore, runsOn = false, onChanged }: PlanHistoryPanelProps) {
  const { data, error, isLoading, mutate } = usePlanHistory(plan.id)
  const [items, setItems] = useState<ReadonlyMap<number, Loaded>>(() => new Map())
  const [openItems, setOpenItems] = useState<ReadonlySet<number>>(() => new Set())
  const [preparing, setPreparing] = useState<number | null>(null)
  const [confirming, setConfirming] = useState<Confirming | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)

  const ordered = useMemo(
    () => (Array.isArray(data) ? [...(data as TestPlanVersion[])].sort((a, b) => b.version - a.version) : []),
    [data],
  )
  // The plan row can be a poll behind its history: the newest of the two is the version to restore onto.
  const currentVersion = Math.max(plan.version ?? 1, ordered[0]?.version ?? 1)

  if (isLoading && !data) return <div className="flex justify-center py-8"><LoadingSpinner /></div>
  if (error || !Array.isArray(data)) {
    return <p className="m-0 py-4 text-center text-sm text-[var(--color-text-muted)]" role="alert">{PLAN_HISTORY_FAILED}</p>
  }
  if (ordered.length === 0) {
    return <EmptyState icon={<History className="h-8 w-8" />} title={PLAN_HISTORY_EMPTY_TITLE} description={PLAN_HISTORY_EMPTY_TEXT} />
  }

  const readItems = async (n: number): Promise<TestPlanVersionDetail | null> => {
    const held = items.get(n)
    if (held && held !== 'failed' && held !== 'loading') return held
    setItems((current) => new Map(current).set(n, 'loading'))
    try {
      const detail = await testManagementService.getPlanVersion(plan.id, n)
      setItems((current) => new Map(current).set(n, detail))
      return detail
    } catch {
      setItems((current) => new Map(current).set(n, 'failed'))
      return null
    }
  }

  const toggleItems = (n: number) => {
    const opening = !openItems.has(n)
    setOpenItems((current) => {
      const next = new Set(current)
      if (opening) next.add(n)
      else next.delete(n)
      return next
    })
    if (opening) void readItems(n)
  }

  /** The first click: read what the restore would do, then ask. Sends no change. */
  const askRestore = async (n: number) => {
    setNotice(null)
    setConfirming(null)
    setPreparing(n)
    try {
      const [detail, now] = await Promise.all([readItems(n), testManagementService.getPlanItems(plan.id)])
      if (!detail) {
        setNotice({ version: n, text: `v${n} could not be read, so it cannot be restored now.`, stale: false })
        return
      }
      setConfirming({ version: n, sentences: restoreSentences(restorePreview(detail, now), n, plan.status, runsOn) })
    } catch {
      setNotice({ version: n, text: "The plan's test cases could not be read, so nothing was restored.", stale: false })
    } finally {
      setPreparing(null)
    }
  }

  const restore = async (n: number) => {
    setRestoring(true)
    setNotice(null)
    try {
      const result = await testManagementService.restorePlan(plan.id, { version: n, expected_version: currentVersion })
      setConfirming(null)
      if (!result.restored) {
        setNotice({ version: n, text: `v${n} matches the plan as it is now: nothing to restore.`, stale: false })
        return
      }
      toast.success(restoredToast(n, result.plan.version ?? currentVersion + 1, result.items_skipped, result.owner_kept === true))
      await mutate()
      onChanged()
    } catch (err) {
      setConfirming(null)
      if (statusOf(err) === 409) setNotice({ version: n, text: STALE_TEXT, stale: true })
      else setNotice({ version: n, text: errorSentence(err, 'This version could not be restored.'), stale: false })
    } finally {
      setRestoring(false)
    }
  }

  const olderNote = olderVersionsNote(ordered)
  return (
    <div className="space-y-3" data-plan-history="">
      {ordered.map((v, index) => {
        const previous = ordered[index + 1]
        const fieldChanges = previous ? diffPlanFields(previous, v) : []
        const itemLines = itemChangeLines(v.item_changes)
        const chip = v.source ? SOURCE_CHIPS[v.source] : undefined
        const isCurrent = v.version === currentVersion
        const itemsOpen = openItems.has(v.version)
        const changedOnly = !previous && fieldChanges.length === 0 ? planFieldLabels(v.changed_fields) : []
        return (
          <div key={v.id} data-plan-history-version={String(v.version)} className="bg-[var(--color-bg-secondary)] rounded-lg p-4 space-y-2">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-sm font-medium text-[var(--color-text)]">v{v.version} — {planChangeLabel(v.change_type)}</span>
              <span className="text-xs text-[var(--color-text-muted)]">{fmtDateTime(v.created_at)}</span>
              {v.changed_by_name && (
                <span className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">by {v.changed_by_name}</span>
              )}
              {chip && (
                <span
                  className="rounded-full border border-[var(--color-border-light)] bg-[var(--color-bg-hover)] px-1.5 py-0.5 text-2xs font-semibold text-[var(--color-text-secondary)]"
                  data-history-source={v.source ?? ''}
                >
                  {chip}
                </span>
              )}
              <span className="text-xs text-[var(--color-text-muted)]">
                {v.item_count} test case{v.item_count === 1 ? '' : 's'}
              </span>
              {isCurrent && <span className="text-2xs text-[var(--color-text-faint)]">current</span>}
            </div>

            {v.change_summary && (
              <p className="m-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">{v.change_summary}</p>
            )}

            {(fieldChanges.length > 0 || itemLines.length > 0) && (
              <div data-history-changes="" className="space-y-1">
                <p className="m-0 eyebrow uppercase text-[var(--color-text-muted)]">What changed</p>
                {fieldChanges.length > 0 && (
                  <ul className="m-0 space-y-1 pl-0 list-none text-xs text-[var(--color-text)]" data-testid={`plan-history-changes-v${v.version}`}>
                    {fieldChanges.map((change) => (
                      <DiffPair key={change.key} label={change.label} before={change.before} after={change.after} long={change.long} />
                    ))}
                  </ul>
                )}
                {itemLines.length > 0 && <ItemChanges lines={itemLines} />}
              </div>
            )}
            {changedOnly.length > 0 && (
              <p className="m-0 text-2xs text-[var(--color-text-muted)]">Changed: {changedOnly.join(', ')}</p>
            )}

            <div className="flex flex-wrap items-center gap-3">
              <button type="button" className={LINK_BUTTON} aria-expanded={itemsOpen} onClick={() => toggleItems(v.version)}>
                {itemsOpen ? 'Hide test cases' : 'Show test cases'}
              </button>
              {canRestore && v.version < currentVersion && (
                <button
                  type="button"
                  className={LINK_BUTTON}
                  disabled={restoring || preparing !== null}
                  onClick={() => void askRestore(v.version)}
                >
                  {preparing === v.version ? 'Reading…' : 'Restore this version'}
                </button>
              )}
            </div>

            {itemsOpen && (
              <div
                className="w-full rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] p-3 space-y-1"
                data-plan-version-items={String(v.version)}
              >
                <p className="m-0 eyebrow uppercase text-[var(--color-text-muted)]">Test cases in v{v.version}</p>
                <VersionItems loaded={items.get(v.version) ?? 'loading'} version={v.version} />
              </div>
            )}

            {confirming && confirming.version === v.version && (
              <InlineConfirm
                message={(
                  <>
                    {confirming.sentences.map((sentence, i) => (
                      <span key={i} className="block [overflow-wrap:anywhere]">{sentence}</span>
                    ))}
                  </>
                )}
                confirmLabel="Restore"
                busy={restoring}
                onConfirm={() => void restore(v.version)}
                onCancel={() => setConfirming(null)}
                testId="plan-restore-confirm"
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
      {olderNote && (
        <p className="text-xs text-[var(--color-text-muted)]" data-plan-history-older="">{olderNote}</p>
      )}
    </div>
  )
}
