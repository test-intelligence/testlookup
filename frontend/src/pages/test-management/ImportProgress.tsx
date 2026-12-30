/** TM-1 I3 — how far a background import, its check or its undo is: the words, a bar once the size is known, Cancel. */
import LoadingSpinner from '@/components/ui/LoadingSpinner'

export interface ImportProgressProps {
  text: string
  /** 0 to 100; null while the size is not known. */
  percent: number | null
  cancelLabel?: string
  onCancel?: () => void
  /** A cancel was asked for: the button is off until the job stops. */
  cancelling?: boolean
}

export default function ImportProgress({ text, percent, cancelLabel, onCancel, cancelling = false }: ImportProgressProps) {
  return (
    <div className="space-y-1.5" data-import-progress="">
      <div className="flex flex-wrap items-center gap-3">
        <span role="status" className="inline-flex items-center gap-2 text-sm text-[var(--color-text)]">
          <LoadingSpinner size="sm" />
          <span className="tabular-nums">{text}</span>
        </span>
        {onCancel && (
          <button type="button" className="btn-ghost btn-sm" disabled={cancelling} onClick={onCancel}>{cancelLabel}</button>
        )}
      </div>
      {percent !== null && (
        <div
          role="progressbar" aria-label={text} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}
          className="h-1.5 max-w-md overflow-hidden rounded-full bg-[var(--color-bg-hover)]"
        >
          <div className="h-full rounded-full bg-[var(--color-accent)]" style={{ width: `${percent}%` }} />
        </div>
      )}
    </div>
  )
}
