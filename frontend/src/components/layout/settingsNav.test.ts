/**
 * The settings sub-nav's data (UX redesign P5) against the routes it links to.
 *
 *  - Every item opens a page that is routed, with the role its route asks for
 *    (an item marked `all` must be a route every role can open; `management`
 *    or `admin` one of App.tsx's management routes).
 *  - Every routed settings page and admin page is listed: a new
 *    `/settings/<thing>` route that nobody adds here fails, rather than ship
 *    unreachable except by URL (the 22-card index was the only list; now the
 *    sub-nav is).
 *  - Role filtering, the dev-only item, and which item a page is.
 */
import { describe, expect, it } from 'vitest'
import { activeSettingsItem, SETTINGS_GROUPS, settingsGroupsFor, settingsItemHref } from './settingsNav'
import { isSettingsAreaPath } from './settingsRoutes'

const APP = Object.values(
  import.meta.glob('../../App.tsx', { query: '?raw', import: 'default', eager: true }),
)[0] as string

/** The `path`s of one of App.tsx's route lists (`appRoutes`, `managementRoutes`). */
function routeList(name: string): string[] {
  const start = APP.indexOf(`const ${name}: AppRoute[] = [`)
  expect(start, `App.tsx declares ${name}`).toBeGreaterThan(-1)
  const end = APP.indexOf('\n]\n', start)
  return Array.from(APP.slice(start, end).matchAll(/path:\s*'([^']+)'/g), (m) => `/${m[1]}`)
}

const ALL_ROLES = new Set(routeList('appRoutes'))
const MANAGEMENT = new Set(routeList('managementRoutes'))
const ITEMS = SETTINGS_GROUPS.flatMap((g) => g.items)

/**
 * Items stricter than their route, on purpose (reviewed one by one): a QA lead's tool whose page READS for
 * anyone who opens its URL (the API's reads are any member's) and offers its actions to a QA lead only.
 * W23a TRND-03: Expected runs (a QA engineer opening the URL sees the table without actions).
 */
const LEAD_ITEMS_ON_OPEN_ROUTES = new Set(['expected-runs'])

describe('settings sub-nav: the routes it links to', () => {
  it('every item opens a routed page, behind the role its route asks for', () => {
    for (const item of ITEMS) {
      if (LEAD_ITEMS_ON_OPEN_ROUTES.has(item.id)) {
        expect(item.requires, item.id).toBe('management')
        expect(ALL_ROLES.has(item.to), `${item.id}: ${item.to} is a route every role can open`).toBe(true)
        continue
      }
      // `engineer` items are on a route every role opens (the page itself tells a lower role why it cannot).
      if (item.requires !== 'management' && item.requires !== 'admin') expect(ALL_ROLES.has(item.to), `${item.id}: ${item.to} is a route every role can open`).toBe(true)
      else expect(MANAGEMENT.has(item.to), `${item.id}: ${item.to} is a management route`).toBe(true)
    }
  })

  it('Expected runs is the Project group\'s item after Retention, for a QA lead (W23a TRND-03)', () => {
    const project = SETTINGS_GROUPS.find((g) => g.id === 'project')
    const ids = project?.items.map((i) => i.id) ?? []
    expect(ids.indexOf('expected-runs')).toBe(ids.indexOf('retention') + 1)
    expect(ITEMS.find((i) => i.id === 'expected-runs')).toMatchObject({
      label: 'Expected runs', to: '/settings/expected-runs', requires: 'management',
    })
    const lead = settingsGroupsFor({ canAccessManagement: true, isAdmin: false, canOwnApiKeys: true, isDev: false })
    const engineer = settingsGroupsFor({ canAccessManagement: false, isAdmin: false, canOwnApiKeys: true, isDev: false })
    expect(lead.flatMap((g) => g.items.map((i) => i.id))).toContain('expected-runs')
    expect(engineer.flatMap((g) => g.items.map((i) => i.id))).not.toContain('expected-runs')
    expect(activeSettingsItem('/settings/expected-runs', '')?.id).toBe('expected-runs')
  })

  it('lists every routed settings and admin page (a new one is added here, or it fails)', () => {
    const listed = new Set(ITEMS.map((i) => i.to))
    const area = [...ALL_ROLES, ...MANAGEMENT].filter(
      // A page of the area; not its parameterised children, the index itself, or a redirect.
      (path) => isSettingsAreaPath(path) && !path.includes(':') && path !== '/settings',
    )
    const missing = area.filter((path) => !listed.has(path))
    expect(missing, 'routed settings/admin pages with no item in settingsNav.ts').toEqual([])
  })

  it('the Integrations page\'s item reads "Integrations"; its description lists the services, Prometheus included (W32 / W23d F-8)', () => {
    expect(ITEMS.find((i) => i.id === 'integrations')).toMatchObject({
      label: 'Integrations',
      description: 'Jira, Splunk, OCP, Prometheus, Slack and Teams',
      to: '/settings/integrations',
    })
  })

  it('ids are unique, and each item names what its page is for', () => {
    const ids = ITEMS.map((i) => i.id)
    expect(new Set(ids).size).toBe(ids.length)
    for (const item of ITEMS) expect(item.description.length, item.id).toBeGreaterThan(10)
  })
})

