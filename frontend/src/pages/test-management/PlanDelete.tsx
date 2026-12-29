/** TM-8 W4 — a QA lead deletes a test plan that nothing was recorded in; a plan with results is archived instead. */
import { useState } from 'react'
import { Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { usePermissions } from '@/hooks/usePermissions'
import { refreshAfterPlanDelete } from '@/hooks/useTestManagement'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlan } from '@/types/test-management'

const statusOf = (error: unknown) => (error as { response?: { status?: number } } | null)?.response?.status

/** The button, for a QA lead of the plan's project, on a plan that shows no result. */
export function PlanDeleteButton({ plan, asking, onAsk }: { plan: TestPlan; asking: boolean; onAsk: () => void }) {
  const { isQaLead } = usePermissions()
  const { holds } = useRoleInProject('QA_LEAD', plan.project_id, isQaLead)
  if (!holds || plan.executed_cases > 0) return null
  return (
    <button
      type="button" disabled={asking} onClick={onAsk}
      className="btn-secondary inline-flex flex-shrink-0 items-center gap-1 whitespace-nowrap text-xs disabled:cursor-not-allowed disabled:opacity-50"
    >
      <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
      Delete
    </button>
  )
}

/**
 * The question under the plan's buttons. The plan shows its newest run only, so
 * an earlier run can still hold results: the server refuses, its sentence takes
 * the question's place, and the plan can be archived from there.
 */
export function PlanDeletePanel({ plan, onDeleted, onChanged, onCancel }: {
  plan: TestPlan
  onDeleted: () => void
  /** The plan's status changed: the list is read again. */
  onChanged: () => void
  onCancel: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function send(request: () => Promise<unknown>, done: () => void, failed: string) {
    setBusy(true)
    try {
      await request()
      done()
    } catch (error) {
      const sentence = errorSentence(error, failed)
      if (statusOf(error) === 409 && refusal === null && plan.status !== 'archived') setRefusal(sentence)
      else toast.error(sentence)
      setBusy(false)
    }
  }
  const remove = () => send(() => testManagementService.deletePlan(plan.id), () => {
    toast.success(`${plan.name} deleted`)
    onDeleted()
    void refreshAfterPlanDelete(plan.id)
  }, 'The plan could not be deleted. Try again.')
  const archive = () => send(() => testManagementService.archivePlan(plan.id), () => {
    toast.success(`${plan.name} archived`)
    onChanged()
  }, 'The plan could not be archived. Try again.')

  if (refusal !== null) {
    return (
      <InlineConfirm
        key="refused" message={refusal} confirmLabel="Archive plan" busy={busy}
        onConfirm={() => void archive()} onCancel={onCancel} testId="plan-delete-refused"
      />
    )
  }
  return (
    <InlineConfirm
      message={<>Delete <strong className="[overflow-wrap:anywhere]">{plan.name}</strong>? Its runs and its history go with it. Its test cases stay.</>}
      confirmLabel="Delete plan" tone="danger" busy={busy} onConfirm={() => void remove()} onCancel={onCancel} testId="plan-delete"
    />
  )
}
