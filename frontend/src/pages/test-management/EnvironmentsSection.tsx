/**
 * The project's test environments (TM-5 X6), in the page above the plans: what
 * a run can be started on. Every member reads the list; `testplan.schedule`
 * (QA lead) adds, renames and deletes. A rename shows on the runs that name
 * the environment; a deleted one keeps its name on them.
 */
import { useId, useState } from 'react'
import { Pencil, Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Table, Th } from '@/components/ui/Table'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { refreshPlanRuns, useTestEnvironments } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestEnvironment, TestEnvironmentType } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import { ENVIRONMENTS_READ_ONLY, ENVIRONMENTS_TEXT, ENVIRONMENT_TYPES, NO_ENVIRONMENTS, count, environmentType } from './planRunsModel'
import { ModalWrap } from './tmUi'

const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'

interface EnvironmentFormProps {
  /** The one to change; none: a new one. */
  environment?: TestEnvironment
  onSave: (values: { name: string; type: TestEnvironmentType }) => Promise<unknown>
  onCancel?: () => void
}

function EnvironmentForm({ environment, onSave, onCancel }: EnvironmentFormProps) {
  const id = useId()
  const [name, setName] = useState(environment?.name ?? '')
  const [type, setType] = useState<TestEnvironmentType>(environment?.type ?? 'test')
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function submit() {
    setSaving(true)
    setRefusal(null)
    try {
      await onSave({ name: name.trim(), type })
      setName('')
    } catch (error) {
      setRefusal(errorSentence(error, 'The environment could not be saved. Try again.'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <form
      className="flex flex-col gap-2" data-environment-form={environment?.id ?? 'new'}
      onSubmit={(e) => { e.preventDefault(); if (!saving && name.trim()) void submit() }}
    >
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <label htmlFor={`${id}-name`} className={LABEL}>Name</label>
          <input
            id={`${id}-name`} className="input h-9 w-full" maxLength={100} value={name} placeholder="e.g. Staging, Chrome on Windows"
            autoFocus={environment !== undefined} onChange={(e) => { setName(e.target.value); setRefusal(null) }}
          />
        </div>
        <div className="w-44">
          <label htmlFor={`${id}-type`} className={LABEL}>Type</label>
          <select id={`${id}-type`} className="input h-9 w-full" value={type} onChange={(e) => setType(e.target.value as TestEnvironmentType)}>
            {ENVIRONMENT_TYPES.map((one) => <option key={one.id} value={one.id}>{one.label}</option>)}
          </select>
        </div>
        {onCancel && <button type="button" className="btn-secondary" onClick={onCancel} disabled={saving}>Cancel</button>}
        <button type="submit" className="btn-primary flex items-center gap-2" disabled={saving || !name.trim()}>
          {saving && <LoadingSpinner size="sm" />} {environment ? 'Save' : 'Add'}
        </button>
      </div>
      {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
    </form>
  )
}

/** What a delete leaves behind, said before it. */
const afterDelete = (runs: number): string =>
  runs === 0 ? 'No run names it.' : `${count(runs, 'run keeps', 'runs keep')} its name.`

export default function EnvironmentsSection({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const { can } = useMyPermissions(projectId)
  const mayEdit = can('testplan.schedule')
  const { data, error, mutate } = useTestEnvironments(projectId)
  const [editing, setEditing] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const rows = data?.items ?? []

  const refresh = () => { void mutate(); void refreshPlanRuns() }

  async function remove(environment: TestEnvironment) {
    setBusy(true)
    try {
      await testManagementService.deleteTestEnvironment(environment.id)
      toast.success(`${environment.name} deleted`)
      setDeleting(null)
      refresh()
    } catch (failed) {
      toast.error(errorSentence(failed, 'The environment could not be deleted. Try again.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <ModalWrap title="Test environments" onClose={onClose} width="max-w-3xl">
      <div className="flex flex-col gap-4" data-test-environments="">
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">{ENVIRONMENTS_TEXT}</p>
        {error && !data ? (
          <DataUnavailable error={error} onRetry={() => void mutate()} />
        ) : !data ? (
          <div className="flex justify-center py-4"><LoadingSpinner /></div>
        ) : (
          <>
            {mayEdit ? (
              <EnvironmentForm
                onSave={async (values) => {
                  const made = await testManagementService.createTestEnvironment({ project_id: projectId, ...values })
                  toast.success(`${made.name} added`)
                  refresh()
                }}
              />
            ) : (
              <p className="m-0 text-sm text-[var(--color-text-muted)]">{ENVIRONMENTS_READ_ONLY}</p>
            )}
            {rows.length === 0 ? (
              <p className="m-0 text-sm text-[var(--color-text-muted)]">{NO_ENVIRONMENTS}</p>
            ) : (
              <Table density="dense">
                <thead><tr><Th>Name</Th><Th>Type</Th><Th numeric>Runs</Th>{mayEdit && <Th numeric>Actions</Th>}</tr></thead>
                <tbody>
                  {rows.map((row) => (editing === row.id || deleting === row.id ? (
                    <tr key={row.id} className="table-row" data-test-environment={row.id}>
                      <td className="td" colSpan={4}>
                        {editing === row.id ? (
                          <EnvironmentForm
                            environment={row} onCancel={() => setEditing(null)}
                            onSave={async (values) => {
                              const saved = await testManagementService.updateTestEnvironment(row.id, values)
                              toast.success(`${saved.name} saved`)
                              setEditing(null)
                              refresh()
                            }}
                          />
                        ) : (
                          <InlineConfirm
                            message={<>Delete <strong className="[overflow-wrap:anywhere]">{row.name}</strong>? {afterDelete(row.runs)}</>}
                            confirmLabel="Delete environment" tone="danger" busy={busy} onConfirm={() => void remove(row)}
                            onCancel={() => setDeleting(null)} testId="environment-delete"
                          />
                        )}
                      </td>
                    </tr>
                  ) : (
                    <tr key={row.id} className="table-row" data-test-environment={row.id}>
                      <td className="td text-[var(--color-text)] [overflow-wrap:anywhere]">{row.name}</td>
                      <td className="td text-[var(--color-text-secondary)]">{environmentType(row.type)}</td>
                      <td className="td text-right tabular-nums text-[var(--color-text-secondary)]">{formatNumber(row.runs)}</td>
                      {mayEdit && (
                        <td className="td">
                          <div className="flex justify-end gap-1">
                            <button
                              type="button" className="btn-ghost btn-sm inline-flex items-center gap-1"
                              onClick={() => { setEditing(row.id); setDeleting(null) }}
                            >
                              <Pencil aria-hidden="true" className="h-3.5 w-3.5" /> Edit
                            </button>
                            <button
                              type="button" className="btn-ghost btn-sm inline-flex items-center gap-1"
                              onClick={() => { setDeleting(row.id); setEditing(null) }}
                            >
                              <Trash2 aria-hidden="true" className="h-3.5 w-3.5" /> Delete
                            </button>
                          </div>
                        </td>
                      )}
                    </tr>
                  )))}
                </tbody>
              </Table>
            )}
          </>
        )}
      </div>
    </ModalWrap>
  )
}