describe('settings sub-nav: who sees what', () => {
  it('a QA lead or admin sees all seven groups (§4), in order', () => {
    for (const isAdmin of [false, true]) {
      const groups = settingsGroupsFor({ canAccessManagement: true, isAdmin, canOwnApiKeys: true, isDev: false })
      expect(groups.map((g) => g.label)).toEqual([
        'Account', 'Project', 'Release governance', 'Integrations', 'AI', 'Security & access', 'System',
      ])
    }
  })

  it('pages a non-admin can only be refused on are admin-only (browser E2E pass; D-0017)', () => {
    const ids = (isAdmin: boolean) =>
      settingsGroupsFor({ canAccessManagement: true, isAdmin, canOwnApiKeys: true, isDev: false }).flatMap((g) => g.items.map((i) => i.id))
    // W23c AGT-10: Review gate too (its GET / PUT answer a QA lead 403) — see the case below. D-0017 (GPT-6): MFA &
    // lockout and Retention & purge show a non-admin only "Admin access required", whatever their GET allows.
    expect(ITEMS.filter((i) => i.requires === 'admin').map((i) => i.id)).toEqual(['retention', 'review-gate', 'sso', 'mfa-policy', 'assistants', 'system-health', 'feature-flags'])
    for (const id of ['sso', 'feature-flags', 'mfa-policy', 'retention']) expect(ids(false)).not.toContain(id)
    // A QA lead keeps the management pages it can use.
    expect(ids(false)).toEqual(expect.arrayContaining(['team-channels', 'users', 'audit']))
    expect(ids(true)).toEqual(expect.arrayContaining(['sso', 'feature-flags', 'mfa-policy', 'retention']))
  })

  // D-0017 (GPT-6): a management route whose page shows a non-admin nothing but "Admin access required" is an
  // admin item, whatever its GET allows (MFA's GET answers a QA lead 200, retention's any project member): a QA
  // lead offered MFA & lockout and Retention & purge opened only the refusal.
  it('every settings page that refuses a non-admin outright is an admin-only item (D-0017)', () => {
    const PAGES = import.meta.glob('../../pages/settings/*.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
    const start = APP.indexOf('const managementRoutes: AppRoute[] = [')
    const block = APP.slice(start, APP.indexOf('\n]\n', start))
    const refusing = Array.from(block.matchAll(/path:\s*'([^']+)',\s*component:\s*(\w+)/g)).flatMap(([, path, component]) => {
      const file = APP.match(new RegExp(`const ${component} = lazy\\(\\(\\) => import\\('@/pages/settings/(\\w+)'\\)`))?.[1]
      const source = file ? PAGES[`../../pages/settings/${file}.tsx`] : undefined
      return source?.includes('title="Admin access required"') ? [`/${path}`] : []
    })
    // Feature flags, SSO, MFA & lockout, Connected assistants, Retention & purge (Review gate refuses in its own words).
    expect(refusing.sort()).toEqual(['/settings/assistants', '/settings/feature-flags', '/settings/mfa-policy', '/settings/retention', '/settings/sso'])
    for (const to of refusing) {
      const item = ITEMS.find((i) => i.to === to)
      expect(item, `${to} is listed`).toBeDefined()
      expect(item?.requires, `${to} refuses a non-admin outright`).toBe('admin')
    }
  })

  it('Review gate is the AI group\'s admin-only item after AI agents (W23c AGT-10)', () => {
    const ai = SETTINGS_GROUPS.find((g) => g.id === 'ai')
    const ids = ai?.items.map((i) => i.id) ?? []
    expect(ids.indexOf('review-gate')).toBe(ids.indexOf('ai-agents') + 1)
    expect(ITEMS.find((i) => i.id === 'review-gate')).toMatchObject({
      label: 'Review gate',
      description: 'When unreviewed reports stop leaving TestLookup',
      to: '/settings/review-gate',
      requires: 'admin',
    })
    const lead = settingsGroupsFor({ canAccessManagement: true, isAdmin: false, canOwnApiKeys: true, isDev: false })
    const admin = settingsGroupsFor({ canAccessManagement: true, isAdmin: true, canOwnApiKeys: true, isDev: false })
    expect(lead.flatMap((g) => g.items.map((i) => i.id))).not.toContain('review-gate')
    expect(admin.flatMap((g) => g.items.map((i) => i.id))).toContain('review-gate')
    expect(activeSettingsItem('/settings/review-gate', '')?.id).toBe('review-gate')
  })

  it('a viewer sees their own pages and the Workflow editor anyone can open, nothing that would redirect them', () => {
    const groups = settingsGroupsFor({ canAccessManagement: false, isAdmin: false, canOwnApiKeys: false, isDev: false })
    expect(groups.map((g) => [g.label, g.items.map((i) => i.id)])).toEqual([
      ['Account', ['profile', 'my-notifications', 'my-assistants']],
      ['Integrations', ['digests']],
      // Pipeline runs is in the sidebar's own entry for using the AI features (issue 991), not here.
      ['AI', ['workflows']],
    ])
  })

  it('a QA engineer also sees My API keys: the API lets them own keys (the Users page it lived on is QA lead+)', () => {
    const groups = settingsGroupsFor({ canAccessManagement: false, isAdmin: false, canOwnApiKeys: true, isDev: false })
    expect(groups[0].items.map((i) => i.id)).toEqual(['profile', 'my-notifications', 'my-api-keys', 'my-assistants'])
  })

  it('seed data is listed in development builds only', () => {
    const ids = (dev: boolean) => settingsGroupsFor({ canAccessManagement: true, isAdmin: true, canOwnApiKeys: true, isDev: dev }).flatMap((g) => g.items.map((i) => i.id))
    expect(ids(true)).toContain('seed-data')
    expect(ids(false)).not.toContain('seed-data')
  })
})

