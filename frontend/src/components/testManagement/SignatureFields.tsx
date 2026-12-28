/**
 * Sign a decision (TM-4 A5): what the signature means, and the password or the
 * authenticator code of the person who is signed in. Part of the form that
 * makes the decision; renders nothing in a project that does not require it.
 */
import { clsx } from 'clsx'
import { useId } from 'react'
import { useMfaStatus } from '@/hooks/useMfaStatus'
import { useAuthStore } from '@/store/authStore'
import type { SignatureMeaning, SignatureMethod } from '@/types/test-management'
import { MEANING_LABELS, METHOD_LABELS, meaningsFor } from './signatureModel'
import type { Signing } from './useSigning'

const LABEL = 'block text-xs font-medium text-[var(--color-text-secondary)]'

interface SignatureFieldsProps {
  signing: Signing
  disabled?: boolean
  /** Enter in the password or code field sends the form. */
  onEnter: () => void
  className?: string
}

export default function SignatureFields({ signing, disabled = false, onEnter, className }: SignatureFieldsProps) {
  const id = useId()
  const user = useAuthStore((s) => s.user)
  const { data: factor } = useMfaStatus(signing.required)
  if (!signing.required) return null
  const { draft, change } = signing
  const code = draft.method === 'totp'
  // A code can be offered only to an account that has an authenticator; it stays offered while that is not known.
  const offersCode = factor?.enabled !== false

  return (
    <fieldset disabled={disabled} className={clsx('min-w-0 rounded-md border border-[var(--color-border)] p-3', className)} data-signature-fields="">
      <legend className="px-1 text-xs font-semibold text-[var(--color-text)]">Electronic signature</legend>
      <p className="m-0 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">
        This project requires your signature. You are signing as{' '}
        <strong className="text-[var(--color-text)]">{user?.full_name || user?.username || 'the signed-in user'}</strong>.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor={`${id}-meaning`} className={LABEL}>Meaning</label>
          <select
            id={`${id}-meaning`} className="input mt-1 w-40" value={draft.meaning}
            onChange={(e) => change({ meaning: e.target.value as SignatureMeaning | '' })}
          >
            <option value="">Choose</option>
            {meaningsFor(signing.action).map((meaning) => <option key={meaning} value={meaning}>{MEANING_LABELS[meaning]}</option>)}
          </select>
        </div>
        {offersCode && (
          <div>
            <label htmlFor={`${id}-method`} className={LABEL}>Sign with</label>
            <select
              id={`${id}-method`} className="input mt-1 w-48" value={draft.method}
              onChange={(e) => change({ method: e.target.value as SignatureMethod, proof: '' })}
            >
              {(Object.keys(METHOD_LABELS) as SignatureMethod[]).map((method) => <option key={method} value={method}>{METHOD_LABELS[method]}</option>)}
            </select>
          </div>
        )}
        <div className="min-w-48 flex-1">
          <label htmlFor={`${id}-proof`} className={LABEL}>{METHOD_LABELS[draft.method]}</label>
          <input
            key={draft.method} id={`${id}-proof`} className="input mt-1 w-full" type={code ? 'text' : 'password'}
            inputMode={code ? 'numeric' : undefined} autoComplete={code ? 'one-time-code' : 'current-password'}
            maxLength={code ? 12 : 128} value={draft.proof} onChange={(e) => change({ proof: e.target.value })}
            onKeyDown={(e) => {
              if (e.key !== 'Enter') return
              e.preventDefault()
              onEnter()
            }}
          />
        </div>
      </div>
    </fieldset>
  )
}
