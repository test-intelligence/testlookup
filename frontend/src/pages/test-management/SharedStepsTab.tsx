/**
 * The Shared steps section (under More ▾, TM-6 L2): the project's shared steps
 * by name, one of them open (`?shared=<id>`, so it can be linked), and the form
 * that makes new ones.
 *
 * Every member reads. Making, changing and deleting them needs a QA engineer,
 * updating the test cases a tester, as the server asks. Off for the project,
 * the section says so and asks the server nothing.
 */
import { useState } from 'react'
import { Layers, Plus } from 'lucide-react'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Table, Th } from '@/components/ui/Table'
import { useDetailParam } from '@/components/ui/inPage/useDetailParam'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useFeatureFlagStatus } from '@/hooks/useFeatureFlags'
import { usePermissions } from '@/hooks/usePermissions'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import { refreshSharedSteps, useSharedStepsList } from '@/hooks/useSharedSteps'
import { formatNumber } from '@/utils/formatters'
import SharedStepsDetail from './SharedStepsDetail'
import SharedStepsForm from './SharedStepsForm'
import { fmtDateTime } from './format'
import {
  SHARED_EMPTY_TEXT, SHARED_EMPTY_TITLE, SHARED_INTRO, SHARED_NEED_PROJECT, SHARED_OFF_TEXT, SHARED_OFF_TITLE, usedByText,
} from './sharedStepsModel'

const ICON = <Layers className="h-10 w-10" />
const SEARCH_FROM = 11

function SharedStepsList({ projectId }: { projectId: string }) {
  const { isQaEngineer } = usePermissions()
  const engineer = useRoleInProject('QA_ENGINEER', projectId, isQaEngineer)
  const detail = useDetailParam('shared')
  const slot = useInlineSlot<'new'>()
  const [search, setSearch] = useState('')
  const { data, error, mutate } = useSharedStepsList(projectId)

  if (detail.id) return <SharedStepsDetail key={detail.id} id={detail.id} projectId={projectId} canEdit={engineer.holds} onBack={detail.close} />
  if (error && !data) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!data) return <div className="flex justify-center py-12"><LoadingSpinner /></div>
  if (slot.openKey) {
    return (
      <SharedStepsForm
        projectId={projectId} slot={slot} onClose={slot.close}
        onSaved={(made) => { slot.close(); void refreshSharedSteps(); detail.open(made.id) }}
      />
    )
  }

  const full = data.items.length >= data.max_blocks
  const create = engineer.holds ? (
    <button
      type="button" className="btn-primary flex items-center gap-2" disabled={full} onClick={() => slot.open('new')}
      title={full ? `A project has at most ${formatNumber(data.max_blocks)} sets of shared steps.` : undefined}
    >
      <Plus aria-hidden="true" className="h-4 w-4" /> New shared steps
    </button>
  ) : undefined
  if (data.items.length === 0) return <EmptyState icon={ICON} title={SHARED_EMPTY_TITLE} description={SHARED_EMPTY_TEXT} action={create} />

  const wanted = search.trim().toLowerCase()
  const rows = data.items.filter((one) => `${one.name} ${one.description ?? ''}`.toLowerCase().includes(wanted))
  return (
    <div className="space-y-4" data-shared-steps-tab="">
      <div className="flex flex-wrap items-center gap-3">
        <p className="m-0 min-w-0 flex-1 text-sm text-[var(--color-text-secondary)]">{SHARED_INTRO}</p>
        {data.items.length >= SEARCH_FROM && (
          <input
            type="search" aria-label="Search shared steps" placeholder="Search" className="input w-56" value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        )}
        {create}
      </div>
      <div className="card overflow-x-auto p-0">
        <Table density="dense">
          <thead>
            <tr><Th>Name</Th><Th numeric>Steps</Th><Th numeric>Version</Th><Th>Test cases</Th><Th>Updated</Th></tr>
          </thead>
          <tbody>
            {rows.map((one) => (
              <tr key={one.id} className="table-row cursor-pointer" data-shared-row={one.id} onClick={() => detail.open(one.id)}>
                <td className="td max-w-md [overflow-wrap:anywhere]">
                  <button
                    type="button" className="text-left font-medium text-[var(--color-text)] hover:underline"
                    onClick={(event) => { event.stopPropagation(); detail.open(one.id) }}
                  >
                    {one.name}
                  </button>
                  {one.description && <span className="block text-xs text-[var(--color-text-muted)]">{one.description}</span>}
                </td>
                <td className="td td-num">{formatNumber(one.step_count)}</td>
                <td className="td td-num">{one.version}</td>
                <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{usedByText(one)}</td>
                <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">
                  {fmtDateTime(one.updated_at)}{one.updated_by_name ? ` by ${one.updated_by_name}` : ''}
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr><td className="td text-[var(--color-text-secondary)]" colSpan={5}>No shared steps match “{search.trim()}”.</td></tr>
            )}
          </tbody>
        </Table>
      </div>
    </div>
  )
}

export default function SharedStepsTab({ projectId }: { projectId: string | null }) {
  const enabled = useFeatureFlagStatus('test_case_shared_steps')
  if (!projectId) return <EmptyState icon={ICON} title="Choose a project" description={SHARED_NEED_PROJECT} />
  if (enabled === undefined) return <div className="flex justify-center py-12"><LoadingSpinner /></div>
  if (!enabled) return <EmptyState icon={ICON} title={SHARED_OFF_TITLE} description={SHARED_OFF_TEXT} />
  return <SharedStepsList projectId={projectId} />
}
