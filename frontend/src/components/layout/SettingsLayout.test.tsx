/**
 * UX redesign P5: every settings and admin page sits in the settings layout —
 * a grouped sub-nav beside the page — role-filtered, with the current page
 * marked, and "Admin" (the index) for those who can open it: the way
 * back BUG-009 guaranteed, now that the breadcrumb is gone.
 */
import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SettingsLayout from './SettingsLayout'

const perms = vi.hoisted(() => ({ value: { canAccessManagement: true, isAdmin: false, canGenerateApiKeys: true } }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => perms.value }))

function renderAt(entry: string) {
  render(
    <MemoryRouter initialEntries={[entry]}>
      <SettingsLayout>
        <div data-testid="page">Page</div>
      </SettingsLayout>
    </MemoryRouter>,
  )
  return screen.getByRole('navigation', { name: 'Settings' })
}

const current = (nav: HTMLElement) => Array.from(nav.querySelectorAll('[aria-current="page"]'), (a) => a.textContent)

describe('SettingsLayout', () => {
  beforeEach(() => {
    perms.value = { canAccessManagement: true, isAdmin: false, canGenerateApiKeys: true }
  })

  it('a QA lead or admin: Admin (the index), then the seven groups, the page beside them', () => {
    const nav = renderAt('/settings/github')
    expect(within(nav).getByRole('link', { name: 'Admin' })).toHaveAttribute('href', '/settings')
    expect(Array.from(nav.querySelectorAll('[data-settings-group]'), (g) => g.getAttribute('data-settings-group'))).toEqual([
      'account', 'project', 'release-governance', 'integrations', 'ai', 'security', 'system',
    ])
    expect(current(nav)).toEqual(['GitHub'])
    expect(screen.getByTestId('page')).toBeInTheDocument()
  })

  it('a viewer: their own pages and the AI pipeline pages; no index link, nothing that would redirect them', () => {
    perms.value = { canAccessManagement: false, isAdmin: false, canGenerateApiKeys: false }
    const nav = renderAt('/settings/profile')
    expect(within(nav).queryByRole('link', { name: 'Admin' })).toBeNull()
    expect(within(nav).getAllByRole('link').map((a) => a.textContent)).toEqual([
      'Profile', 'My notifications', 'My assistants', 'Digests & views', 'Workflow editor', 'Pipeline runs',
    ])
    expect(current(nav)).toEqual(['Profile'])
  })

  it('SSO, Feature flags, MFA & lockout and Retention & purge for an admin only (browser E2E pass; D-0017)', () => {
    const links = () => within(renderAt('/settings/profile')).getAllByRole('link').map((a) => a.textContent)
    const lead = links()
    for (const label of ['SSO & identity', 'Feature flags', 'MFA & lockout', 'Retention & purge']) expect(lead).not.toContain(label)
    expect(lead).toContain('Team channels')
    cleanup()
    perms.value = { ...perms.value, isAdmin: true }
    expect(links()).toEqual(expect.arrayContaining(['SSO & identity', 'Feature flags', 'MFA & lockout', 'Retention & purge']))
  })

  it('the sub-nav scrolls on its own: seven groups are taller than the window', () => {
    const nav = renderAt('/settings/profile')
    expect(nav.className.split(/\s+/)).toEqual(expect.arrayContaining(['lg:sticky', 'lg:overflow-y-auto']))
  })

  it('one page, two items told apart by ?tab=: Users and Members & access', () => {
    expect(current(renderAt('/users?tab=project-members'))).toEqual(['Members & access'])
  })

  it('on the index, its own link (Admin, the name of the page and of the sidebar item) is the current page', () => {
    expect(current(renderAt('/settings'))).toEqual(['Admin'])
  })
})
