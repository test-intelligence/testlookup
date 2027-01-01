import { Fragment, useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, Clock, Link2Off } from 'lucide-react'
import toast from 'react-hot-toast'

import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { usePermissions } from '@/hooks/usePermissions'
import { ORPHANED_PAGE_SIZE, useOrphanedCanonicalCases } from '@/hooks/useSuites'
import { useTestCaseEvidenceGaps } from '@/hooks/useTestManagement'
import { onboardingService } from '@/services/onboardingService'
import { suitesService } from '@/services/suitesService'
import type { CanonicalTestCase } from '@/types/suites'
import { formatCompactDateTime } from '@/utils/formatters'
import type {
  TestCaseEvidenceGapItem,
  TestCaseEvidenceGapKind,
} from '@/types/test-management'
import TransitionReasonDialog from './TransitionReasonDialog'

type ListKey = TestCaseEvidenceGapKind | 'orphaned'

interface EvidenceGapListsProps {
  projectId: string | null
}

function formatObservedAt(value?: string | null) {
  if (!value) return 'Not observed'
  return formatCompactDateTime(value)
}

function retirementErrorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  return 'Could not confirm this automation retirement.'
}

export default function EvidenceGapLists({ projectId }: EvidenceGapListsProps) {
  const { isQaLead } = usePermissions()
  const neverExecuted = useTestCaseEvidenceGaps('never_executed')
  const automationVanished = useTestCaseEvidenceGaps('automation_vanished')
  const [orphanPage, setOrphanPage] = useState(1)
  const orphaned = useOrphanedCanonicalCases(orphanPage, ORPHANED_PAGE_SIZE)
  const [open, setOpen] = useState<Set<ListKey>>(() => new Set())
  // W27b PAN-05: the retirement reason opens IN THE PAGE, as the list item
  // right after its orphan; the list's slot asks before a typed reason is
  // replaced by another orphan's form.
  const retirementSlot = useInlineSlot()
  const [retiring, setRetiring] = useState<CanonicalTestCase | null>(null)
  const [savingRetirement, setSavingRetirement] = useState<string | null>(null)
  // The refusal of the open form's last attempt, shown while that form is open.
  const [retirementError, setRetirementError] = useState<{ id: string; message: string } | null>(null)
  const [retirementRefreshWarning, setRetirementRefreshWarning] = useState<string | null>(null)
  const [confirmedRetirementIds, setConfirmedRetirementIds] = useState<Set<string>>(() => new Set())

  const orphanedItems = orphaned.data?.items.filter((item) => !confirmedRetirementIds.has(item.id))
  const locallyHiddenOrphanCount = orphaned.data?.items.filter((item) => confirmedRetirementIds.has(item.id)).length ?? 0
  const orphanedTotal = orphaned.data
    ? Math.max(0, orphaned.data.total - locallyHiddenOrphanCount)
    : undefined

  function toggle(key: ListKey) {
    setOpen((current) => {
      const next = new Set(current)
      if (next.has(key)) {
        next.delete(key)
      } else {
        next.add(key)
        void onboardingService.trackEvent('test_case_evidence_list_opened', projectId ?? undefined, { kind: key })
      }
      return next
    })
  }

  async function confirmRetirement(target: CanonicalTestCase, reason: string) {
    setSavingRetirement(target.id)
    setRetirementError(null)
    try {
      await suitesService.confirmRetirement(target.id, reason)
    } catch (retirementFailure) {
      // The refusal is said once in the page (the alert) and once in a toast: the
      // shared Axios interceptor's. A second, identical toast from here was
      // noise (W27b G-E finding 2).
      setRetirementError({ id: target.id, message: retirementErrorMessage(retirementFailure) })
      setSavingRetirement((current) => (current === target.id ? null : current))
      return
    }

    const retiredId = target.id
    setConfirmedRetirementIds((current) => new Set(current).add(retiredId))
    // A late answer closes only its own form (another orphan's may have replaced it).
    setRetiring((current) => (current?.id === retiredId ? null : current))
    setSavingRetirement((current) => (current === retiredId ? null : current))
    toast.success('Automation retirement confirmed')
    try {
      await orphaned.mutate()
    } catch {
      setRetirementRefreshWarning('Retirement was confirmed, but the proof list could not be refreshed. The confirmed row remains hidden locally.')
    }
  }

  async function retryOrphans() {
    try {
      await orphaned.mutate()
      setRetirementRefreshWarning(null)
    } catch {
      setRetirementRefreshWarning('The retirement proof list is still stale. Confirmed rows remain hidden locally.')
    }
  }

  function closeRetirement() {
    setRetiring(null)
    setRetirementError(null)
  }

  // Collapsing the card or paging away takes the open reason form with it,
  // asking first when a reason was typed.
  function withoutRetirementForm(action: () => void) {
    if (!retiring) {
      action()
      return
    }
    retirementSlot.guard(() => {
      closeRetirement()
      action()
    })
  }

  function openRetirement(item: CanonicalTestCase) {
    if (retiring?.id === item.id) return
    retirementSlot.guard(() => {
      setRetirementError(null)
      setRetiring(item)
    })
  }

  // The reason form, as the list item right after its orphan (inside the card).
  const retirementItem = (item: CanonicalTestCase): ReactNode => {
    if (!retiring || retiring.id !== item.id) return null
    const target = retiring
    return (
      <li data-in-page-row="" className="list-none">
        <TransitionReasonDialog
          title="Confirm automation retirement"
          description={`Confirm that ${target.test_name} was intentionally removed. The canonical and managed records will be preserved.`}
          confirmLabel="Confirm retirement"
          busy={savingRetirement === target.id}
          slot={retirementSlot}
          onCancel={closeRetirement}
          onConfirm={(reason) => confirmRetirement(target, reason)}
        />
      </li>
    )
  }

  return (
    <section aria-label="Execution evidence gaps" className="mt-3.5 grid gap-3.5 lg:grid-cols-3">
      <EvidenceListCard
        listKey="never_executed"
        title="Authored cases never executed"
        description="Managed cases with no execution evidence yet."
        open={open.has('never_executed')}
        onToggle={() => toggle('never_executed')}
        items={neverExecuted.data?.items}
        total={neverExecuted.data?.total}
        loading={neverExecuted.isLoading}
        error={!!neverExecuted.error}
        onRetry={() => void neverExecuted.mutate()}
        icon={<Clock className="h-4 w-4" />}
      />
      <EvidenceListCard
        listKey="automation_vanished"
        title="Authored cases whose automation vanished"
        description="Linked automation is no longer present in recent runs."
        open={open.has('automation_vanished')}
        onToggle={() => toggle('automation_vanished')}
        items={automationVanished.data?.items}
        total={automationVanished.data?.total}
        loading={automationVanished.isLoading}
        error={!!automationVanished.error}
        onRetry={() => void automationVanished.mutate()}
        icon={<Link2Off className="h-4 w-4" />}
      />
      <OrphanedListCard
        open={open.has('orphaned')}
        onToggle={() => withoutRetirementForm(() => toggle('orphaned'))}
        items={orphanedItems}
        total={orphanedTotal}
        loading={orphaned.isLoading}
        error={!!orphaned.error}
        onRetry={() => void retryOrphans()}
        canConfirmRetirement={isQaLead}
        page={orphanPage}
        pageSize={ORPHANED_PAGE_SIZE}
        onPage={(next) => withoutRetirementForm(() => setOrphanPage(next))}
        onConfirm={openRetirement}
        belowItem={retirementItem}
      />

      {retirementError && retirementError.id === retiring?.id && (
        <p role="alert" className="lg:col-span-3 rounded-md border border-[var(--status-failed-bd)] bg-[var(--status-failed-bg)] p-2 text-sm text-[var(--ui-danger-ink)]">
          {retirementError.message}
        </p>
      )}

      {retirementRefreshWarning && (
        <div role="status" className="lg:col-span-3 flex items-center justify-between gap-3 rounded-md border border-[var(--status-broken-bd)] bg-[var(--status-broken-bg)] p-2 text-sm text-[var(--ui-warning-ink)]">
          <span>{retirementRefreshWarning}</span>
          <button type="button" className="btn-secondary flex-shrink-0 text-xs" onClick={() => void retryOrphans()}>
            Retry proof list
          </button>
        </div>
      )}
    </section>
  )
}

