/**
 * What the page on screen shows in its own scope controls, for the scope strip
 * under the top bar (`components/layout/ScopeStrip.tsx`, issue 993).
 *
 * Two things a page decides that the strip cannot work out from the shared
 * stores:
 *
 *   - the window it SHOWS. A page snaps the stored window to its own options,
 *     and Trends holds 14 days on arrival; `WindowPicker` reports the value it
 *     draws as selected, so the strip names the same one;
 *   - its suite filter, where that is page-local state
 *     (`hooks/usePageSuiteFilter`).
 *
 * The controls WRITE here and the strip reads; nothing else does, and nothing
 * here is sent to the server or saved. `null` means "no page control is
 * reporting", and the strip then falls back to the stored window snapped to
 * the route's options, or to "All suites".
 */
import { create } from 'zustand'

interface PageScope {
  /** The window the page's picker shows as selected, in days. */
  windowDays: number | null
  /** The page-local suite filter; `''` for all suites. */
  suite: string | null
}

export const usePageScopeStore = create<PageScope>()(() => ({ windowDays: null, suite: null }))

/** Report a value while a control is mounted; the returned function withdraws it. */
export function reportPageScope(part: Partial<PageScope>): () => void {
  usePageScopeStore.setState(part)
  return () => {
    const cleared: Partial<PageScope> = {}
    for (const key of Object.keys(part) as (keyof PageScope)[]) cleared[key] = null
    usePageScopeStore.setState(cleared)
  }
}
