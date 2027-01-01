import { useId, useState, type ReactNode } from 'react'
import { clsx } from 'clsx'

/**
 * The "Technical details" toggle (issue 998): where a page keeps the stored key an administrator may need
 * (an API name, a config key, an event type) once the page itself prints a readable label from
 * `content/labels.ts`. Closed by default and not rendered while closed. Everything inside is marked
 * `data-technical-details`, which is how `content/stored-values.test.tsx` knows a stored value is allowed here.
 */
export default function TechnicalDetails({
  children,
  label = 'Technical details',
  className,
}: {
  children: ReactNode
  label?: string
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const contentId = useId()
  return (
    <div className={clsx('min-w-0', className)}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        onClick={() => setOpen((was) => !was)}
        className="text-2xs text-[var(--color-accent-ink)] hover:underline"
      >
        {open ? `Hide ${label.toLowerCase()}` : label}
      </button>
      {open && (
        <div
          id={contentId}
          data-technical-details=""
          className="mt-1 break-words font-mono text-2xs text-[var(--color-text-muted)]"
        >
          {children}
        </div>
      )}
    </div>
  )
}

/** One `key: value` line of technical details. */
export function TechnicalLine({ name, value }: { name: string; value: ReactNode }) {
  return (
    <div>
      <span className="font-sans">{name}: </span>
      {value}
    </div>
  )
}
