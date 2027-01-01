/**
 * One name per destination (issue 991): for every route in `App.tsx`, the label
 * of the link that leads to the page, the page's own heading and the browser
 * tab title are the same words.
 *
 * Where each of the three comes from:
 *   - the label: the sidebar item (`navConfig.ts`), else the section tab, else
 *     the Admin item (`settingsNav.ts`), else a link named in OTHER_LINKS (the
 *     Help menu, a button), which is looked up in that file's source;
 *   - the heading: every `<PageHeader title=…>` of the routed page module,
 *     read from its source (a constant is followed to its definition);
 *   - the tab title: `routeDocumentTitle` (what the tab reads before the page
 *     draws); once the page has drawn, `PageHeader` sets the tab title from
 *     the heading itself (PageHeader.test.tsx), so equal words stay equal.
 *
 * The rules this holds, and states where a reader would ask:
 *   1. A sidebar item's own page carries the item's label, also when the
 *      section's first tab has another word (Runs opens "Runs", its tab reads
 *      History; Reports opens "Reports", its tab reads Summary).
 *   2. Any other tab's page carries the tab's label (Live, Compare, Value).
 *   3. An Admin page carries its Admin item's label. An Admin item that opens
 *      a tab of a page (`tab`) is that tab's label on the page.
 *   4. A page that shows ONE thing is titled by the thing (the run's name, the
 *      suite's name); until it has loaded, and in the tab before the page
 *      draws, by the kind of thing in the singular (Run, Suite). A list with
 *      one row opened keeps the list's name (Releases, Run gate).
 *   5. Names are in sentence case.
 *
 * Reading source text has limits, said here rather than left to be found: a
 * heading drawn by a child component is not seen (the page then reads as
 * "no heading" and fails, unless listed in NO_HEADING with the reason), and a
 * title built at run time counts as "dynamic" (allowed only on a page of rule
 * 4, and only when it names the thing).
 */
import { describe, expect, it } from 'vitest'
import { ADMIN_ITEM, NAV_ITEMS, type NavItem } from '@/components/layout/navConfig'
import { SETTINGS_GROUPS, type SettingsGroup } from '@/components/layout/settingsNav'
import {
  BASE_DOCUMENT_TITLE,
  DETAIL_ROUTE_TITLES,
  ROUTE_TITLES,
  formatDocumentTitle,
  routeDocumentTitle,
} from '@/hooks/useDocumentTitle'

