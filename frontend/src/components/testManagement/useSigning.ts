import { useState } from 'react'
import { useSignaturesRequired } from '@/hooks/useSignatures'
import type { SignedAction, TestSignatureInput } from '@/types/test-management'
import { EMPTY_SIGNATURE, signatureOf, type SignatureDraft } from './signatureModel'

export interface Signing {
  action: SignedAction
  /** The project requires a signature on this. */
  required: boolean
  draft: SignatureDraft
  change: (patch: Partial<SignatureDraft>) => void
  /** Nothing is missing: the signature is complete, or none is required. */
  ready: boolean
  signature: TestSignatureInput | undefined
  /** After an attempt: the password or the code is typed again for the next one. */
  settled: () => void
}

/** The signature a form collects with its decision. */
export function useSigning(projectId: string | null | undefined, action: SignedAction): Signing {
  const required = useSignaturesRequired(projectId)
  const [draft, setDraft] = useState<SignatureDraft>(EMPTY_SIGNATURE)
  const signature = required ? signatureOf(draft) : undefined
  return {
    action, required, draft, signature,
    ready: !required || signature !== undefined,
    change: (patch) => setDraft((current) => ({ ...current, ...patch })),
    settled: () => setDraft((current) => ({ ...current, proof: '' })),
  }
}
