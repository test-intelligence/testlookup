/**
 * The before → after rows a History tab shows (a test case's, W28 TCM-04; a
 * plan's, TM-3 V1). Everything is React text. The tints are the theme's UI
 * meaning tokens (a removed value is not a failed test): before on
 * --ui-danger-bg, struck through; after on --ui-success-bg. Each is an alias of
 * the status colour the panel used before, so the look is unchanged.
 */
const BEFORE = 'rounded px-1 bg-[var(--ui-danger-bg)] text-[var(--color-text)] line-through decoration-[var(--ui-danger)] [overflow-wrap:anywhere]'
const AFTER = 'rounded px-1 bg-[var(--ui-success-bg)] text-[var(--color-text)] [overflow-wrap:anywhere]'

export function DiffPair({ label, before, after, long }: { label: string; before?: string; after?: string; long?: boolean }) {
  if (long) {
    return (
      <li className="space-y-0.5">
        <span className="font-medium text-[var(--color-text-secondary)]">{label}:</span>
        <span className={`block whitespace-pre-wrap ${BEFORE}`} data-diff-before="">{before}</span>
        <span className={`block whitespace-pre-wrap ${AFTER}`} data-diff-after="">{after}</span>
      </li>
    )
  }
  return (
    <li className="[overflow-wrap:anywhere]">
      <span className="font-medium text-[var(--color-text-secondary)]">{label}:</span>{' '}
      <span className={BEFORE} data-diff-before="">{before}</span>
      {' → '}
      <span className={AFTER} data-diff-after="">{after}</span>
    </li>
  )
}

export function DiffOneSide({ label, value, tone }: { label: string; value?: string; tone?: 'after' | 'before' }) {
  return (
    <li className="[overflow-wrap:anywhere]">
      <span className="font-medium text-[var(--color-text-secondary)]">{label}</span>
      {value !== undefined && (
        <>
          {': '}
          <span className={tone === 'before' ? BEFORE : AFTER} data-diff-after="">{value}</span>
        </>
      )}
    </li>
  )
}
