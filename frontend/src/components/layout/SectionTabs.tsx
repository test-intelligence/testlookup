import { useLocation } from 'react-router-dom'
import RouteTabs from '@/components/ui/RouteTabs'
import { usePermissions } from '@/hooks/usePermissions'
import { owningNavItem } from './navConfig'
import { useChatEnabled } from './useChatEnabled'

/**
 * The section's pages as tabs, above every page of a multi-page section (UX
 * redesign P1): on `/coverage` it reads Trends · Coverage · Explorer. Rendered
 * by `AppLayout` from `navConfig`, so no page carries it and a page added to a
 * section gets its tabs by being listed there. Nothing for a page whose item
 * has no tabs, or no item at all (`/search`, `/docs`, a personal page), or one
 * whose section this user is not shown.
 */
export default function SectionTabs() {
  const { pathname } = useLocation()
  const { canAccessManagement } = usePermissions()
  const item = owningNavItem(pathname, useChatEnabled())
  // Below QA lead, a section with a role floor has no tabs: Admin is not shown,
  // and a QA engineer reads Releases but not Gate policies (D-118), which
  // leaves one tab, and one tab is no set of tabs.
  if (!item?.tabs || (item.requires && !canAccessManagement)) return null
  return (
    <div data-section-tabs={item.id} className="mb-4">
      <RouteTabs items={item.tabs} ariaLabel={`${item.label} pages`} />
    </div>
  )
}
