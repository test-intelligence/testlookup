/**
 * The electronic signatures on a test case, a strategy, a baseline or a run
 * (TM-4 A5), newest first. Nothing is shown for an item nobody signed.
 */
import { PenLine } from 'lucide-react'
import { useSignatures } from '@/hooks/useSignatures'
import type { SignedKind } from '@/types/test-management'
import { signatureState, signatureText } from './signatureModel'

interface SignatureListProps {
  kind: SignedKind
  id: string
  /** Changes when the item does (its version, its state): the signatures are read again. */
  revision: string | number
}

export default function SignatureList({ kind, id, revision }: SignatureListProps) {
  const { data, error, mutate } = useSignatures(kind, id, revision)
  if (error && !data) {
    return (
      <p role="status" className="m-0 text-sm text-[var(--color-text-secondary)]" data-signatures-error="">
        The signatures could not be read.{' '}
        <button type="button" className="text-[var(--color-accent-ink)] hover:underline" onClick={() => void mutate()}>Try again</button>
      </p>
    )
  }
  if (!data?.length) return null
  return (
    <section aria-label="Electronic signatures" className="space-y-1.5" data-signatures={data.length}>
      <h4 className="m-0 text-xs font-semibold text-[var(--color-text)]">Electronic signatures</h4>
      <ul className="m-0 list-none space-y-1 p-0 text-sm text-[var(--color-text-secondary)]">
        {data.map((row) => {
          const state = signatureState(row)
          return (
            <li key={row.id} className="flex items-start gap-1.5" data-signature={row.id}>
              <PenLine aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
              <span className="min-w-0 [overflow-wrap:anywhere]" title={`Content digest (SHA-256): ${row.content_digest}`}>
                {signatureText(row)}
                {state && (
                  <span className={row.content_matches === false ? 'font-medium text-[var(--ui-danger-ink)]' : 'text-[var(--color-text-muted)]'}> · {state}</span>
                )}
              </span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
