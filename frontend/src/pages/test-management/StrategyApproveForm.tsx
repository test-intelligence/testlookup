/** Approve a strategy with an electronic signature (TM-4 A5), under its status. */
import { useState } from 'react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import SignatureFields from '@/components/testManagement/SignatureFields'
import type { Signing } from '@/components/testManagement/useSigning'
import type { TestStrategy } from '@/types/test-management'

interface StrategyApproveFormProps {
  strategy: TestStrategy
  signing: Signing
  onCancel: () => void
  onApprove: () => Promise<void>
}

export default function StrategyApproveForm({ strategy, signing, onCancel, onApprove }: StrategyApproveFormProps) {
  const [busy, setBusy] = useState(false)
  async function approve() {
    if (busy || !signing.ready) return
    setBusy(true)
    await onApprove()
    setBusy(false)
  }
  return (
    <div className="mt-3 flex flex-col gap-3 rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3" data-strategy-approve="">
      <p className="m-0 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">
        Approve <strong>{strategy.name}</strong>{strategy.version ? `, version ${strategy.version}` : ''}?
      </p>
      <SignatureFields signing={signing} disabled={busy} onEnter={() => void approve()} />
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-secondary text-xs" onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="button" className="btn-primary inline-flex items-center gap-1.5 text-xs" onClick={() => void approve()} disabled={busy || !signing.ready}>
          {busy && <LoadingSpinner size="sm" />} Sign and approve
        </button>
      </div>
    </div>
  )
}
