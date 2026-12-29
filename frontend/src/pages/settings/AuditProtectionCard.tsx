/**
 * AuditProtectionCard — "Protection in the database" on /settings/audit (TM-4 A6). ADMIN only: the page renders it for
 * an administrator, so nobody else requests the state.
 *
 * What the database enforces right now, not what was last chosen: the protection can be switched off in the database
 * itself, and the card says so. "Turn off" asks for the reason first. A refusal is the server's sentence, in the card.
 */
import { useState } from 'react'
import toast from 'react-hot-toast'
import TransitionReasonDialog from '@/components/testManagement/TransitionReasonDialog'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useAuditProtection } from '@/hooks/useAuditProtection'
import { auditProtectionService } from '@/services/auditProtectionService'
import { offersOn, protectionLine, protectionRefusal, PROTECTION_TEXT, type ProtectionTone } from './auditProtectionModel'

const INK: Record<ProtectionTone, string> = {
  plain: 'text-[var(--color-text)]',
  good: 'text-[var(--ui-success-ink)]',
  warning: 'text-[var(--ui-warning-ink)]',
}

export default function AuditProtectionCard() {
  const { data: state, error, mutate } = useAuditProtection()
  const [asking, setAsking] = useState(false)
  const [saving, setSaving] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function turn(enabled: boolean, reason?: string) {
    setSaving(true)
    setProblem(null)
    try {
      await mutate(await auditProtectionService.turn(enabled, reason), { revalidate: false })
      setAsking(false)
      toast.success(enabled ? PROTECTION_TEXT.isOn : PROTECTION_TEXT.isOff)
    } catch (err: unknown) {
      setProblem(protectionRefusal(err))
    } finally {
      setSaving(false)
    }
  }

  const line = state && protectionLine(state)
  const turnsOn = state !== undefined && offersOn(state)
  return (
    <section className="card flex flex-col gap-2" data-audit-protection="" aria-labelledby="audit-protection-heading">
      <div className="flex items-center justify-between gap-4">
        <h3 id="audit-protection-heading" className="m-0 text-sm font-semibold text-[var(--color-text)]">
          {PROTECTION_TEXT.heading}
        </h3>
        {state && (
          <button
            type="button"
            className="btn-secondary flex-shrink-0 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={saving || asking}
            onClick={() => {
              setProblem(null)
              if (turnsOn) void turn(true)
              else setAsking(true)
            }}
          >
            {saving && !asking ? PROTECTION_TEXT.working : turnsOn ? PROTECTION_TEXT.turnOn : PROTECTION_TEXT.turnOff}
          </button>
        )}
      </div>
      <p className="m-0 text-xs text-[var(--color-text-muted)]">{PROTECTION_TEXT.explainer}</p>
      {line ? (
        <p className={`m-0 break-words text-sm ${INK[line.tone]}`} data-protection-state={state.status}>{line.text}</p>
      ) : error ? (
        <p className="m-0 text-sm text-[var(--ui-danger-ink)]">{PROTECTION_TEXT.loadError}</p>
      ) : (
        <LoadingSpinner size="sm" />
      )}
      {problem && <p className="m-0 break-words text-xs text-[var(--ui-danger-ink)]" role="alert">{problem}</p>}
      {asking && (
        <TransitionReasonDialog
          title={PROTECTION_TEXT.offTitle}
          description={PROTECTION_TEXT.offAbout}
          confirmLabel={PROTECTION_TEXT.turnOff}
          placeholder={PROTECTION_TEXT.offReason}
          busy={saving}
          onCancel={() => setAsking(false)}
          onConfirm={(reason) => turn(false, reason)}
        />
      )}
    </section>
  )
}