describe('settings sub-nav: which item a page is', () => {
  const active = (path: string, search = '') => activeSettingsItem(path, search)?.id ?? null

  it('the page itself, the longest route first', () => {
    expect(active('/settings/profile')).toBe('profile')
    // Not an Admin page any more (issue 991): the sidebar's entry for the AI features owns it.
    expect(active('/agents')).toBeNull()
    expect(active('/agents/workflows')).toBe('workflows')
    expect(active('/projects')).toBe('projects')
  })

  it('one page with tabs: the tab picks its item, else the page’s own entry', () => {
    expect(active('/users')).toBe('users')
    expect(active('/users', '?tab=project-members')).toBe('members')
    expect(active('/users', '?tab=users')).toBe('users')
    const members = ITEMS.find((i) => i.id === 'members')
    expect(members).toBeDefined()
    expect(settingsItemHref(members as (typeof ITEMS)[number])).toBe('/users?tab=project-members')
  })

  it('the index and a page outside settings are no item', () => {
    expect(active('/settings')).toBeNull()
    expect(active('/runs')).toBeNull()
  })
})

describe('isSettingsAreaPath', () => {
  it('settings and the Admin item’s pages; not /policies (its home is Releases), not a lookalike prefix', () => {
    for (const path of ['/settings', '/settings/profile', '/projects', '/users', '/ownership', '/activity', '/agents/workflows']) {
      expect(isSettingsAreaPath(path), path).toBe(true)
    }
    // /agents (Pipeline runs) is used, not configured: it left the Admin area with issue 991.
    for (const path of ['/policies', '/settingsfoo', '/runs', '/releases', '/agentsx', '/agents', '/agents/run/r1', '/chat']) {
      expect(isSettingsAreaPath(path), path).toBe(false)
    }
  })
})
