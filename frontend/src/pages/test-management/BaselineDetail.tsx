/**
 * One baseline (TM-3 V3): what it was taken from, how many of its test cases
 * changed since, and the cases as they were frozen. A case that changed opens
 * the difference between the frozen version and today's. Nothing here edits
 * it: a newer baseline replaces it, and a QA lead can delete it with a reason.
 */
import { Fragment, useId, useState } from 'react'
import { ArrowLeft, ArrowLeftRight, CopyPlus, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import SignatureList from '@/components/testManagement/SignatureList'
import { usePermissions } from '@/hooks/usePermissions'
import { refreshBaselineLists, useBaseline, useBaselineItems } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestBaselineDetail, TestBaselineItemState } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import BaselineCaseDiff from './BaselineCaseDiff'
import DataExportMenu from './DataExportMenu'
import { DIGEST_CHANGED, SOURCE_DIGEST_LABEL, ITEM_STATES, REASON_MIN, STATE_LABELS, sinceThen, sourceText } from './baselinesModel'
import {
  BASELINE_EXPORT_FAILED,
  BASELINE_EXPORT_LABEL,
  BASELINE_EXPORT_MENU_LABEL,
  BASELINE_EXPORT_NOTE,
  baselineExportOptions,
} from './dataExportModel'
import { STATUS_COLORS, fmtDateTime } from './format'
import { StatusPill } from './tmUi'

const PAGE = 50
const LINK_BUTTON = 'text-xs text-[var(--color-accent-ink)] hover:underline'

interface BaselineDetailProps {
  baselineId: string
  onBack: () => void
  onOpen: (id: string) => void
  onCompare: (baseline: TestBaselineDetail) => void
  onReplace: (baseline: TestBaselineDetail) => void
}

function DeleteWithReason({ baseline, onCancel, onDeleted }: { baseline: TestBaselineDetail; onCancel: () => void; onDeleted: () => void }) {
  const id = useId()
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function remove() {
    setBusy(true)
    setRefusal(null)
    try {
      await testManagementService.deleteBaseline(baseline.id, reason.trim())
      toast.success(`${baseline.name} deleted`)
      onDeleted()
      void refreshBaselineLists()
    } catch (error) {
      setRefusal(errorSentence(error, 'The baseline could not be deleted. Try again.'))
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3" data-baseline-delete="">
      <label htmlFor={id} className="block text-sm text-[var(--color-text)]">
        Delete <strong className="[overflow-wrap:anywhere]">{baseline.name}</strong>? The test cases stay. Say why: the audit log keeps the reason.
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <input
          id={id} className="input min-w-0 flex-1" maxLength={500} value={reason} autoFocus placeholder="Reason"
          onChange={(e) => setReason(e.target.value)}
        />
        <button type="button" className="btn-secondary text-xs" onClick={onCancel} disabled={busy}>Cancel</button>
        <button
          type="button" className="btn-danger inline-flex items-center gap-1.5 text-xs"
          disabled={busy || reason.trim().length < REASON_MIN} onClick={() => void remove()}
        >
          {busy && <LoadingSpinner size="sm" />} Delete baseline
        </button>
      </div>
      {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]">{refusal}</p>}
    </div>
  )
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-[var(--color-text-muted)]">{label}</dt>
      <dd className="m-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">{children}</dd>
    </div>
  )
}

