/**
 * TM-6 L2 — one set of shared steps: the steps as they are now, the test cases
 * that have them and at which version, and the versions. The test cases at an
 * older version are chosen already; one button takes them to the newest.
 */
import { Fragment, useState } from 'react'
import { ArrowLeft, Pencil, RefreshCw, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Table, Th } from '@/components/ui/Table'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { InlineRowSection } from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { usePermissions } from '@/hooks/usePermissions'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import { refreshSharedSteps, useSharedStepsDetail, useSharedStepsVersions } from '@/hooks/useSharedSteps'
import { refreshTestCases } from '@/hooks/useTestManagement'
import { sharedStepsService } from '@/services/sharedStepsService'
import { errorSentence, testCaseEditingService } from '@/services/testCaseEditingService'
import type { SharedStepsDetail as Detail } from '@/types/test-library'
import type { TestCaseBulkResponse, TestStep } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import SharedStepsForm from './SharedStepsForm'
import { STATUS_COLORS, fmtDateTime } from './format'
import { NOT_DELETED, NOT_UPDATED, count, deletedText, hasText, notUpdated, updateRequests, type NotUpdated } from './sharedStepsModel'
import { StatusPill } from './tmUi'

const HEADING = 'm-0 text-sm font-semibold text-[var(--color-text)]'

function StepList({ steps }: { steps: readonly TestStep[] }) {
  return (
    <ol className="m-0 list-none space-y-1.5 pl-0">
      {steps.map((step) => (
        <li key={step.step_number} className="flex gap-2 text-sm [overflow-wrap:anywhere]" data-shared-step={step.step_number}>
          <span className="w-6 shrink-0 text-[var(--color-text-muted)]">{step.step_number}.</span>
          <span className="min-w-0 whitespace-pre-line text-[var(--color-text)]">
            {step.action}
            {step.expected_result && <span className="block text-xs text-[var(--color-text-secondary)]">Expected: {step.expected_result}</span>}
          </span>
        </li>
      ))}
    </ol>
  )
}