interface EvidenceListCardProps {
  listKey: TestCaseEvidenceGapKind
  title: string
  description: string
  open: boolean
  onToggle: () => void
  items?: TestCaseEvidenceGapItem[]
  total?: number
  loading: boolean
  error: boolean
  onRetry: () => void
  icon: React.ReactNode
}

function EvidenceListCard({
  listKey,
  title,
  description,
  open,
  onToggle,
  items,
  total,
  loading,
  error,
  onRetry,
  icon,
}: EvidenceListCardProps) {
  return (
    <article className="rounded-xl border border-[var(--color-border)] bg-[var(--color-bg-card)]">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={`evidence-list-${listKey}`}
        onClick={onToggle}
        className="flex w-full items-start justify-between gap-3 p-4 text-left"
      >
        <span className="flex min-w-0 gap-2">
          <span className="mt-0.5 text-[var(--color-accent-ink)]">{icon}</span>
          <span>
            <span className="block text-sm font-semibold text-[var(--color-text)]">{title}</span>
            <span className="mt-0.5 block text-xs text-[var(--color-text-muted)]">{description}</span>
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-xs text-[var(--color-text-muted)]">
          {loading ? 'not measured' : total ?? 'not measured'}
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </span>
      </button>
      {open && (
        <div id={`evidence-list-${listKey}`} className="border-t border-[var(--color-border)] p-3">
          {loading ? <LoadingSpinner size="sm" /> : error ? (
            <button type="button" className="text-xs text-[var(--color-accent-ink)]" onClick={onRetry}>Retry</button>
          ) : !items?.length ? (
            <p className="text-xs text-[var(--color-text-muted)]">No cases in this list.</p>
          ) : (
            <ul className="space-y-2">
              {items.map((item) => (
                <li key={item.id} className="rounded-md bg-[var(--color-bg-secondary)] p-2">
                  <p className="truncate text-xs font-medium text-[var(--color-text)]">{item.title}</p>
                  <p className="mt-0.5 text-2xs capitalize text-[var(--color-text-muted)]">
                    {item.status.replace(/_/g, ' ')} · {formatObservedAt(item.deleted_observed_at ?? item.last_executed_at)}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </article>
  )
}

interface OrphanedListCardProps {
  open: boolean
  onToggle: () => void
  items?: CanonicalTestCase[]
  total?: number
  loading: boolean
  error: boolean
  onRetry: () => void
  canConfirmRetirement: boolean
  onConfirm: (item: CanonicalTestCase) => void
  /** Paging (N16). All three, or none: without them the card cannot page. */
  page?: number
  pageSize?: number
  onPage?: (page: number) => void
  /** W27b PAN-05: what follows an orphan's item in the list (its reason form, an `<li data-in-page-row>`), or nothing. */
  belowItem?: (item: CanonicalTestCase) => ReactNode
}

function OrphanedListCard({ open, onToggle, items, total, loading, error, onRetry, canConfirmRetirement, onConfirm, page, pageSize, onPage, belowItem }: OrphanedListCardProps) {
  return (
    <article className="rounded-xl border border-[var(--color-border)] bg-[var(--color-bg-card)]">
      <button type="button" aria-expanded={open} aria-controls="evidence-list-orphaned" onClick={onToggle} className="flex w-full items-start justify-between gap-3 p-4 text-left">
        <span className="flex min-w-0 gap-2">
          <Link2Off className="mt-0.5 h-4 w-4 text-[var(--status-broken-ink)]" />
          <span>
            <span className="block text-sm font-semibold text-[var(--color-text)]">Unconfirmed automation retirements</span>
            <span className="mt-0.5 block text-xs text-[var(--color-text-muted)]">Deleted automation waiting for a human reason.</span>
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-xs text-[var(--color-text-muted)]">
          {loading ? 'not measured' : total ?? 'not measured'}
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </span>
      </button>
      {open && (
        <div id="evidence-list-orphaned" className="border-t border-[var(--color-border)] p-3">
          {loading ? <LoadingSpinner size="sm" /> : error ? (
            <button type="button" className="text-xs text-[var(--color-accent-ink)]" onClick={onRetry}>Retry</button>
          ) : !items?.length ? (
            <p className="text-xs text-[var(--color-text-muted)]">No unconfirmed retirements.</p>
          ) : (
            <ul className="space-y-2">
              {items.map((item) => (
                <Fragment key={item.id}>
                  <li className="flex items-center justify-between gap-2 rounded-md bg-[var(--color-bg-secondary)] p-2">
                    <span className="min-w-0">
                      <span className="block truncate text-xs font-medium text-[var(--color-text)]">{item.test_name}</span>
                      <span className="block text-2xs text-[var(--color-text-muted)]">Observed {formatObservedAt(item.deleted_observed_at)}</span>
                    </span>
                    {canConfirmRetirement && (
                      <button type="button" className="btn-secondary flex-shrink-0 text-xs" onClick={() => onConfirm(item)}>
                        Confirm retirement
                      </button>
                    )}
                  </li>
                  {belowItem?.(item)}
                </Fragment>
              ))}
            </ul>
          )}
          {!loading && !error && page != null && pageSize != null && onPage && (
            <OrphanPager page={page} pageSize={pageSize} total={total} shown={items?.length ?? 0} onPage={onPage} />
          )}
        </div>
      )}
    </article>
  )
}

/**
 * "Showing 26–50 of 60" with Previous/Next. Rendered whenever there is more
 * than one page, and also on a later page that has emptied (every row on it
 * was just confirmed), so the reader can still get back.
 */
function OrphanPager({ page, pageSize, total, shown, onPage }: {
  page: number
  pageSize: number
  total?: number
  shown: number
  onPage: (page: number) => void
}) {
  if (total == null) return null
  if (page <= 1 && total <= pageSize) return null
  const offset = (page - 1) * pageSize
  const label = shown > 0 ? `Showing ${offset + 1}–${offset + shown} of ${total}` : `Page ${page} · ${total} total`
  return (
    <nav aria-label="Unconfirmed retirements pages" className="mt-2 flex items-center justify-between gap-2 text-2xs text-[var(--color-text-muted)]">
      <span>{label}</span>
      <span className="flex gap-1">
        <button type="button" className="btn-secondary text-xs" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          Previous
        </button>
        <button type="button" className="btn-secondary text-xs" disabled={offset + pageSize >= total} onClick={() => onPage(page + 1)}>
          Next
        </button>
      </span>
    </nav>
  )
}
