/** TM-6 L5 — where a cloned test case or test plan came from, and the button that clones one. */
import { useState } from 'react'
import useSWR from 'swr'
import { Copy } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useTestCase } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { ManagedTestCase, TestPlan } from '@/types/test-management'

/** "Cloned from Refund a card payment, version 3": the original opens beside the list. */
export function CaseClonedFrom({ caseItem, onOpenCase }: { caseItem: ManagedTestCase; onOpenCase: (caseId: string) => void }) {
  // A row of the list names the original by id alone; one case is answered with its title.
  const { data } = useTestCase(caseItem.cloned_from_title ? undefined : caseItem.id)
  const title = caseItem.cloned_from_title ?? data?.cloned_from_title
  const original = caseItem.cloned_from_id
  if (!original || !title) return null
  return (
    <p className="text-sm text-[var(--color-text-secondary)] [overflow-wrap:anywhere]" data-cloned-from="">
      Cloned from{' '}
      <button type="button" className="text-left text-[var(--color-accent-ink)] hover:underline" onClick={() => onOpenCase(original)}>{title}</button>
      {caseItem.cloned_from_version ? `, version ${caseItem.cloned_from_version}` : ''}
    </p>
  )
}

export function PlanClonedFrom({ planId }: { planId: string }) {
  const { data } = useSWR(['tm-plan', planId], () => testManagementService.getPlan(planId), { revalidateOnFocus: false })
  if (!data) return null
  return <span className="mr-auto min-w-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]" data-cloned-from="">Cloned from {data.name}</span>
}

/** One click makes the copy; `clone` answers it, `onCloned` shows it. */
export function CloneButton<Made extends ManagedTestCase | TestPlan>({ clone, onCloned, failed, done, guard = (action) => action() }: {
  clone: () => Promise<Made>
  onCloned: (made: Made) => void
  /** Said when the server gave no reason. */
  failed: string
  done: (made: Made) => string
  /** A form open beside the button is asked about first. */
  guard?: (action: () => void) => void
}) {
  const [busy, setBusy] = useState(false)
  async function run() {
    setBusy(true)
    try {
      const made = await clone()
      toast.success(done(made))
      onCloned(made)
    } catch (error) {
      toast.error(errorSentence(error, failed))
    } finally {
      setBusy(false)
    }
  }
  return (
    <button
      type="button" disabled={busy} onClick={() => guard(() => void run())}
      className="btn-secondary inline-flex flex-shrink-0 items-center gap-1 whitespace-nowrap text-xs disabled:cursor-not-allowed disabled:opacity-50"
    >
      {busy ? <LoadingSpinner size="sm" /> : <Copy className="h-3.5 w-3.5" />}
      Clone
    </button>
  )
}
