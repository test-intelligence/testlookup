/**
 * AuditIntegrityCard — "Check of the audit records" on /settings/audit (TM-4 A4). ADMIN only, like the card above it.
 *
 * "Check now" compares every audit record with the signed checkpoints, in the worker. The card reads the answer again
 * until it is there and keeps showing the one before. Each audit table has a line, and each period that no longer
 * matches says what is wrong with it. `testlookup audit verify` prints the same answer.
 */
import { useState } from 'react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useAuditIntegrity } from '@/hooks/useAuditIntegrity'
import { auditIntegrityService } from '@/services/auditIntegrityService'
import {
  integrityLine,
  integrityRefusal,
  INTEGRITY_TEXT,
  problemPeriod,
  runningText,
  tableLine,
  tableWords,
} from './auditIntegrityModel'
import type { ProtectionTone } from './auditProtectionModel'
import { formatNumber } from '@/utils/formatters'

const INK: Record<ProtectionTone, string> = {
  plain: 'text-[var(--color-text)]',
  good: 'text-[var(--ui-success-ink)]',
  warning: 'text-[var(--ui-danger-ink)]',
}

export default function AuditIntegrityCard() {
  const { data: state, error, mutate } = useAuditIntegrity()
  const [starting, setStarting] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function check() {
    setStarting(true)
    setProblem(null)
    try {
      await mutate(await auditIntegrityService.check(), { revalidate: false })
    } catch (err: unknown) {
      setProblem(integrityRefusal(err))
      void mutate()
    } finally {
      setStarting(false)
    }
  }

  const line = state && integrityLine(state)
  const busy = starting || state?.running === true
  const said = problem ?? state?.error
  return (
    <section className="card flex flex-col gap-2" data-audit-integrity="" aria-labelledby="audit-integrity-heading">
      <div className="flex items-center justify-between gap-4">
        <h3 id="audit-integrity-heading" className="m-0 text-sm font-semibold text-[var(--color-text)]">
          {INTEGRITY_TEXT.heading}
        </h3>
        {state && (
          <button
            type="button"
            className="btn-secondary flex-shrink-0 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={busy}
            onClick={() => void check()}
          >
            {busy ? INTEGRITY_TEXT.checking : INTEGRITY_TEXT.check}
          </button>
        )}
      </div>
      <p className="m-0 text-xs text-[var(--color-text-muted)]">
        {state && !state.sealing ? INTEGRITY_TEXT.off : INTEGRITY_TEXT.explainer}
      </p>
      {line ? (
        <p className={`m-0 break-words text-sm ${INK[line.tone]}`} data-integrity-state={line.tone}>{line.text}</p>
      ) : error ? (
        <p className="m-0 text-sm text-[var(--ui-danger-ink)]">{INTEGRITY_TEXT.loadError}</p>
      ) : (
        <LoadingSpinner size="sm" />
      )}
      {state?.running && <p className="m-0 text-xs text-[var(--color-text-muted)]">{runningText(state.started_at)}</p>}
      {said && !state?.running && <p className="m-0 break-words text-xs text-[var(--ui-danger-ink)]" role="alert">{said}</p>}
      {state?.last && (
        <ul className="m-0 list-none space-y-1.5 p-0 text-xs text-[var(--color-text)]">
          {state.last.tables.map((table) => (
            <li key={table.table} data-integrity-table={table.table}>
              <span className="font-medium">{tableWords(table.table)}:</span>{' '}
              <span className={table.problem_count > 0 ? INK.warning : 'text-[var(--color-text-muted)]'}>{tableLine(table)}</span>
              {table.problems.length > 0 && (
                <ul className="m-0 mt-1 max-h-64 list-none space-y-0.5 overflow-y-auto p-0 pl-4">
                  {table.problems.map((item) => (
                    <li key={`${item.seq}-${item.problem}`}>{problemPeriod(item)}: {item.message}</li>
                  ))}
                  {table.problem_count > table.problems.length && (
                    <li>And {formatNumber(table.problem_count - table.problems.length)} more.</li>
                  )}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
