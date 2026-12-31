import { lazy, Suspense, useRef, useState } from 'react'
import { CircleHelp } from 'lucide-react'
import { HeaderPopover } from '@/components/ui/HeaderPopover'
import { ErrorBoundary } from '@/components/ErrorBoundary'

// The menu's items load when it is first opened: only the button is in the
// bundle fetched before the first render (scripts/check-bundle-budget.mjs).
const HelpMenuItems = lazy(() => import('./HelpMenuItems'))

/**
 * The top bar's **?** (UX redesign P1). What it lists is in `HelpMenuItems`.
 */
export default function HelpMenu() {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        type="button"
        data-help-menu=""
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Help"
        title="Help"
        onClick={() => setOpen((v) => !v)}
        className="p-2 rounded-lg text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-secondary)] transition-colors"
      >
        <CircleHelp className="w-5 h-5" aria-hidden="true" />
      </button>
      <HeaderPopover anchorRef={triggerRef} open={open} onClose={() => setOpen(false)} width={240} ariaLabel="Help">
        <ErrorBoundary fallback={() => null}>
          <Suspense fallback={null}>
            <HelpMenuItems onClose={() => setOpen(false)} />
          </Suspense>
        </ErrorBoundary>
      </HeaderPopover>
    </div>
  )
}
