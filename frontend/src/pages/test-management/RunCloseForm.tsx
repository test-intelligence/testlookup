/**
 * Close a test plan run: a confirmation, and in a project that requires
 * electronic signatures (TM-4 A5) the signature on its results. What is
 * signed is read when the form opens: results recorded after that are
 * refused by the server, read again and shown before the next try.
 */
import { useState, type ReactNode } from 'react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import SignatureFields from '@/components/testManagement/SignatureFields'
import { useSigning } from '@/components/testManagement/useSigning'
import { usePlanRunSignOff } from '@/hooks/useSignatures'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestPlanRunDetail } from '@/types/test-management'
import { leftText, progressText } from './planRunsModel'

interface RunCloseFormProps {
  run: TestPlanRunDetail
  onCancel: () => void
  onClosed: () => void
  /** The run is read again. Closed by someone else meanwhile, this form is gone: the page says the sentence. */
  onRefused: (sentence: string) => Promise<void>
}

const FAILED = 'The run could not be closed. Try again.'

export default function RunCloseForm({ run, onCancel, onClosed, onRefused }: RunCloseFormProps) {
  const signing = useSigning(run.project_id, 'close')
  const signOff = usePlanRunSignOff(run.id, signing.required)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const ready = signing.ready && (!signing.required || Boolean(signOff.data && !signOff.isValidating))

  async function close() {
    if (busy || !ready) return
    setBusy(true)
    setRefusal(null)
    try {
      await testManagementService.closePlanRun(
        run.id, signing.signature ? { expected_digest: signOff.data?.content_digest, signature: signing.signature } : undefined,
      )
      onClosed()
    } catch (error) {
      const sentence = errorSentence(error, FAILED)
      setRefusal(sentence)
      signing.settled()
      await Promise.all([onRefused(sentence), signing.required ? signOff.mutate() : null]).catch(() => undefined)
      setBusy(false)
    }
  }

  const question: ReactNode = (
    <>Close <strong className="[overflow-wrap:anywhere]">{run.name}</strong>? {leftText(signOff.data ?? run.counts)} Its results cannot change after that, unless it is reopened.</>
  )
  const said = refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]" data-plan-run-close-refusal="">{refusal}</p>
  if (!signing.required) {
    return (
      <div className="flex flex-col gap-2">
        <InlineConfirm message={question} confirmLabel="Close run" busy={busy} onConfirm={() => void close()} onCancel={onCancel} testId="plan-run-close" />
        {said}
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-3 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3" data-testid="plan-run-close">
      <p className="m-0 text-sm text-[var(--color-text)]">{question}</p>
      {signOff.data && <p className="m-0 text-sm text-[var(--color-text-secondary)]" data-plan-run-sign-off="">You are signing: {progressText(signOff.data)}</p>}
      {signOff.error && !signOff.data && (
        <p role="status" className="m-0 text-sm text-[var(--ui-danger-ink)]">
          {errorSentence(signOff.error, 'The results to sign could not be read.')}{' '}
          <button type="button" className="text-[var(--color-accent-ink)] hover:underline" onClick={() => void signOff.mutate()}>Try again</button>
        </p>
      )}
      <SignatureFields signing={signing} disabled={busy} onEnter={() => void close()} />
      {said}
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-secondary text-xs" onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="button" className="btn-primary inline-flex items-center gap-1.5 text-xs" onClick={() => void close()} disabled={busy || !ready}>
          {busy && <LoadingSpinner size="sm" />} Sign and close run
        </button>
      </div>
    </div>
  )
}