export default function BaselineDetail({ baselineId, onBack, onOpen, onCompare, onReplace }: BaselineDetailProps) {
  const { hasRole, isQaLead } = usePermissions()
  const { data: baseline, error, mutate } = useBaseline(baselineId)
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [asked, setAsked] = useState('')
  const [state, setState] = useState<TestBaselineItemState | ''>('')
  const [openCase, setOpenCase] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  const items = useBaselineItems(baselineId, { page, size: PAGE, search: asked || undefined, state: state || undefined })

  const back = (
    <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={onBack}>
      <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All baselines
    </button>
  )
  if (error) return <div className="space-y-3">{back}<DataUnavailable error={error} onRetry={() => void mutate()} /></div>
  if (!baseline) return <div className="space-y-3">{back}<div className="flex justify-center py-12"><LoadingSpinner /></div></div>

  const rows = items.data?.items ?? []
  const filter = (patch: () => void) => { patch(); setPage(1); setOpenCase(null) }

  return (
    <div className="space-y-4" data-baseline-detail={baseline.id}>
      {back}
      <section className="card space-y-4 p-4" aria-label={baseline.name}>
        <div className="flex flex-wrap items-start gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="m-0 text-base font-semibold text-[var(--color-text)] [overflow-wrap:anywhere]">{baseline.name}</h2>
            {baseline.description && (
              <p className="m-0 mt-1 whitespace-pre-line text-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{baseline.description}</p>
            )}
            {baseline.superseded_by_id && (
              <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]" data-baseline-replaced="">
                Replaced by{' '}
                <button type="button" className="text-[var(--color-accent-ink)] hover:underline" onClick={() => onOpen(baseline.superseded_by_id as string)}>
                  {baseline.superseded_by_name}
                </button>
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <DataExportMenu
              name="baseline" label={BASELINE_EXPORT_LABEL} menuLabel={BASELINE_EXPORT_MENU_LABEL} note={BASELINE_EXPORT_NOTE}
              failedText={BASELINE_EXPORT_FAILED} options={baselineExportOptions(baseline.id)}
            />
            <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => onCompare(baseline)}>
              <ArrowLeftRight aria-hidden="true" className="h-3.5 w-3.5" /> Compare
            </button>
            {hasRole('QA_ENGINEER') && !baseline.superseded_by_id && (
              <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => onReplace(baseline)}>
                <CopyPlus aria-hidden="true" className="h-3.5 w-3.5" /> Replace
              </button>
            )}
            {isQaLead && (
              <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => setDeleting(true)} disabled={deleting}>
                <Trash2 aria-hidden="true" className="h-3.5 w-3.5" /> Delete
              </button>
            )}
          </div>
        </div>
        {deleting && <DeleteWithReason baseline={baseline} onCancel={() => setDeleting(false)} onDeleted={onBack} />}
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 lg:grid-cols-4">
          <Fact label="Test cases">{formatNumber(baseline.item_count)}</Fact>
          <Fact label="Taken from">{sourceText(baseline)}</Fact>
          <Fact label="Release">{baseline.release_name ?? 'None'}</Fact>
          <Fact label="Created">{fmtDateTime(baseline.created_at)}{baseline.created_by_name ? ` by ${baseline.created_by_name}` : ''}</Fact>
          {baseline.supersedes_id && (
            <Fact label="Replaces">
              <button type="button" className="text-left text-[var(--color-accent-ink)] hover:underline" onClick={() => onOpen(baseline.supersedes_id as string)}>
                {baseline.supersedes_name}
              </button>
            </Fact>
          )}
          <Fact label="Content digest (SHA-256)">
            <code className="text-xs" title={baseline.content_digest} data-baseline-digest="">{baseline.content_digest.slice(0, 16)}…</code>
          </Fact>
          {baseline.source_content_digest && (
            <Fact label={SOURCE_DIGEST_LABEL}>
              <code className="text-xs" title={baseline.source_content_digest} data-baseline-source-digest="">{baseline.source_content_digest.slice(0, 16)}…</code>
            </Fact>
          )}
        </dl>
        {!baseline.digest_matches && (
          <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]" data-baseline-digest-changed="">{DIGEST_CHANGED}</p>
        )}
        <SignatureList kind="baselines" id={baseline.id} revision="" />
      </section>

      <div className="flex flex-wrap items-center gap-2" data-baseline-states="">
        <button
          type="button" aria-pressed={state === ''} onClick={() => filter(() => setState(''))}
          className={state === '' ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm'}
        >
          All {formatNumber(baseline.item_count)}
        </button>
        {ITEM_STATES.filter((name) => baseline.states[name] > 0).map((name) => (
          <button
            key={name} type="button" aria-pressed={state === name} data-baseline-state={name}
            className={state === name ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm'}
            onClick={() => filter(() => setState(name))}
          >
            {STATE_LABELS[name]} {formatNumber(baseline.states[name])}
          </button>
        ))}
        <form
          className="ml-auto flex items-center gap-2"
          onSubmit={(e) => { e.preventDefault(); filter(() => setAsked(search.trim())) }}
        >
          <input
            type="search" className="input w-64" aria-label="Search this baseline" placeholder="Search title or suite" maxLength={200} value={search}
            onChange={(e) => { setSearch(e.target.value); if (!e.target.value) filter(() => setAsked('')) }}
          />
          <button type="submit" className="btn-secondary btn-sm">Search</button>
        </form>
      </div>

      <div className="card overflow-x-auto p-0">
        {items.error ? (
          <DataUnavailable error={items.error} onRetry={() => void items.mutate()} />
        ) : !items.data ? (
          <div className="flex justify-center py-8"><LoadingSpinner /></div>
        ) : rows.length === 0 ? (
          <p className="m-0 py-8 text-center text-sm text-[var(--color-text-muted)]">No test case matches.</p>
        ) : (
          <Table density="dense" data-baseline-items="">
            <thead>
              <tr>
                <Th>Test case</Th><Th>Suite</Th><Th numeric>Frozen version</Th><Th>Status then</Th><Th>Since then</Th><Th><span className="sr-only">Difference</span></Th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => (
                <Fragment key={item.test_case_id}>
                  <tr className="table-row" data-baseline-item={item.test_case_id}>
                    <td className="td max-w-md [overflow-wrap:anywhere]">
                      {item.state === 'missing' ? item.case_title : (
                        <Link className="text-[var(--color-text)] hover:underline" to={`/test-management?tab=cases&case=${item.test_case_id}`}>{item.case_title}</Link>
                      )}
                    </td>
                    <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{item.suite_name || '—'}</td>
                    <td className="td td-num" title={item.recorded ? undefined : 'The text of this version was never saved'}>
                      v{item.case_version}{item.recorded ? '' : ' (no text)'}
                    </td>
                    <td className="td">{item.case_status ? <StatusPill status={item.case_status} map={STATUS_COLORS} /> : '—'}</td>
                    <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{sinceThen(item)}</td>
                    <td className="td whitespace-nowrap text-right">
                      {item.recorded && item.current_version && item.current_version !== item.case_version && (
                        <button
                          type="button" className={LINK_BUTTON} aria-expanded={openCase === item.test_case_id}
                          onClick={() => setOpenCase((open) => (open === item.test_case_id ? null : item.test_case_id))}
                        >
                          {openCase === item.test_case_id ? 'Hide changes' : 'Show changes'}
                        </button>
                      )}
                    </td>
                  </tr>
                  {openCase === item.test_case_id && item.current_version && (
                    <tr><td colSpan={6} className="td bg-[var(--color-bg-secondary)]">
                      <BaselineCaseDiff caseId={item.test_case_id} from={item.case_version} to={item.current_version} />
                    </td></tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </Table>
        )}
        {items.data && <Pagination page={items.data.page} pages={items.data.pages} total={items.data.total} onChange={(next) => { setPage(next); setOpenCase(null) }} />}
      </div>
    </div>
  )
}
