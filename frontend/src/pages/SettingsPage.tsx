/**
 * The settings index (UX redesign P5, `02-design-spec.md` §4): the settings
 * sub-nav's groups as compact lists, one line per page (its name and what it
 * is for), instead of 22 cards in two columns.
 *
 * The same data as the sub-nav beside it (`settingsNav.ts`), role-filtered
 * the same way, so the index can never offer a page the sub-nav does not, or
 * the reverse. The route is QA lead and admin only.
 *
 * One column: beside the 220 px sub-nav a two-column grid left each list
 * ~360 px at 1280 px, every description cut to ten characters, and stretched
 * a one-item group (Release governance) to its row's height (P5 baselines).
 *
 * Issue 999: a filter box above the lists, and groups that close.
 *  - The filter reads a page's name and what it is for (the two texts on its
 *    line), any case, every word typed: "keys" leaves My API keys and Streaming
 *    API keys. A group with no match is not shown; when nothing matches, one
 *    line says so and offers to clear the filter.
 *  - A group's heading closes and opens its list. What is closed is kept for
 *    the browser session (`sessionStorage`), not longer: the index is a way in,
 *    and a group closed last week should not hide a page today. While a filter
 *    is typed every match is shown, whatever is closed.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronRight } from 'lucide-react'
import clsx from 'clsx'
import PageHeader from '@/components/ui/PageHeader'
import EmptyState from '@/components/ui/EmptyState'
import { usePermissions } from '@/hooks/usePermissions'
import { helpTopicParam } from '@/components/help/helpTopics'
import { settingsGroupsFor, settingsItemHref, type SettingsItem } from '@/components/layout/settingsNav'

const CLOSED_KEY = 'tl.settings.closed-groups'

function readClosed(): string[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(CLOSED_KEY) ?? '[]')
    return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

function writeClosed(ids: string[]) {
  try {
    sessionStorage.setItem(CLOSED_KEY, JSON.stringify(ids))
  } catch {
    // Storage refused (private mode): the groups still close for this visit.
  }
}

/** Every word typed is somewhere in the page's name or in what it is for. */
function matches(item: SettingsItem, words: string[]): boolean {
  const text = `${item.label} ${item.description}`.toLowerCase()
  return words.every((word) => text.includes(word))
}

const GROUP_HEAD = 'eyebrow uppercase text-[var(--color-text-muted)]'

export default function SettingsPage() {
  const { canAccessManagement, canGenerateApiKeys, isAdmin } = usePermissions()
  const groups = settingsGroupsFor({ canAccessManagement, isAdmin, canOwnApiKeys: canGenerateApiKeys, isDev: import.meta.env.DEV })
  const [filter, setFilter] = useState('')
  const [closed, setClosed] = useState<string[]>(readClosed)

  const words = filter.toLowerCase().split(/\s+/).filter(Boolean)
  const filtering = words.length > 0
  const shown = filtering
    ? groups.map((group) => ({ ...group, items: group.items.filter((item) => matches(item, words)) })).filter((group) => group.items.length > 0)
    : groups
  const found = shown.reduce((sum, group) => sum + group.items.length, 0)

  const toggle = (id: string) => {
    setClosed((prev) => {
      const next = prev.includes(id) ? prev.filter((other) => other !== id) : [...prev, id]
      writeClosed(next)
      return next
    })
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Settings"
        subtitle="Your account, the project, its integrations and the AI"
        helpTopic={helpTopicParam('/settings')}
      />
      <div className="flex items-center gap-3">
        <input
          type="search"
          aria-label="Filter settings pages"
          placeholder="Filter pages, for example keys"
          value={filter}
          maxLength={100}
          onChange={(event) => setFilter(event.target.value)}
          className="input max-w-sm"
        />
        {filtering && found > 0 && (
          <span role="status" data-settings-filter-count="" className="text-sm text-[var(--color-text-muted)]">
            {found === 1 ? '1 page' : `${found} pages`}
          </span>
        )}
      </div>
      {/* The page's one primary content (the template's `data-primary`, P6 fold budget). */}
      <div className="space-y-4" data-settings-index="" data-primary="">
        {filtering && found === 0 && (
          <div className="card" data-settings-filter-empty="">
            <EmptyState
              compact
              role="status"
              title={`No settings page matches “${filter.trim()}”.`}
              action={
                <button type="button" onClick={() => setFilter('')} className="text-sm text-[var(--color-text)] underline hover:text-[var(--color-text-secondary)]">
                  Clear the filter
                </button>
              }
            />
          </div>
        )}
        {shown.map((group) => {
          const open = filtering || !closed.includes(group.id)
          const count = group.items.length === 1 ? '1 page' : `${group.items.length} pages`
          return (
          <section key={group.id} aria-labelledby={`settings-group-${group.id}`} data-settings-group={group.id} data-open={open ? 'true' : 'false'} className="card !p-0 overflow-hidden">
            <div className={clsx('flex items-center', open && 'border-b border-[var(--color-border)]')}>
              <h2 id={`settings-group-${group.id}`} className="min-w-0 flex-1">
                {filtering ? (
                  // Every match is shown while a filter is typed: nothing to close.
                  <span className={clsx('block px-4 py-2', GROUP_HEAD)}>{group.label}</span>
                ) : (
                  <button
                    type="button"
                    aria-expanded={open}
                    aria-controls={`settings-group-list-${group.id}`}
                    title={open ? 'Hide these pages' : 'Show these pages'}
                    onClick={() => toggle(group.id)}
                    className={clsx('flex w-full items-center gap-2 px-4 py-2 text-left hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)]', GROUP_HEAD)}
                  >
                    <ChevronRight aria-hidden="true" className={clsx('h-3.5 w-3.5 shrink-0 transition-transform', open && 'rotate-90')} />
                    {group.label}
                  </button>
                )}
              </h2>
              {!open && <span data-settings-group-count="" className="shrink-0 px-4 text-xs text-[var(--color-text-muted)]">{count}</span>}
            </div>
            {open && (
            <ul id={`settings-group-list-${group.id}`}>
              {group.items.map((item) => (
                <li key={item.id} className="border-b border-[var(--color-border)] last:border-b-0">
                  <Link
                    to={settingsItemHref(item)}
                    data-settings-index-item={item.id}
                    className="flex items-center gap-3 px-4 py-2 hover:bg-[var(--color-bg-hover)]"
                  >
                    {/* 224 px: sized in P5 for the then-longest name (201 px in CI's DejaVu Sans); kept — `settings-index.spec.ts` proves no name or description is cut. */}
                    <span className="w-56 shrink-0 truncate text-sm font-medium text-[var(--color-text)]">{item.label}</span>
                    <span className="min-w-0 flex-1 truncate text-sm text-[var(--color-text-muted)]">{item.description}</span>
                    <ChevronRight className="h-4 w-4 shrink-0 text-[var(--color-text-faint)]" aria-hidden="true" />
                  </Link>
                </li>
              ))}
            </ul>
            )}
          </section>
          )
        })}
      </div>
    </div>
  )
}
