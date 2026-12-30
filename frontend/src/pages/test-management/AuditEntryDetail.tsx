/** TM-4 A1: one audit entry opened under its row: the old and new value of each field, the reason, and who signed in how. */
import type { ReactNode } from 'react'
import type { AuditLogEntry } from '@/types/test-management'
import { formatClock, formatDay } from '@/utils/formatters'
import { AUDIT_NO_VALUES, auditChanges, auditCredential, auditTransition } from './auditTabModel'
import { DiffOneSide, DiffPair } from './historyDiff'

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-2">
      <dt className="w-24 flex-shrink-0 text-[var(--color-text-muted)]">{label}</dt>
      <dd className="m-0 min-w-0 text-[var(--color-text)] [overflow-wrap:anywhere]">{children}</dd>
    </div>
  )
}

export default function AuditEntryDetail({ entry }: { entry: AuditLogEntry }) {
  const changes = auditChanges(entry)
  const status = auditTransition(entry)
  const credential = auditCredential(entry.actor_credential_kind)
  return (
    <div className="grid gap-4 px-4 py-3 text-xs lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]" data-audit-detail={entry.id}>
      <div className="flex min-w-0 flex-col gap-1.5">
        <h4 className="m-0 text-xs font-semibold text-[var(--color-text)]">What changed</h4>
        {changes.length === 0 ? (
          <p className="m-0 text-[var(--color-text-muted)]">{AUDIT_NO_VALUES}</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[var(--color-text)]" data-audit-changes="">
            {changes.map((change) => (
              change.before !== undefined && change.after !== undefined
                ? <DiffPair key={change.key} label={change.label} before={change.before} after={change.after} long={change.long} />
                : (
                  <DiffOneSide
                    key={change.key} label={change.label}
                    value={change.after ?? change.before} tone={change.after === undefined ? 'before' : 'after'}
                  />
                )
            ))}
          </ul>
        )}
      </div>
      <dl className="m-0 flex min-w-0 flex-col gap-1.5">
        <Fact label="When">{formatDay(entry.created_at)}, {formatClock(entry.created_at)}</Fact>
        {status && <Fact label="Status">{status}</Fact>}
        {entry.reason && <Fact label="Reason">{entry.reason}</Fact>}
        {entry.details && <Fact label="Details">{entry.details}</Fact>}
        {credential && <Fact label="Signed in with">{credential}</Fact>}
        <Fact label="Entry"><code>{entry.id}</code></Fact>
      </dl>
    </div>
  )
}
