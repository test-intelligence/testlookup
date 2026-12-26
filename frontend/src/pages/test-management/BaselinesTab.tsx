/**
 * The Baselines section (under More ▾, TM-3 V3): the project's baselines,
 * newest first; one of them open (`?baseline=<id>`, so it can be linked);
 * two of them compared; and the form that makes a new one.
 *
 * Every member reads. New baseline and Replace need QA engineer, Delete a QA
 * lead with a reason, as the server asks. Off for the project, the section
 * says so and asks the server nothing.
 */
import { useState } from 'react'
import { ArrowLeftRight, Bookmark, Plus } from 'lucide-react'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { useDetailParam } from '@/components/ui/inPage/useDetailParam'
import { useFeatureFlagStatus } from '@/hooks/useFeatureFlags'
import { usePermissions } from '@/hooks/usePermissions'
import { useBaselines } from '@/hooks/useTestManagement'
import { formatNumber } from '@/utils/formatters'
import BaselineCompare from './BaselineCompare'
import BaselineCreateForm from './BaselineCreateForm'
import BaselineDetail from './BaselineDetail'
import {
  BASELINES_EMPTY_TEXT,
  BASELINES_EMPTY_TITLE,
  BASELINES_INTRO,
  BASELINES_NEED_PROJECT,
  BASELINES_OFF_TEXT,
  BASELINES_OFF_TITLE,
  sourceText,
} from './baselinesModel'
import { fmtDateTime } from './format'

const ICON = <Bookmark className="h-10 w-10" />
const PAGE = 20

function BaselineList({ projectId }: { projectId: string }) {
  const { hasRole } = usePermissions()
  const canCreate = hasRole('QA_ENGINEER')
  const detail = useDetailParam('baseline')
  const [page, setPage] = useState(1)
  /** null = no form; `replaces` names the baseline the new one takes the place of. */
  const [form, setForm] = useState<{ replaces: { id: string; name: string } | null } | null>(null)
  const [pair, setPair] = useState<{ from: string; to: string } | null>(null)
  const { data, error, mutate } = useBaselines(projectId, page, PAGE)
  // The pickers offer every baseline, not one page of the list.
  const all = useBaselines(pair ? projectId : null, 1, 200)

  if (pair) {
    return (
      <BaselineCompare
        options={all.data?.items ?? []} from={pair.from} to={pair.to}
        onChange={(from, to) => setPair({ from, to })} onBack={() => setPair(null)}
      />
    )
  }
  if (form) {
    return (
      <BaselineCreateForm
        projectId={projectId} replaces={form.replaces} onClose={() => setForm(null)}
        onCreated={(made) => { setForm(null); setPage(1); detail.open(made.id) }}
      />
    )
  }
  if (detail.id) {
    return (
      <BaselineDetail
        key={detail.id} baselineId={detail.id} onBack={detail.close} onOpen={detail.open}
        onCompare={(baseline) => setPair(
          // From the one it replaced when there is one: the question is usually what changed since.
          baseline.supersedes_id ? { from: baseline.supersedes_id, to: baseline.id } : { from: baseline.id, to: baseline.superseded_by_id ?? '' },
        )}
        onReplace={(baseline) => setForm({ replaces: { id: baseline.id, name: baseline.name } })}
      />
    )
  }
  if (error && !data) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!data) return <div className="flex justify-center py-12"><LoadingSpinner /></div>

  const create = canCreate ? (
    <button type="button" className="btn-primary flex items-center gap-2" onClick={() => setForm({ replaces: null })}>
      <Plus aria-hidden="true" className="h-4 w-4" /> New baseline
    </button>
  ) : undefined
  if (data.total === 0) {
    return <EmptyState icon={ICON} title={BASELINES_EMPTY_TITLE} description={BASELINES_EMPTY_TEXT} action={create} />
  }
  return (
    <div className="space-y-4" data-baselines="">
      <div className="flex flex-wrap items-center gap-3">
        <p className="m-0 min-w-0 flex-1 text-sm text-[var(--color-text-secondary)]">{BASELINES_INTRO}</p>
        {data.total > 1 && (
          <button
            type="button" className="btn-secondary flex items-center gap-2"
            onClick={() => setPair({ from: data.items[1]?.id ?? '', to: data.items[0]?.id ?? '' })}
          >
            <ArrowLeftRight aria-hidden="true" className="h-4 w-4" /> Compare
          </button>
        )}
        {create}
      </div>
      <div className="card overflow-x-auto p-0">
        <Table density="dense">
          <thead>
            <tr><Th>Name</Th><Th>Release</Th><Th>Taken from</Th><Th numeric>Test cases</Th><Th>Created</Th></tr>
          </thead>
          <tbody>
            {data.items.map((baseline) => (
              <tr key={baseline.id} className="table-row cursor-pointer" data-baseline-row={baseline.id} onClick={() => detail.open(baseline.id)}>
                <td className="td max-w-sm [overflow-wrap:anywhere]">
                  <button
                    type="button" className="text-left font-medium text-[var(--color-text)] hover:underline"
                    onClick={(e) => { e.stopPropagation(); detail.open(baseline.id) }}
                  >
                    {baseline.name}
                  </button>
                  {baseline.superseded_by_name && (
                    <span className="block text-xs text-[var(--color-text-muted)]">Replaced by {baseline.superseded_by_name}</span>
                  )}
                </td>
                <td className="td [overflow-wrap:anywhere]">{baseline.release_name ?? '—'}</td>
                <td className="td max-w-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{sourceText(baseline)}</td>
                <td className="td td-num">{formatNumber(baseline.item_count)}</td>
                <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">
                  {fmtDateTime(baseline.created_at)}{baseline.created_by_name ? ` by ${baseline.created_by_name}` : ''}
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
        <Pagination page={data.page} pages={data.pages} total={data.total} onChange={setPage} />
      </div>
    </div>
  )
}

export default function BaselinesTab({ projectId }: { projectId: string | null }) {
  const enabled = useFeatureFlagStatus('test_baselines')
  if (!projectId) return <EmptyState icon={ICON} title="Choose a project" description={BASELINES_NEED_PROJECT} />
  if (enabled === undefined) return <div className="flex justify-center py-12"><LoadingSpinner /></div>
  if (!enabled) return <EmptyState icon={ICON} title={BASELINES_OFF_TITLE} description={BASELINES_OFF_TEXT} />
  return <BaselineList projectId={projectId} />
}
