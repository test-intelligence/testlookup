/**
 * TM-7 — one requirement: what it says, where it came from, what its tracker
 * said last, and every test case that links it with its last result. A person
 * with `requirement.write` edits, retires and deletes it here; a key nobody
 * added yet can be added from here with its title.
 */
import { useState } from 'react'
import { Archive, ArrowLeft, Pencil, Plus, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Table, Th } from '@/components/ui/Table'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { refreshRequirements, useRequirement, useRequirementItem } from '@/hooks/useRequirements'
import { requirementsService } from '@/services/requirementsService'
import { errorSentence } from '@/services/testCaseEditingService'
import type { RequirementMatrixItem, RequirementMatrixParams, RequirementTrackerAnswer } from '@/types/requirements'
import { formatNumber } from '@/utils/formatters'
import RequirementForm from './RequirementForm'
import { STATUS_COLORS, fmtDateTime } from './format'
import { NO_CASES_TEXT, NO_RECORD_TEXT, TRACKER_NAMES, count, countsLine, knownFrom, resultsLine, runLine, sourceText } from './requirementMatrixModel'
import { CoverageChip, Fact, OutsideLink, ResultChip } from './requirementUi'
import { linkTypeLabel } from './requirementsModel'
import { RunStatusChip } from './runUi'
import { StatusPill } from './tmUi'

interface RequirementDetailProps {
  projectId: string
  /** The normalised key. */
  requirementKey: string
  scope: Pick<RequirementMatrixParams, 'release_id' | 'baseline_id'>
  canWrite: boolean
  onBack: () => void
}

function TrackerFacts({ answer }: { answer: RequirementTrackerAnswer }) {
  const name = TRACKER_NAMES[answer.tracker] ?? answer.tracker
  return (
    <Fact label={`In ${name}, checked ${fmtDateTime(answer.checked_at)}`}>
      {answer.error ? <span className="text-[var(--color-text-secondary)]">{answer.error}</span> : (
        <span className="block space-y-0.5">
          {answer.title && <span className="block">{answer.title}</span>}
          <span className="flex flex-wrap items-center gap-x-3">
            {answer.status && <span className="text-[var(--color-text-secondary)]">{answer.status}</span>}
            <OutsideLink href={answer.url}>Open in {name}</OutsideLink>
          </span>
        </span>
      )}
    </Fact>
  )
}

function Cases({ item, measured }: { item: RequirementMatrixItem; measured: boolean }) {
  if (item.linked_cases === 0) return <p className="m-0 card px-4 py-6 text-center text-sm text-[var(--color-text-muted)]">{NO_CASES_TEXT}</p>
  return (
    <div className="card overflow-x-auto p-0">
      <Table density="dense" data-requirement-cases="">
        <thead>
          <tr>
            <Th>Test case</Th><Th>Status</Th><Th numeric>Version</Th><Th>Link</Th>
            {measured && <><Th>Last result</Th><Th>Test plan run</Th></>}
          </tr>
        </thead>
        <tbody>
          {item.cases.map((cell) => (
            <tr key={cell.test_case_id} className="table-row" data-requirement-case={cell.test_case_id}>
              <td className="td max-w-md [overflow-wrap:anywhere]">
                <Link className="text-[var(--color-text)] hover:underline" to={`/test-management?tab=cases&case=${encodeURIComponent(cell.test_case_id)}`}>{cell.title}</Link>
              </td>
              <td className="td">{cell.status ? <StatusPill status={cell.status} map={STATUS_COLORS} /> : '—'}</td>
              <td className="td td-num">{cell.version ? `v${cell.version}` : '—'}</td>
              <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{linkTypeLabel(cell.link_type)}</td>
              {measured && (
                <>
                  <td className="td"><RunStatusChip status={cell.result ?? 'not_run'} /></td>
                  <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
                    {cell.run ? (
                      <>
                        <Link className="text-[var(--color-text)] hover:underline" to={`/test-management?tab=plans&planRun=${encodeURIComponent(cell.run.id)}`}>{runLine(cell)}</Link>
                        <span className="block text-xs text-[var(--color-text-muted)]">
                          {cell.run.executed_at ? fmtDateTime(cell.run.executed_at) : 'Date not recorded'}
                          {cell.run.environments > 1 ? ` · the worst of ${formatNumber(cell.run.environments)} environments` : ''}
                        </span>
                      </>
                    ) : '—'}
                  </td>
                </>
              )}
            </tr>
          ))}
        </tbody>
      </Table>
      {item.linked_cases > item.cases.length && (
        <p className="m-0 border-t border-[var(--color-border)] px-4 py-3 text-xs text-[var(--color-text-muted)]">
          {formatNumber(item.cases.length)} of {count(item.linked_cases, 'test case')} are shown.{' '}
          <Link className="text-[var(--color-accent-ink)] hover:underline" to={`/test-management?tab=cases&requirement=${encodeURIComponent(item.normalized_key)}`}>
            Show all in Cases
          </Link>
        </p>
      )}
    </div>
  )
}

