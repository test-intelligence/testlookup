/**
 * The menu path of an Admin page, as the screen shows it: "Admin → AI → LLM cost budget".
 *
 * Built from the two lists the menus themselves render from (`navConfig.ts`, `settingsNav.ts`),
 * so a sentence that sends the reader to a page follows a renamed group or item by itself
 * (issue 991). A sentence that writes the path out is held to the same labels by
 * `scripts/check_doc_menu_paths.py`.
 */
import { SETTINGS_GROUPS } from './settingsNav'

/**
 * The sidebar item's label. Written here, not imported from `navConfig.ts`: this module is used by
 * lazily loaded pages, and a lazy chunk that imports navConfig makes the bundler split the sidebar's
 * icon code into extra always-loaded files (about 590 B gzip, measured 2026-12-31; see
 * `settingsRoutes.ts`). `adminMenuPath.test.ts` holds it equal to `ADMIN_ITEM.label`.
 */
export const ADMIN_LABEL = 'Admin'

/** `id` is a `SETTINGS_GROUPS` item id (`'billing'`, `'feature-flags'`). An id that is not in the menu gives "Admin" alone. */
export function adminMenuPath(id: string): string {
  for (const group of SETTINGS_GROUPS) {
    const item = group.items.find((candidate) => candidate.id === id)
    if (item) return `${ADMIN_LABEL} → ${group.label} → ${item.label}`
  }
  return ADMIN_LABEL
}
