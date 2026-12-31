/**
 * Issue 999 — the settings index: a filter box over the pages' names and what
 * they are for, and groups that close (kept for the browser session).
 *
 * The acceptance case, word for word: "Typing 'keys' in the settings filter
 * leaves only the key pages."
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SettingsPage from './SettingsPage'
import { SETTINGS_GROUPS, settingsGroupsFor } from '@/components/layout/settingsNav'

const permissions = { canAccessManagement: true, canGenerateApiKeys: true, isAdmin: true }
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => permissions }))

const ADMIN_GROUPS = settingsGroupsFor({ canAccessManagement: true, isAdmin: true, canOwnApiKeys: true, isDev: import.meta.env.DEV })
const ALL = ADMIN_GROUPS.flatMap((group) => group.items)

function renderPage() {
  return render(
    <MemoryRouter>
      <SettingsPage />
    </MemoryRouter>,
  )
}

const box = () => screen.getByRole('searchbox', { name: 'Filter settings pages' })
const type = (text: string) => fireEvent.change(box(), { target: { value: text } })
const items = () => Array.from(document.querySelectorAll('[data-settings-index-item]')).map((link) => link.getAttribute('data-settings-index-item'))
const groupsShown = () => screen.queryAllByRole('region').map((region) => within(region).getByRole('heading', { level: 2 }).textContent)
const head = (name: string) => screen.getByRole('button', { name })

beforeEach(() => {
  sessionStorage.clear()
  Object.assign(permissions, { canAccessManagement: true, canGenerateApiKeys: true, isAdmin: true })
})

describe('SettingsPage — the filter (issue 999)', () => {
  it('typing "keys" leaves only My API keys and Streaming API keys', () => {
    renderPage()
    expect(items()).toEqual(ALL.map((item) => item.id))
    expect(items().length).toBeGreaterThan(20)

    type('keys')
    const links = screen.getAllByRole('link').filter((link) => link.hasAttribute('data-settings-index-item'))
    expect(links.map((link) => within(link).getAllByText(/./)[0].textContent)).toEqual(['My API keys', 'Streaming API keys'])
    expect(links.map((link) => link.getAttribute('href'))).toEqual(['/settings/my-api-keys', '/settings/api-keys'])
    // Only their two groups stay; the others are not shown empty.
    expect(groupsShown()).toEqual(['Account', 'Project'])
    expect(document.querySelector('[data-settings-filter-count]')).toHaveTextContent('2 pages')
    expect(document.querySelector('[data-settings-filter-empty]')).toBeNull()
  })

  it('the navigation data has exactly those two pages for "keys" (the case cannot pass by an accident of the filter)', () => {
    const named = SETTINGS_GROUPS.flatMap((group) => group.items).filter((item) => /keys/i.test(`${item.label} ${item.description}`))
    expect(named.map((item) => item.label)).toEqual(['My API keys', 'Streaming API keys'])
  })

  it('reads the name and the description, any case, every word typed', () => {
    renderPage()
    // A description's words, not in any name.
    type('pull-request')
    expect(items()).toEqual(['github'])
    type('KEYS streaming')
    expect(items()).toEqual(['api-keys'])
    type('  keys   own ')
    expect(items()).toEqual(['my-api-keys'])
    // The group's own name is not a page's text: "Integrations" as a word finds only pages that say it.
    type('integrations')
    expect(items()).toEqual(ALL.filter((item) => /integrations/i.test(`${item.label} ${item.description}`)).map((item) => item.id))
  })

  it('only offers what the viewer may open: a QA lead filtering for an admin page by its name does not get it', () => {
    Object.assign(permissions, { isAdmin: false })
    renderPage()
    const [adminOnly] = SETTINGS_GROUPS.flatMap((group) => group.items).filter((item) => item.requires === 'admin' && !item.devOnly)
    expect(adminOnly, 'the navigation has an admin-only page').toBeDefined()
    expect(items()).not.toContain(adminOnly.id)
    type(adminOnly.label)
    expect(items()).not.toContain(adminOnly.id)
  })

  it('no match says so and offers to clear the filter, which brings every page back', () => {
    renderPage()
    type('zzqx')
    expect(items()).toEqual([])
    expect(groupsShown()).toEqual([])
    const empty = document.querySelector('[data-settings-filter-empty]') as HTMLElement
    expect(within(empty).getByRole('status')).toHaveTextContent('No settings page matches “zzqx”.')
    expect(document.querySelector('[data-settings-filter-count]')).toBeNull()
    // Still the page's one primary content.
    expect(document.querySelectorAll('[data-primary]')).toHaveLength(1)

    fireEvent.click(within(empty).getByRole('button', { name: 'Clear the filter' }))
    expect(box()).toHaveValue('')
    expect(items()).toEqual(ALL.map((item) => item.id))
    expect(document.querySelector('[data-settings-filter-empty]')).toBeNull()
  })
})

describe('SettingsPage — groups that close (issue 999)', () => {
  it('a group heading closes and opens its list; the others stay', () => {
    renderPage()
    const integrations = () => screen.getByRole('region', { name: 'Integrations' })
    expect(head('Integrations')).toHaveAttribute('aria-expanded', 'true')
    expect(within(integrations()).getAllByRole('link').length).toBeGreaterThan(1)
    const pages = within(integrations()).getAllByRole('link').length

    fireEvent.click(head('Integrations'))
    expect(head('Integrations')).toHaveAttribute('aria-expanded', 'false')
    expect(within(integrations()).queryAllByRole('link')).toEqual([])
    // Closed, it says how many pages it holds.
    expect(integrations().querySelector('[data-settings-group-count]')).toHaveTextContent(`${pages} pages`)
    expect(head('Project')).toHaveAttribute('aria-expanded', 'true')
    expect(items()).toEqual(ADMIN_GROUPS.filter((group) => group.id !== 'integrations').flatMap((group) => group.items).map((item) => item.id))

    fireEvent.click(head('Integrations'))
    expect(head('Integrations')).toHaveAttribute('aria-expanded', 'true')
    expect(within(integrations()).getAllByRole('link')).toHaveLength(pages)
    expect(integrations().querySelector('[data-settings-group-count]')).toBeNull()
  })

  it('remembers what is closed for the session: a second visit opens the same way', () => {
    const first = renderPage()
    fireEvent.click(head('Integrations'))
    fireEvent.click(head('System'))
    expect(JSON.parse(sessionStorage.getItem('tl.settings.closed-groups') ?? 'null')).toEqual(['integrations', 'system'])
    // Kept for the session only.
    expect(localStorage.getItem('tl.settings.closed-groups')).toBeNull()
    first.unmount()

    renderPage()
    expect(head('Integrations')).toHaveAttribute('aria-expanded', 'false')
    expect(head('System')).toHaveAttribute('aria-expanded', 'false')
    expect(head('Account')).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(head('System'))
    expect(JSON.parse(sessionStorage.getItem('tl.settings.closed-groups') ?? 'null')).toEqual(['integrations'])
  })

  it('a filter shows its matches inside a closed group, and the group is closed again once the filter is cleared', () => {
    renderPage()
    fireEvent.click(head('Account'))
    expect(items()).not.toContain('my-api-keys')

    type('keys')
    expect(items()).toEqual(['my-api-keys', 'api-keys'])
    // Nothing to close while every match is shown: the headings are plain.
    expect(screen.queryByRole('button', { name: 'Account' })).toBeNull()
    expect(groupsShown()).toEqual(['Account', 'Project'])

    type('')
    expect(head('Account')).toHaveAttribute('aria-expanded', 'false')
    expect(items()).not.toContain('my-api-keys')
  })

  it('unreadable stored state is ignored', () => {
    sessionStorage.setItem('tl.settings.closed-groups', '{not json')
    renderPage()
    expect(items()).toEqual(ALL.map((item) => item.id))
    sessionStorage.setItem('tl.settings.closed-groups', '"account"')
    renderPage()
    expect(screen.getAllByRole('button', { name: 'Account' })[0]).toHaveAttribute('aria-expanded', 'true')
  })
})
