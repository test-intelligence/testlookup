/** TM-7 — the retired requirements of a project: they keep their links, count nowhere, and can be restored or deleted. */
import { useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { refreshRequirements, useRetiredRequirements } from '@/hooks/useRequirements'
import { requirementsService } from '@/services/requirementsService'
import { errorSentence } from '@/services/testCaseEditingService'
import type { RequirementListRow } from '@/types/requirements'
import { formatNumber } from '@/utils/formatters'
import { fmtDateTime } from './format'
import { PAGE, RETIRED_NONE, RETIRED_TEXT } from './requirementMatrixModel'

const LINK_BUTTON = 'text-xs text-[var(--color-accent-ink)] hover:underline disabled:opacity-50'

export default function RetiredRequirements({ projectId, canWrite, onBack }: { projectId: string; canWrite: boolean; onBack: () => void }) {
  const [page, setPage] = useState(1)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const { data, error, mutate } = useRetiredRequirements(projectId, page, PAGE)

  async function send(row: RequirementListRow, what: 'restore' | 'delete') {
    setBusy(true)
    try {
      if (what === 'restore') await requirementsService.update(row.id, { status: 'active' })
      else await requirementsService.remove(row.id)
      toast.success(`${row.key} ${what === 'restore' ? 'restored' : 'deleted'}`)
      setDeleting(null)
      if (data?.items.length === 1 && page > 1) setPage(page - 1)
      await refreshRequirements()
    } catch (failure) {
      toast.error(errorSentence(failure, `The requirement could not be ${what === 'restore' ? 'restored' : 'deleted'}. Try again.`))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4" data-requirements-retired="">
      <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={onBack}>
        <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All requirements
      </button>
      <p className="mt-0 text-sm text-[var(--color-text-secondary)]">{RETIRED_TEXT}</p>
      {error && !data ? (
        <DataUnavailable error={error} onRetry={() => void mutate()} />
      ) : !data ? (
        <div className="flex justify-center py-12"><LoadingSpinner /></div>
      ) : data.total === 0 ? (
        <p className="m-0 card px-4 py-6 text-center text-sm text-[var(--color-text-muted)]">{RETIRED_NONE}</p>
      ) : (
        <div className="card overflow-x-auto p-0">
          <Table density="dense">
            <thead>
              <tr>
                <Th>Requirement</Th><Th numeric>Test cases</Th><Th>Last changed</Th>
                {canWrite && <Th><span className="sr-only">Actions</span></Th>}
              </tr>
            </thead>
            <tbody>
              {data.items.map((row) => (
                <tr key={row.id} className="table-row" data-retired-requirement={row.normalized_key}>
                  <td className="td max-w-xl [overflow-wrap:anywhere]">
                    <span className="block font-mono text-xs text-[var(--color-text)]">{row.key}</span>
                    {row.title && <span className="block text-[var(--color-text-secondary)]">{row.title}</span>}
                    {deleting === row.id && (
                      <div className="mt-2">
                        <InlineConfirm
                          message={<>Delete <strong>{row.key}</strong>? This cannot be undone.</>} confirmLabel="Delete" tone="danger" busy={busy}
                          onConfirm={() => void send(row, 'delete')} onCancel={() => setDeleting(null)}
                        />
                      </div>
                    )}
                  </td>
                  <td className="td td-num">{formatNumber(row.linked_cases)}</td>
                  <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{fmtDateTime(row.updated_at)}</td>
                  {canWrite && (
                    <td className="td whitespace-nowrap text-right">
                      <span className="inline-flex items-center gap-3">
                        <button type="button" className={LINK_BUTTON} disabled={busy} onClick={() => void send(row, 'restore')}>Restore</button>
                        {row.linked_cases === 0 && (
                          <button type="button" className={LINK_BUTTON} disabled={busy} onClick={() => setDeleting(row.id)}>Delete</button>
                        )}
                      </span>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination page={data.page} pages={data.pages} total={data.total} onChange={setPage} />
        </div>
      )}
    </div>
  )
}