// Sources as text through Vite, never `node:fs` (see routeScope.ratchet.test.ts
// for why). The options are written out at each call: Vite reads them statically.
const SOURCES: Record<string, string> = {
  ...(import.meta.glob('../App.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
  ...(import.meta.glob(['../pages/**/*.tsx', '!../pages/**/*.test.tsx'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
  // Where a page's title constant lives when it is shared with the page's tests.
  ...(import.meta.glob(['../**/*Model.ts', '!../**/*.test.ts'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
  ...(import.meta.glob('../components/layout/HelpMenuItems.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
}

const SUFFIX = ` · ${BASE_DOCUMENT_TITLE}`

/**
 * Pages reached from a link that is neither the sidebar, a section tab nor an
 * Admin item: the name, the file that draws the link, and the text that must
 * be in that file (so the label is on screen, not only written here).
 */
const OTHER_LINKS: Record<string, { name: string; file: string; text: string }> = {
  '/getting-started': { name: 'Getting started', file: 'components/layout/HelpMenuItems.tsx', text: "{ to: '/getting-started', label: 'Getting started'" },
  '/docs': { name: 'Documentation', file: 'components/layout/HelpMenuItems.tsx', text: "{ to: '/docs', label: 'Documentation'" },
  '/releases/attribution-rules': {
    name: 'Attribution rules',
    file: 'pages/ReleasesPage.tsx',
    text: "{ label: 'Attribution rules', onClick: () => navigate('/releases/attribution-rules') }",
  },
}

/** Reached by typing in the top bar's search box, which has a placeholder and no label: the page names itself. */
const SELF_NAMED: Record<string, string> = { '/search': 'Search' }

/**
 * Pages with no heading of their own, and why. The tab title still follows the
 * label. An entry whose page gains a `PageHeader` fails, so it cannot go stale.
 */
const NO_HEADING: Record<string, string> = {
  '/chat': 'Ask AI is a full-height conversation (list and transcript); the sidebar item stays highlighted',
}

/**
 * Rule 4. `kind`: the title before the thing has loaded, and in the tab before
 * the page draws. `thing`: what a title built at run time must contain to count
 * as naming the thing. No `thing`: the list page with one row opened, which
 * keeps the list's name (`kind` is then that name).
 */
const DETAIL_ROUTES: Record<string, { kind: string; thing?: RegExp }> = {
  '/docs/:docId': { kind: 'Documentation' },
  '/runs/:runId': { kind: 'Run', thing: /runBuildLabel\(run\)/ },
  '/runs/:runId/tests/:testId': { kind: 'Test result', thing: /\btc\.test_name\b/ },
  '/suites/:suiteId': { kind: 'Suite', thing: /\bsuite\.name\b/ },
  '/canonical-test-cases/:canonicalId': { kind: 'Test', thing: /\bcanonical\.test_name\b/ },
  '/release-gate/:runId': { kind: 'Run gate' },
  '/releases/:releaseId': { kind: 'Releases' },
  // "New Policy" is the button that opens it; an existing policy reads "Edit: <name>" or "View: <name>".
  '/policies/:policyId': { kind: 'Gate policy', thing: /\$\{name\}/ },
  // The assistant's request, in its own words; until it has loaded, what the page is for.
  '/mcp-approvals/:approvalId': { kind: 'Approve a request from your assistant', thing: /^summary$/ },
}

/** Signed-out pages and the two without the app's navigation: no label leads to them, so nothing to compare. */
const OUTSIDE_THE_SHELL = [
  '/login', '/sso/callback', '/accept-invite', '/register', '/forgot-password', '/reset-password/confirm',
  '/reset-password', '/oauth/authorize', '/__charts', '/__primitives', '/__ux-primitives',
]

/** Words a sentence-case name may write with capitals after the first word. */
const PROPER = new Set(['AI', 'API', 'GitHub', 'GitLab', 'SSO', 'MFA', 'LLM', '(SMTP)', 'TestLookup'])

function isSentenceCase(name: string): boolean {
  const words = name.split(/\s+/).filter((w) => /[A-Za-z]/.test(w))
  if (words.length === 0 || !/^[A-Z(]/.test(words[0])) return false
  return words.slice(1).every((w) => PROPER.has(w) || w === w.toLowerCase())
}

interface Title {
  /** The words, when the title is a string in the source (directly or through a constant). */
  literal: string | null
  /** The expression as written, for a title built at run time. */
  expr: string
}

/** `./x` or `@/x` from `fromFile` (a key of SOURCES without the leading `../`), as such a key. */
function resolveImport(fromFile: string, spec: string): string {
  if (spec.startsWith('@/')) return spec.slice(2)
  const parts = fromFile.split('/').slice(0, -1)
  for (const seg of spec.split('/')) {
    if (seg === '.') continue
    if (seg === '..') parts.pop()
    else parts.push(seg)
  }
  return parts.join('/')
}

/** The string a constant of `file` holds: defined there, or imported from a module in `sources`. */
function constantValue(name: string, file: string, sources: Record<string, string>): string | null {
  const src = sources[`../${file}`] ?? ''
  const own = new RegExp(`\\bconst ${name}\\s*=\\s*(['"])([^'"\\n]*)\\1`).exec(src)
  if (own) return own[2]
  const imported = new RegExp(`import\\s*\\{[^}]*\\b${name}\\b[^}]*\\}\\s*from\\s*'([^']+)'`).exec(src)
  if (!imported) return null
  const target = `${resolveImport(file, imported[1])}.ts`
  const there = new RegExp(`\\bexport const ${name}\\s*=\\s*(['"])([^'"\\n]*)\\1`).exec(sources[`../${target}`] ?? '')
  return there ? there[2] : null
}

/** Every `<PageHeader … title=… >` of a page source. */
function pageHeaderTitles(file: string, sources: Record<string, string>): Title[] {
  const src = sources[`../${file}`] ?? ''
  const out: Title[] = []
  for (const open of src.matchAll(/<PageHeader\b/g)) {
    // To the end of the opening tag: the first `>` outside braces that is not an arrow's.
    let depth = 0
    let end = open.index + open[0].length
    for (; end < src.length; end += 1) {
      const c = src[end]
      if (c === '{') depth += 1
      else if (c === '}') depth -= 1
      else if (c === '>' && depth === 0 && src[end - 1] !== '=') break
    }
    const tag = src.slice(open.index, end)
    const quoted = /\stitle="([^"]*)"/.exec(tag)
    if (quoted) {
      out.push({ literal: quoted[1], expr: quoted[0].trim() })
      continue
    }
    const braced = /\stitle=\{/.exec(tag)
    if (!braced) {
      out.push({ literal: null, expr: '(no title prop)' })
      continue
    }
    let i = braced.index + braced[0].length
    let d = 1
    const start = i
    for (; i < tag.length && d > 0; i += 1) {
      if (tag[i] === '{') d += 1
      else if (tag[i] === '}') d -= 1
    }
    const expr = tag.slice(start, i - 1).trim().replace(/\s+/g, ' ')
    const plain = /^(['"])([^'"]*)\1$/.exec(expr)
    if (plain) out.push({ literal: plain[2], expr })
    else if (/^[A-Z][A-Z0-9_]*$/.test(expr)) out.push({ literal: constantValue(expr, file, sources), expr })
    else out.push({ literal: null, expr })
  }
  return out
}

interface AppRoute {
  path: string
  component: string
  /** `pages/Foo.tsx`, or null for a component that is not a lazily loaded page (the redirects). */
  file: string | null
}

function appRoutes(app: string): AppRoute[] {
  const pages = new Map<string, string>()
  for (const m of app.matchAll(/const (\w+) = lazy\(\(\) => import\('@\/(pages\/[\w/-]+)'\)\)/g)) pages.set(m[1], `${m[2]}.tsx`)
  return [...app.matchAll(/\{\s*path:\s*'([^']+)',\s*component:\s*(\w+)\b[^}]*\}/g)].map((m) => ({
    path: `/${m[1]}`,
    component: m[2],
    file: pages.get(m[2]) ?? null,
  }))
}

const example = (path: string) => path.replace(/:\w+/g, 'x1')

interface Label {
  name: string
  from: string
}

/** Rules 1 to 3: the label that leads to a path, and where it is. */
function labelFor(path: string, nav: readonly NavItem[], admin: NavItem, groups: readonly SettingsGroup[]): Label | null {
  const item = [...nav, admin].find((i) => i.to === path)
  if (item) return { name: item.label, from: `the sidebar item "${item.label}"` }
  for (const i of nav) {
    const tab = i.tabs?.find((t) => t.to === path)
    if (tab) return { name: tab.label, from: `the tab "${tab.label}" of ${i.label}` }
  }
  for (const group of groups) {
    const entry = group.items.find((s) => s.to === path && !s.tab)
    if (entry) return { name: entry.label, from: `Admin → ${group.label} → ${entry.label}` }
  }
  if (OTHER_LINKS[path]) return { name: OTHER_LINKS[path].name, from: `a link in ${OTHER_LINKS[path].file}` }
  if (SELF_NAMED[path]) return { name: SELF_NAMED[path], from: 'the page itself' }
  return null
}

interface Subject {
  app: string
  sources: Record<string, string>
  browserTitle: (pathname: string) => string
  nav: readonly NavItem[]
  admin: NavItem
  groups: readonly SettingsGroup[]
}

const REAL: Subject = {
  app: SOURCES['../App.tsx'],
  sources: SOURCES,
  browserTitle: routeDocumentTitle,
  nav: NAV_ITEMS,
  admin: ADMIN_ITEM,
  groups: SETTINGS_GROUPS,
}

interface Verdict {
  problems: string[]
  named: number
  details: number
  redirects: number
  /** route → the one name, for the report and the counts. */
  names: Map<string, string>
}

/** Everything that is not one name, as sentences. Pure, so the controls below can hand it a broken subject. */
function judge(subject: Subject): Verdict {
  const { app, sources, browserTitle, nav, admin, groups } = subject
  const problems: string[] = []
  const names = new Map<string, string>()
  const routes = appRoutes(app)
  let named = 0
  let details = 0
  let redirects = 0

  // What each page module is allowed, and required, to say, gathered over the routes it serves.
  const perFile = new Map<string, { allowed: Set<string>; required: Set<string>; things: RegExp[]; routes: string[] }>()
  const fileRules = (file: string) => {
    const known = perFile.get(file)
    if (known) return known
    const fresh = { allowed: new Set<string>(), required: new Set<string>(), things: [] as RegExp[], routes: [] as string[] }
    perFile.set(file, fresh)
    return fresh
  }

  for (const route of routes) {
    const here = example(route.path)
    if (!route.file) {
      // A redirect: it has no page, so no heading, and it must not claim a tab title either.
      redirects += 1
      if (!/Redirect$/.test(route.component)) problems.push(`${route.path}: ${route.component} is not a lazily loaded page and not a *Redirect; this check cannot read its heading`)
      if (browserTitle(here) !== BASE_DOCUMENT_TITLE) problems.push(`${route.path} only redirects, yet has the tab title "${browserTitle(here)}"`)
      continue
    }
    const rules = fileRules(route.file)
    rules.routes.push(route.path)

    if (route.path.includes(':')) {
      details += 1
      const detail = DETAIL_ROUTES[route.path]
      if (!detail) {
        problems.push(`${route.path}: a page that shows one thing has no entry in DETAIL_ROUTES (its kind, and what its title names)`)
        continue
      }
      names.set(route.path, detail.thing ? `(the thing) / ${detail.kind}` : detail.kind)
      rules.allowed.add(detail.kind)
      if (detail.thing) rules.things.push(detail.thing)
      if (browserTitle(here) !== detail.kind) problems.push(`${route.path}: the tab title before the page draws is "${browserTitle(here)}", not the kind "${detail.kind}"`)
      continue
    }

    named += 1
    const label = labelFor(route.path, nav, admin, groups)
    if (!label) {
      problems.push(`${route.path}: no label leads to this page (add it to navConfig.ts or settingsNav.ts, or name the link in OTHER_LINKS)`)
      continue
    }
    names.set(route.path, label.name)
    if (!isSentenceCase(label.name)) problems.push(`${route.path}: "${label.name}" (${label.from}) is not in sentence case`)
    // Two labels for one page must be the same words, except rule 1 (a sidebar item over its own first tab).
    const isSidebarHome = [...nav, admin].some((i) => i.to === route.path)
    const others = [
      ...(isSidebarHome ? [] : nav.flatMap((i) => (i.tabs ?? []).filter((t) => t.to === route.path).map((t) => t.label))),
      ...groups.flatMap((g) => g.items.filter((s) => s.to === route.path && !s.tab).map((s) => s.label)),
    ]
    // The Admin item of /settings is the Admin index itself; any other page keeps one label.
    for (const other of others) {
      if (other !== label.name) problems.push(`${route.path}: two labels lead here, "${label.name}" (${label.from}) and "${other}"`)
    }
    const tab = browserTitle(here)
    if (tab !== label.name) problems.push(`${route.path}: the tab title is "${tab}", the label is "${label.name}" (${label.from})`)
    if (formatDocumentTitle(tab) !== `${label.name}${SUFFIX}`) problems.push(`${route.path}: the composed tab title is "${formatDocumentTitle(tab)}"`)
    const link = OTHER_LINKS[route.path]
    if (link && !(sources[`../${link.file}`] ?? '').includes(link.text)) problems.push(`${route.path}: ${link.file} no longer holds the link text ${link.text}`)

    if (NO_HEADING[route.path]) {
      if (pageHeaderTitles(route.file, sources).length > 0) problems.push(`${route.path}: listed in NO_HEADING, but ${route.file} draws a PageHeader now; remove the entry`)
      continue
    }
    rules.allowed.add(label.name)
    rules.required.add(label.name)
  }

  for (const [file, rules] of perFile) {
    if (rules.required.size === 0 && rules.allowed.size === 0) continue
    const where = `${file} (${rules.routes.join(', ')})`
    const src = sources[`../${file}`]
    if (src === undefined) {
      problems.push(`${where}: the page source was not read`)
      continue
    }
    if (/<h1[\s>]/.test(src)) problems.push(`${where}: draws its own <h1>, which this check cannot compare; use PageHeader`)
    const titles = pageHeaderTitles(file, sources)
    if (titles.length === 0) {
      problems.push(`${where}: no heading found (no <PageHeader title=…> in the page module)`)
      continue
    }
    for (const title of titles) {
      if (title.literal !== null) {
        if (!rules.allowed.has(title.literal)) problems.push(`${where}: the heading "${title.literal}" is not ${[...rules.allowed].map((n) => `"${n}"`).join(' or ')}`)
      } else if (!rules.things.some((thing) => thing.test(title.expr))) {
        problems.push(`${where}: the heading {${title.expr}} is built at run time and does not name what the page shows`)
      }
    }
    for (const name of rules.required) {
      if (!titles.some((t) => t.literal === name)) problems.push(`${where}: no heading reads "${name}"`)
    }
    for (const thing of rules.things) {
      if (!titles.some((t) => t.literal === null && thing.test(t.expr))) problems.push(`${where}: no heading names the thing (${thing})`)
    }
  }

  // An Admin item that opens a tab of a page: the page's tab reads the item's label (rule 3).
  for (const group of groups) {
    for (const item of group.items) {
      if (!item.tab) continue
      const file = routes.find((r) => r.path === item.to)?.file
      const wanted = `{ id: '${item.tab}', label: '${item.label}' }`
      if (!file || !(sources[`../${file}`] ?? '').includes(wanted)) problems.push(`Admin → ${group.label} → ${item.label} opens ${item.to}?tab=${item.tab}, whose page has no tab ${wanted}`)
    }
  }

  return { problems, named, details, redirects, names }
}

const withSource = (file: string, change: (src: string) => string): Record<string, string> => ({
  ...SOURCES,
  [`../${file}`]: change(SOURCES[`../${file}`]),
})

describe('one name per destination: label, heading and tab title (issue 991)', () => {
  const verdict = judge(REAL)

  it('reads the route table and the pages (or every check below would pass over nothing)', () => {
    const routes = appRoutes(REAL.app)
    expect(routes.length).toBeGreaterThan(75)
    expect(new Set(routes.map((r) => r.path)).size).toBe([...REAL.app.matchAll(/\bpath: '([^']+)'/g)].length)
    expect(verdict.named).toBeGreaterThan(55)
    expect(verdict.details).toBe(Object.keys(DETAIL_ROUTES).length)
    expect(verdict.redirects).toBeGreaterThanOrEqual(8)
    // Every page module of a route was read, and its headings found.
    expect(pageHeaderTitles('pages/OverviewPage.tsx', SOURCES).map((t) => t.literal)).toEqual(['Home', 'Home'])
    expect(pageHeaderTitles('pages/settings/ExpectedRunsPage.tsx', SOURCES).map((t) => t.literal)).toEqual(['Expected runs', 'Expected runs'])
    expect(pageHeaderTitles('pages/TestCasePage.tsx', SOURCES)).toEqual([{ literal: null, expr: 'tc.test_name' }])
  })

  it('every route: the label that leads to it, its heading and its tab title are the same words', () => {
    expect(verdict.problems).toEqual([])
  })

  it.each([
    ['/overview', 'Home'],
    ['/runs', 'Runs'],
    ['/live', 'Live'],
    ['/deep-investigate', 'Root cause'],
    ['/test-management', 'Test cases'],
    ['/reports/summary', 'Reports'],
    ['/release-gate', 'Run gate'],
    ['/agents', 'Pipeline runs'],
    ['/settings', 'Admin'],
    ['/settings/sso', 'SSO & identity'],
    ['/activity', 'Activity log'],
  ])('%s is "%s" in the tab, and nowhere another name', (path, name) => {
    expect(verdict.names.get(path)).toBe(name)
    expect(formatDocumentTitle(routeDocumentTitle(path))).toBe(`${name}${SUFFIX}`)
  })

  it('a page that shows one thing: the kind in the tab until the thing has loaded (rule 4)', () => {
    expect(routeDocumentTitle('/runs/9f1c')).toBe('Run')
    expect(routeDocumentTitle('/runs/9f1c/tests/77')).toBe('Test result')
    expect(routeDocumentTitle('/suites/12')).toBe('Suite')
    expect(routeDocumentTitle('/releases/4')).toBe('Releases')
    expect(routeDocumentTitle('/release-gate/9f1c')).toBe('Run gate')
    expect(routeDocumentTitle('/policies/new')).toBe('Gate policy')
    // Every pattern is some route's: none is left over from a route that is gone.
    const examples = appRoutes(REAL.app).filter((r) => r.path.includes(':')).map((r) => example(r.path))
    for (const [pattern] of DETAIL_ROUTE_TITLES) expect(examples.some((p) => pattern.test(p)), String(pattern)).toBe(true)
  })

  it('the tab-title table names no address the app does not serve', () => {
    const served = new Set([...appRoutes(REAL.app).map((r) => r.path), ...OUTSIDE_THE_SHELL])
    expect(Object.keys(ROUTE_TITLES).filter((path) => !served.has(path))).toEqual([])
    // And the pages outside the shell are the ones App.tsx routes outside it.
    const outside = [...REAL.app.matchAll(/<Route path="(\/[^"*]+)"/g)].map((m) => m[1])
    expect(outside.sort()).toEqual([...OUTSIDE_THE_SHELL].sort())
  })

  it('names are in sentence case', () => {
    expect(isSentenceCase('Test cases')).toBe(true)
    expect(isSentenceCase('Email (SMTP) & channels')).toBe(true)
    expect(isSentenceCase('Test Case Management')).toBe(false)
    expect([...verdict.names.values()].filter((n) => !n.startsWith('(the thing)') && !isSentenceCase(n))).toEqual([])
  })

  describe('controls: each kind of mismatch is reported', () => {
    it('a heading that differs from the label (Home → "Dashboard")', () => {
      const sources = withSource('pages/OverviewPage.tsx', (s) => s.replace('title="Home"', 'title="Dashboard"'))
      expect(sources['../pages/OverviewPage.tsx']).not.toBe(SOURCES['../pages/OverviewPage.tsx'])
      expect(judge({ ...REAL, sources }).problems).toEqual([
        'pages/OverviewPage.tsx (/overview): the heading "Dashboard" is not "Home"',
      ])
    })

    it('a tab title that differs from the label (Pipeline runs → "Agents")', () => {
      const browserTitle = (p: string) => (p === '/agents' ? 'Agents' : routeDocumentTitle(p))
      expect(judge({ ...REAL, browserTitle }).problems).toEqual([
        '/agents: the tab title is "Agents", the label is "Pipeline runs" (the sidebar item "Pipeline runs")',
        '/agents: the composed tab title is "Agents · TestLookup"',
      ])
    })

    it('a renamed sidebar label, until the heading and the tab title follow', () => {
      const nav = NAV_ITEMS.map((i) => (i.id === 'suites' ? { ...i, label: 'Test suites' } : i))
      expect(judge({ ...REAL, nav }).problems).toEqual([
        '/suites: the tab title is "Suites", the label is "Test suites" (the sidebar item "Test suites")',
        '/suites: the composed tab title is "Suites · TestLookup"',
        'pages/SuitesPage.tsx (/suites): the heading "Suites" is not "Test suites"',
        'pages/SuitesPage.tsx (/suites): no heading reads "Test suites"',
      ])
    })

    it('a renamed Admin item, and a label not in sentence case', () => {
      const groups = SETTINGS_GROUPS.map((g) => ({ ...g, items: g.items.map((s) => (s.id === 'storage' ? { ...s, label: 'Data & Storage' } : s)) }))
      const found = judge({ ...REAL, groups }).problems
      expect(found).toContain('/settings/storage: "Data & Storage" (Admin → System → Data & Storage) is not in sentence case')
      expect(found).toContain('pages/settings/StoragePage.tsx (/settings/storage): no heading reads "Data & Storage"')
    })

    it('a route nothing leads to', () => {
      const app = REAL.app.replace("{ path: 'overview', component: OverviewPage },", "{ path: 'overview', component: OverviewPage },\n  { path: 'brand-new', component: OverviewPage },")
      expect(app).not.toBe(REAL.app)
      expect(judge({ ...REAL, app }).problems).toEqual([
        '/brand-new: no label leads to this page (add it to navConfig.ts or settingsNav.ts, or name the link in OTHER_LINKS)',
      ])
    })

    it('a new page that shows one thing, with no rule written for it', () => {
      const app = REAL.app.replace("{ path: 'suites', component: SuitesPage },", "{ path: 'suites', component: SuitesPage },\n  { path: 'widgets/:widgetId', component: SuitesPage },")
      expect(judge({ ...REAL, app }).problems).toEqual([
        '/widgets/:widgetId: a page that shows one thing has no entry in DETAIL_ROUTES (its kind, and what its title names)',
      ])
    })

    it('a page with no heading, and a page whose heading is built at run time', () => {
      const none = withSource('pages/TrendsPage.tsx', (s) => s.replace(/<PageHeader\b/g, '<Header'))
      expect(judge({ ...REAL, sources: none }).problems).toEqual([
        'pages/TrendsPage.tsx (/trends): no heading found (no <PageHeader title=…> in the page module)',
      ])
      const built = withSource('pages/TrendsPage.tsx', (s) => s.replace('title="Trends"', 'title={`Trends for ${project}`}'))
      expect(judge({ ...REAL, sources: built }).problems).toEqual([
        'pages/TrendsPage.tsx (/trends): the heading {`Trends for ${project}`} is built at run time and does not name what the page shows',
        'pages/TrendsPage.tsx (/trends): no heading reads "Trends"',
      ])
    })

    it('a detail page that stops naming the thing it shows', () => {
      const sources = withSource('pages/SuiteCasesPage.tsx', (s) => s.replace(/title=\{suite\.is_default[^\n]*\}/, 'title="Suite details"'))
      expect(sources['../pages/SuiteCasesPage.tsx']).not.toBe(SOURCES['../pages/SuiteCasesPage.tsx'])
      expect(judge({ ...REAL, sources }).problems).toEqual([
        'pages/SuiteCasesPage.tsx (/suites/:suiteId): the heading "Suite details" is not "Suite"',
        'pages/SuiteCasesPage.tsx (/suites/:suiteId): no heading names the thing (/\\bsuite\\.name\\b/)',
      ])
    })

    it('a redirect that claims a tab title, and an Admin tab whose page has another word for it', () => {
      const browserTitle = (p: string) => (p === '/flaky-coach' ? 'Flaky coach' : routeDocumentTitle(p))
      expect(judge({ ...REAL, browserTitle }).problems).toEqual(['/flaky-coach only redirects, yet has the tab title "Flaky coach"'])
      const sources = withSource('pages/UserManagementPage.tsx', (s) => s.replace("label: 'Members & access'", "label: 'Project access'"))
      expect(judge({ ...REAL, sources }).problems).toEqual([
        "Admin → Project → Members & access opens /users?tab=project-members, whose page has no tab { id: 'project-members', label: 'Members & access' }",
      ])
    })
  })
})
