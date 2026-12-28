/**
 * Electronic signatures (TM-4 A5): their words, and what is sent. No React.
 *
 * A project can require one on each approval and rejection of a test case, on
 * the approval of a strategy, on a new baseline and on closing a run.
 */
import type {
  SignatureMeaning, SignatureMethod, SignedAction, TestCaseTransitionAction, TestSignature, TestSignatureInput,
} from '@/types/test-management'
import { formatCompactDateTime } from '@/utils/formatters'

export const MEANING_LABELS: Record<SignatureMeaning, string> = { reviewed: 'Reviewed', approved: 'Approved', verified: 'Verified' }
export const METHOD_LABELS: Record<SignatureMethod, string> = { password: 'Password', totp: 'Authenticator code' }
const ACTION_DONE: Record<SignedAction, string> = { approve: 'Approval', reject: 'Rejection', create: 'Creation', close: 'Close' }

export interface SignatureDraft { meaning: SignatureMeaning | ''; method: SignatureMethod; proof: string }
export const EMPTY_SIGNATURE: SignatureDraft = { meaning: '', method: 'password', proof: '' }

export interface SignedDecision { projectId: string; action: SignedAction }
/** What a review decision signs; null for a change of a test case that is not signed. */
export function signOf(projectId: string, action: TestCaseTransitionAction): SignedDecision | null {
  return action === 'approve' || action === 'reject' ? { projectId, action } : null
}

/** A rejection cannot be signed as approved: the server refuses it. */
export function meaningsFor(action: SignedAction): SignatureMeaning[] {
  return action === 'reject' ? ['reviewed', 'verified'] : ['reviewed', 'approved', 'verified']
}

/** The signature to send, or undefined while something is missing. */
export function signatureOf(draft: SignatureDraft): TestSignatureInput | undefined {
  const proof = draft.method === 'totp' ? draft.proof.replace(/\s/g, '') : draft.proof
  return draft.meaning && proof ? { meaning: draft.meaning, method: draft.method, proof } : undefined
}

/** `Reviewed by Ada Lovelace · Approval of version 4 · 27 Dec, 10:00 · Password` */
export function signatureText(row: TestSignature): string {
  return [
    `${MEANING_LABELS[row.meaning] ?? row.meaning} by ${row.signer_name}`,
    `${ACTION_DONE[row.action] ?? row.action}${row.entity_version ? ` of version ${row.entity_version}` : ''}`,
    formatCompactDateTime(row.signed_at),
    METHOD_LABELS[row.method] ?? row.method,
  ].join(' · ')
}

export const SIGNATURE_CHANGED = 'What was signed is not what is stored now.'
/** True: still the same. False: it was changed. Null: a run that was opened again. */
export function signatureState(row: TestSignature): string | null {
  if (row.content_matches === false) return SIGNATURE_CHANGED
  return row.content_matches === null ? 'The run was reopened after this signature.' : null
}