function TestCases({ shared, canUpdate }: { shared: Detail; canUpdate: boolean }) {
  /** Those the reader took out; the others at an older version are updated. */
  const [left, setLeft] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [kept, setKept] = useState<NotUpdated[]>([])
  const older = shared.test_cases.filter((one) => one.outdated)
  const chosen = older.filter((one) => !left.has(one.id))

  async function update() {
    setBusy(true)
    setProblem(null)
    const answers: TestCaseBulkResponse[] = []
    try {
      for (const versions of updateRequests(chosen)) {
        answers.push(await testCaseEditingService.bulkUpdate({
          project_id: shared.project_id, action: 'update_shared_steps', shared_block_id: shared.id,
          case_ids: Object.keys(versions), expected_versions: versions,
        }))
      }
    } catch (error) {
      setProblem(errorSentence(error, NOT_UPDATED))
    }
    const changed = answers.reduce((sum, answer) => sum + answer.changed, 0)
    if (changed > 0) toast.success(`${count(changed, 'test case')} updated to version ${shared.version}`)
    setKept(notUpdated(shared.test_cases, answers))
    if (answers.length > 0) await Promise.all([refreshSharedSteps(), refreshTestCases()])
    setBusy(false)
  }

  const toggle = (id: string) => setLeft((was) => {
    const next = new Set(was)
    if (!next.delete(id)) next.add(id)
    return next
  })

  return (
    <section className="flex flex-col gap-3" aria-label="Test cases" data-shared-cases="">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className={HEADING}>Test cases</h3>
        {older.length > 0 && (
          <span className="text-sm text-[var(--color-text-secondary)]">
            {count(older.length, 'test case has', 'test cases have')} an older version.
          </span>
        )}
        {older.length > 0 && canUpdate && (
          <button
            type="button" className="btn-primary btn-sm ml-auto inline-flex items-center gap-1.5" disabled={busy || chosen.length === 0}
            onClick={() => void update()}
          >
            {busy ? <LoadingSpinner size="sm" /> : <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" />}
            {chosen.length === 0 ? `Update to version ${shared.version}` : `Update ${count(chosen.length, 'test case')} to version ${shared.version}`}
          </button>
        )}
      </div>
      {problem && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]">{problem}</p>}
      {kept.length > 0 && (
        <div role="alert" className="flex flex-col gap-1 text-sm text-[var(--color-text-secondary)]" data-shared-not-updated="">
          <p className="m-0">Not updated:</p>
          <ul className="m-0 list-disc space-y-0.5 pl-5">
            {kept.map((one) => <li key={one.id} className="[overflow-wrap:anywhere]"><span className="text-[var(--color-text)]">{one.title}</span>: {one.reason}</li>)}
          </ul>
        </div>
      )}
      {shared.used_by === 0 ? (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">No test case uses them yet. Edit a test case and choose them under its steps.</p>
      ) : (
        <div className="card overflow-x-auto p-0">
          <Table density="dense">
            <thead>
              <tr>
                {older.length > 0 && canUpdate && <Th className="w-10"><span className="sr-only">Update</span></Th>}
                <Th>Test case</Th><Th>Status</Th><Th>Has</Th>
              </tr>
            </thead>
            <tbody>
              {shared.test_cases.map((one) => (
                <tr key={one.id} className="table-row" data-shared-case={one.id}>
                  {older.length > 0 && canUpdate && (
                    <td className="td">
                      {one.outdated && (
                        <input
                          type="checkbox" className="accent-[var(--color-accent)]" aria-label={`Update ${one.title}`} disabled={busy}
                          checked={!left.has(one.id)} onChange={() => toggle(one.id)}
                        />
                      )}
                    </td>
                  )}
                  <td className="td [overflow-wrap:anywhere]">
                    <Link className="text-[var(--color-text)] hover:underline" to={`/test-management?tab=cases&case=${one.id}`}>{one.title}</Link>
                  </td>
                  <td className="td"><StatusPill status={one.status} map={STATUS_COLORS} /></td>
                  <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">{hasText(one.uses_versions)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
          {shared.used_by > shared.test_cases.length && (
            <p className="m-0 p-3 text-xs text-[var(--color-text-muted)]">The first {formatNumber(shared.test_cases.length)} of {formatNumber(shared.used_by)} test cases.</p>
          )}
        </div>
      )}
    </section>
  )
}

function Versions({ id }: { id: string }) {
  const { data, error, mutate } = useSharedStepsVersions(id)
  const [open, setOpen] = useState<number | null>(null)
  let body
  if (error && !data) body = <DataUnavailable error={error} onRetry={() => void mutate()} />
  else if (!data) body = <LoadingSpinner size="sm" />
  else {
    body = (
      <div className="card overflow-x-auto p-0">
        <Table density="dense">
          <thead><tr><Th>Version</Th><Th>Saved</Th><Th>What changed</Th><Th numeric>Steps</Th></tr></thead>
          <tbody>
            {data.map((one) => (
              <Fragment key={one.version}>
                <tr className="table-row" data-shared-version={one.version}>
                  <td className="td">
                    <button
                      type="button" className="font-mono text-[var(--color-accent-ink)] hover:underline" aria-expanded={open === one.version}
                      title={open === one.version ? 'Hide its steps' : 'Show its steps'} onClick={() => setOpen(open === one.version ? null : one.version)}
                    >
                      v{one.version}
                    </button>
                  </td>
                  <td className="td whitespace-nowrap text-[var(--color-text-secondary)]">
                    {fmtDateTime(one.created_at)}{one.changed_by_name ? ` by ${one.changed_by_name}` : ''}
                  </td>
                  <td className="td [overflow-wrap:anywhere]">{one.change_summary ?? '—'}</td>
                  <td className="td td-num">{formatNumber(one.steps.length)}</td>
                </tr>
                {open === one.version && <InlineRowSection colSpan={4}><StepList steps={one.steps} /></InlineRowSection>}
              </Fragment>
            ))}
          </tbody>
        </Table>
        {data.length > 0 && data.length < data[0].version && (
          <p className="m-0 p-3 text-xs text-[var(--color-text-muted)]">The newest {formatNumber(data.length)} of {formatNumber(data[0].version)} versions.</p>
        )}
      </div>
    )
  }
  return <section className="flex flex-col gap-3" aria-label="Versions"><h3 className={HEADING}>Versions</h3>{body}</section>
}

export default function SharedStepsDetail({ id, projectId, canEdit, onBack }: {
  id: string
  projectId: string
  /** Change and delete them. */
  canEdit: boolean
  onBack: () => void
}) {
  const { hasRole } = usePermissions()
  const tester = useRoleInProject('TESTER', projectId, hasRole('TESTER'))
  const { data: shared, error, mutate } = useSharedStepsDetail(id)
  const slot = useInlineSlot<'edit'>()
  const [asking, setAsking] = useState(false)
  const [deleting, setDeleting] = useState(false)

  const back = (
    <button type="button" className="btn-ghost btn-sm inline-flex items-center gap-1.5" onClick={() => slot.guard(onBack)}>
      <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All shared steps
    </button>
  )
  if (error && !shared) return <div className="space-y-3">{back}<DataUnavailable error={error} onRetry={() => void mutate()} /></div>
  if (!shared) return <div className="space-y-3">{back}<div className="flex justify-center py-12"><LoadingSpinner /></div></div>

  async function remove(name: string) {
    setDeleting(true)
    try {
      const gone = await sharedStepsService.remove(id)
      toast.success(deletedText(name, gone.test_cases))
      onBack()
      void refreshSharedSteps(id)
      void refreshTestCases()
    } catch (refused) {
      toast.error(errorSentence(refused, NOT_DELETED))
      setDeleting(false)
      setAsking(false)
    }
  }

  return (
    <div className="space-y-4" data-shared-steps-detail={shared.id}>
      {back}
      {slot.openKey === 'edit' ? (
        <SharedStepsForm
          projectId={shared.project_id} saved={shared} slot={slot} onClose={slot.close}
          onSaved={(now) => { slot.close(); void mutate(now, { revalidate: false }); void refreshSharedSteps() }}
        />
      ) : (
        <section className="card space-y-4 p-4" aria-label={shared.name}>
          <div className="flex flex-wrap items-start gap-3">
            <div className="min-w-0 flex-1">
              <h2 className="m-0 text-base font-semibold text-[var(--color-text)] [overflow-wrap:anywhere]">{shared.name}</h2>
              {shared.description && <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{shared.description}</p>}
              <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)]">
                Version {shared.version}, updated {fmtDateTime(shared.updated_at)}{shared.updated_by_name ? ` by ${shared.updated_by_name}` : ''}
              </p>
            </div>
            {canEdit && (
              <div className="flex items-center gap-2">
                <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" onClick={() => slot.open('edit')}>
                  <Pencil aria-hidden="true" className="h-3.5 w-3.5" /> Edit
                </button>
                <button type="button" className="btn-secondary flex items-center gap-1.5 text-xs" disabled={asking} onClick={() => setAsking(true)}>
                  <Trash2 aria-hidden="true" className="h-3.5 w-3.5" /> Delete
                </button>
              </div>
            )}
          </div>
          {asking && (
            <InlineConfirm
              message={(
                <>
                  Delete <strong className="[overflow-wrap:anywhere]">{shared.name}</strong>?
                  {shared.used_by > 0 && ` ${count(shared.used_by, 'test case keeps', 'test cases keep')} the steps, and no other test case can add them.`}
                </>
              )}
              confirmLabel="Delete" tone="danger" busy={deleting} testId="shared-steps-delete"
              onConfirm={() => void remove(shared.name)} onCancel={() => setAsking(false)}
            />
          )}
          <StepList steps={shared.steps} />
        </section>
      )}
      <TestCases shared={shared} canUpdate={tester.holds && slot.openKey === null} />
      <Versions id={shared.id} />
    </div>
  )
}
