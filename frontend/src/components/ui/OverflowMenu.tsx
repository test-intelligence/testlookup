import { useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, MoreHorizontal } from 'lucide-react'
import { clsx } from 'clsx'
import { HeaderPopover } from './HeaderPopover'

export interface OverflowItem {
  label: string
  icon?: ReactNode
  /** An action. Exactly one of `onClick` / `href` is used; `href` wins. */
  onClick?: () => void
  /** An in-app route. */
  href?: string
  /** A destructive action, drawn in the failure hue. */
  danger?: boolean
  disabled?: boolean
  /** Shown on hover, for example why the item is disabled. */
  title?: string
}

const ITEM =
  'flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-sm hover:bg-[var(--color-bg-hover)] disabled:cursor-not-allowed disabled:opacity-50'

/**
 * The page header's **⋯** menu (UX redesign P0): every header action beyond
 * the one primary and one secondary button (Export, Saved views, PDF, Share,
 * …). Built on `HeaderPopover`, so it renders above page content and closes on
 * an outside click; picking an item closes it.
 *
 * `text` makes it a NAMED menu (the run page's **Export** and **Analyse**, issue 995): the trigger is
 * a button with that word and a chevron instead of the ⋯ icon, and the word is its accessible name.
 */
export default function OverflowMenu({
  items, label = 'More actions', text,
}: {
  items: readonly OverflowItem[]
  label?: string
  /** A visible name for the trigger, in place of the ⋯ icon. */
  text?: string
}) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  if (items.length === 0) return null
  const close = () => setOpen(false)
  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label={text ? undefined : label}
        aria-haspopup="menu"
        aria-expanded={open}
        data-overflow-trigger=""
        data-named-menu={text ?? undefined}
        onClick={() => setOpen((was) => !was)}
        className={clsx(
          'inline-flex h-8 items-center justify-center rounded-md border border-[var(--color-border)] text-[var(--color-text-muted)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)]',
          text ? 'gap-1 px-2.5 text-sm font-medium' : 'w-8',
        )}
      >
        {text ? (
          <>
            {text}
            <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
          </>
        ) : (
          <MoreHorizontal aria-hidden="true" className="h-4 w-4" />
        )}
      </button>
      <HeaderPopover anchorRef={triggerRef} open={open} onClose={close} width={220} ariaLabel={text ?? label}>
        <div className="p-1">
          {items.map((item) => {
            const tone = item.danger ? 'text-[var(--status-failed-ink)]' : 'text-[var(--color-text)]'
            if (item.href && !item.disabled) {
              return (
                <Link key={item.label} role="menuitem" to={item.href} onClick={close} className={clsx(ITEM, tone)}>
                  {item.icon}
                  {item.label}
                </Link>
              )
            }
            return (
              <button
                key={item.label}
                type="button"
                role="menuitem"
                disabled={item.disabled}
                title={item.title}
                onClick={() => {
                  close()
                  item.onClick?.()
                }}
                className={clsx(ITEM, tone)}
              >
                {item.icon}
                {item.label}
              </button>
            )
          })}
        </div>
      </HeaderPopover>
    </>
  )
}