export default function RequirementDetail({ projectId, requirementKey, scope, canWrite, onBack }: RequirementDetailProps) {
  const { data, error, mutate } = useRequirementItem(projectId, requirementKey, scope)
  const item = data?.items[0]
  const { data: record } = useRequirement(item?.requirement_id)
  const [editing, setEditing] = useState(false)
  const [asking, setAsking] = useState<'retire' | 'delete' | null>(null)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  const back = (
    <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={onBack}>
      <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All requirements
    </button>
  )
  if (error && !data) return <div className="space-y-3">{back}<DataUnavailable error={error} onRetry={() => void mutate()} /></div>
  if (!data) return <div className="space-y-3">{back}<div className="flex justify-center py-12"><LoadingSpinner /></div></div>
  if (!item) {
    return (
      <div className="space-y-3">
        {back}
        <p className="m-0 card px-4 py-6 text-center text-sm text-[var(--color-text-secondary)]" data-requirement-missing="">
          {requirementKey} is not a requirement of this project{data.baseline ? ' or of this baseline' : ''}, or it is retired.
        </p>
      </div>
    )
  }

  const measured = data.results.measured
  const counts = countsLine(item.result_counts)

  async function send(what: 'retire' | 'delete') {
    if (!item?.requirement_id) return
    setBusy(true)
    setRefusal(null)
    try {
      if (what === 'retire') await requirementsService.update(item.requirement_id, { status: 'retired' })
      else await requirementsService.remove(item.requirement_id)
      toast.success(`${item.key} ${what === 'retire' ? 'retired' : 'deleted'}`)
      onBack()
      void refreshRequirements()
    } catch (failure) {
      setRefusal(errorSentence(failure, `The requirement could not be ${what === 'retire' ? 'retired' : 'deleted'}. Try again.`))
      setAsking(null)
    } finally {
      setBusy(false)
    }
  }

  if (editing) {
    return (
      <RequirementForm
        projectId={projectId} requirement={record} knownKey={record ? undefined : item.key}
        onClose={() => setEditing(false)} onSaved={() => setEditing(false)}
      />
    )
  }
  return (
    <div className="space-y-4" data-requirement-detail={item.normalized_key}>
      {back}
      <section className="card space-y-4 p-4" aria-label={item.key}>
        <div className="flex flex-wrap items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="m-0 font-mono text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">{item.key}</p>
            <h2 className="m-0 mt-0.5 text-base font-semibold text-[var(--color-text)] [overflow-wrap:anywhere]">{item.title || item.key}</h2>
            {record?.description && (
              <p className="m-0 mt-1 whitespace-pre-line text-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{record.description}</p>
            )}
          </div>
          {canWrite && (
            <div className="flex flex-wrap items-center gap-2">
              {item.requirement_id ? (
                <>
                  <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => setEditing(true)} disabled={!record}>
                    <Pencil aria-hidden="true" className="h-3.5 w-3.5" /> Edit
                  </button>
                  <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => { setRefusal(null); setAsking('retire') }} disabled={asking !== null}>
                    <Archive aria-hidden="true" className="h-3.5 w-3.5" /> Retire
                  </button>
                  {item.linked_cases === 0 && (
                    <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => { setRefusal(null); setAsking('delete') }} disabled={asking !== null}>
                      <Trash2 aria-hidden="true" className="h-3.5 w-3.5" /> Delete
                    </button>
                  )}
                </>
              ) : (
                <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => setEditing(true)}>
                  <Plus aria-hidden="true" className="h-3.5 w-3.5" /> Add details
                </button>
              )}
            </div>
          )}
        </div>
        {asking && (
          <InlineConfirm
            message={asking === 'retire'
              ? <>Retire <strong className="[overflow-wrap:anywhere]">{item.key}</strong>? It keeps its links, is no longer counted, and can be restored.</>
              : <>Delete <strong className="[overflow-wrap:anywhere]">{item.key}</strong>? This cannot be undone.</>}
            confirmLabel={asking === 'retire' ? 'Retire' : 'Delete'} tone={asking === 'delete' ? 'danger' : 'default'} busy={busy}
            onConfirm={() => void send(asking)} onCancel={() => setAsking(null)}
          />
        )}
        {refusal && <p role="alert" className="mt-0 text-sm text-[var(--ui-danger-ink)]" data-requirement-refusal="">{refusal}</p>}
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 lg:grid-cols-4">
          <Fact label="Coverage"><CoverageChip state={item.coverage} /></Fact>
          {measured && item.result && (
            <Fact label="Result">
              <ResultChip state={item.result} />
              {counts && <span className="ml-2 text-xs text-[var(--color-text-muted)]">{counts}</span>}
            </Fact>
          )}
          <Fact label="Known from">{item.source ? sourceText(item.source) : knownFrom(item.sources)}</Fact>
          {record && (
            <Fact label="Added">{fmtDateTime(record.created_at)}{record.created_by_name ? ` by ${record.created_by_name}` : ''}</Fact>
          )}
          {item.external_url && <Fact label="Link"><OutsideLink href={item.external_url}>{item.external_url}</OutsideLink></Fact>}
          {item.tracker && <TrackerFacts answer={item.tracker} />}
        </dl>
        {!item.requirement_id && <p className="mt-0 text-sm text-[var(--color-text-secondary)]">{NO_RECORD_TEXT}</p>}
      </section>
      {(data.release || data.baseline) && (
        <p className="mt-0 text-sm text-[var(--color-text-secondary)]" data-requirement-scope="">{resultsLine(data)}</p>
      )}
      <Cases item={item} measured={measured} />
    </div>
  )
}
