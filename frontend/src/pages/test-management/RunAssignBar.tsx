/**
 * Assign the test cases of a run (TM-5 X5), above the run's list: the ticked
 * ones, one suite or all of them, to a member who may record results, or to
 * nobody. For a QA lead (`testplan.schedule`) on an open run. The person gets
 * one notification in the bell, however many test cases it is.
 */
import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { refreshPlanRuns, usePlanRunAssignOptions } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlanRunAssignInput } from '@/types/test-management'
import { ASSIGN_MAX, NO_SUITE, TICK_TEXT, assignedText, count, wholeRunText } from './planRunsModel'

const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'
const NOBODY = 'nobody'
/** A suite is chosen by its place in the list: its name is the reader's own text, and one of them has none. */
type Covers = 'run' | 'cases' | `suite:${number}`

interface RunAssignBarProps {
  runId: string
  /** The ticked test cases. */
  chosen: ReadonlySet<string>
  /** Every test case of the run. */
  total: number
  onClose: () => void
  /** After an assignment: nothing is ticked any more. */
  onAssigned: () => void
  /** The server said no, in this sentence: the run may have changed. */
  onRefused: (sentence: string) => void
}

export default function RunAssignBar({ runId, chosen, total, onClose, onAssigned, onRefused }: RunAssignBarProps) {
  const id = useId()
  const { data, error, mutate } = usePlanRunAssignOptions(runId)
  const [picked, setPicked] = useState<Covers | null>(null)
  const [person, setPerson] = useState('')
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  // Until the reader picks: the ticked ones while there are any, else the whole run.
  const covers: Covers = picked === 'cases' && chosen.size === 0 ? 'run' : picked ?? (chosen.size > 0 ? 'cases' : 'run')
  const tooMany = covers === 'cases' && chosen.size > ASSIGN_MAX

  function body(): TestPlanRunAssignInput {
    const assignee = { assignee_id: person === NOBODY ? null : person }
    if (covers === 'cases') return { ...assignee, scope: 'cases', run_item_ids: [...chosen] }
    if (covers === 'run') return { ...assignee, scope: 'run' }
    return { ...assignee, scope: 'suite', suite_name: data?.suites[Number(covers.slice('suite:'.length))]?.suite_name ?? null }
  }

  async function assign() {
    setBusy(true)
    setRefusal(null)
    try {
      toast.success(assignedText(await testManagementService.assignPlanRunCases(runId, body())))
      setPicked(null)
      onAssigned()
      void refreshPlanRuns()
    } catch (failed) {
      const sentence = errorSentence(failed, 'The test cases could not be assigned. Try again.')
      setRefusal(sentence)
      onRefused(sentence)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card p-4" aria-label="Assign test cases" data-plan-run-assign="">
      {error && !data ? (
        <DataUnavailable error={error} onRetry={() => void mutate()} />
      ) : !data ? (
        <div className="flex justify-center py-2"><LoadingSpinner size="sm" /></div>
      ) : (
        <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); if (!busy && person && !tooMany) void assign() }}>
          <div className="flex flex-wrap items-end gap-3">
            <div className="w-72">
              <label htmlFor={`${id}-covers`} className={LABEL}>Assign</label>
              <select
                id={`${id}-covers`} className="input w-full" value={covers} disabled={busy}
                onChange={(e) => { setPicked(e.target.value as Covers); setRefusal(null) }}
              >
                {chosen.size > 0 && <option value="cases">{count(chosen.size, 'ticked test case')}</option>}
                <option value="run">{wholeRunText(total)}</option>
                {data.suites.length > 1 && (
                  <optgroup label="One suite">
                    {data.suites.map((suite, index) => (
                      <option key={suite.suite_name ?? ''} value={`suite:${index}`}>
                        {suite.suite_name ?? NO_SUITE} ({count(suite.cases, 'test case')})
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>
            </div>
            <div className="w-64">
              <label htmlFor={`${id}-person`} className={LABEL}>To</label>
              <select
                id={`${id}-person`} className="input w-full" value={person} disabled={busy}
                onChange={(e) => { setPerson(e.target.value); setRefusal(null) }}
              >
                <option value="">Choose a person</option>
                <option value={NOBODY}>Nobody</option>
                {data.people.map((one) => <option key={one.id} value={one.id}>{one.name}</option>)}
              </select>
            </div>
            <button type="submit" className="btn-primary flex items-center gap-2" disabled={busy || !person || tooMany}>
              {busy && <LoadingSpinner size="sm" />} Assign
            </button>
            <button type="button" className="btn-secondary" onClick={onClose} disabled={busy}>Done</button>
          </div>
          {tooMany && <p className="m-0 text-sm text-[var(--ui-danger-ink)]">Tick at most {count(ASSIGN_MAX, 'test case')}, or assign a suite.</p>}
          {refusal ? (
            <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>
          ) : (
            <p className="m-0 text-xs text-[var(--color-text-muted)]">{TICK_TEXT}</p>
          )}
        </form>
      )}
    </section>
  )
}
