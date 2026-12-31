/**
 * The ratchet for the four-dimension table in `routeScope.ts`: the table must
 * keep describing what the pages do.
 *
 * The scope strip tells the reader, on every page, whether the numbers on
 * screen are filtered by the release in the top bar. If the table drifts, the
 * strip says "not filtered by release" over a list that is, or names a release
 * over numbers that ignore it: the confusion the strip exists to end, with a
 * label on it. So this reads the sources, never the table, to decide what a
 * page does, and fails when the two disagree:
 *
 *   1. a route in `App.tsx` with no row, or a row for a route that is gone;
 *   2. a page that starts or stops reading the top bar's release;
 *   3. a page that starts or stops reading the shared time window, or whose
 *      own window options differ from the row's;
 *   4. a page whose suite filter moved (address, page-local, none).
 *
 * How a page "reads the release". The release reaches a request in one way: a
 * call to `useReleaseScope()`. Almost no page calls it; pages call data hooks
 * (`useRuns`, `useCoverage`, ...) that do. So the check follows calls, function
 * by function, from the page's default export through `pages/`, `components/`
 * and `hooks/`, and asks whether any path ends at that call. File by file would
 * be wrong in both directions: `hooks/useRuns.ts` holds `useRuns` (scoped) and
 * `useRun` (one run by id, not scoped).
 *
 * Its limits, stated rather than left to be found:
 *   - it is text, not a type checker: a hook passed around as a value, a
 *     re-export (`export { x } from`), or a component chosen from a map is not
 *     followed;
 *   - it cannot tell `applied` from `part`: that is a judgement in the table;
 *   - project `any` against `none` is not checked here (the older ratchet holds
 *     `single` to the shared prompt).
 */
import { describe, expect, it } from 'vitest'
import { declaredRoutes, routeDimensions, singleProjectRoutes } from './routeScope'

/**
 * Sources as text, through Vite (see `routeScope.ratchet.test.ts` for why not
 * `node:fs`, and why the options are written out at each call). Tests are left
 * out: a test may call anything.
 */
const SOURCES: Record<string, string> = {
  ...(import.meta.glob('../App.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
  ...(import.meta.glob(['../pages/**/*.{ts,tsx}', '!**/*.test.*'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>),
  ...(import.meta.glob(['../components/**/*.{ts,tsx}', '!**/*.test.*'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>),
  ...(import.meta.glob(['../hooks/**/*.{ts,tsx}', '!**/*.test.*'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>),
  ...(import.meta.glob(['../routing/**/*.{ts,tsx}', '!**/*.test.*'], {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>),
}

/** `src`-relative path → source. */
const FILES = new Map(Object.entries(SOURCES).map(([key, src]) => [key.replace(/^\.\.\//, ''), src]))

// ---------------------------------------------------------------------------
// A small reader of "who calls what"
// ---------------------------------------------------------------------------

function normalize(path: string): string {
  const out: string[] = []
  for (const part of path.split('/')) {
    if (part === '..') out.pop()
    else if (part !== '.' && part !== '') out.push(part)
  }
  return out.join('/')
}

function resolveImportIn(from: string, spec: string, files: Map<string, string>): string | null {
  let base: string
  if (spec.startsWith('@/')) base = spec.slice(2)
  else if (spec.startsWith('.')) base = normalize(`${from.slice(0, from.lastIndexOf('/') + 1)}${spec}`)
  else return null
  return [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`].find((c) => files.has(c)) ?? null
}

interface ParsedFile {
  /** Local name → the declaration it is in another file. */
  imports: Map<string, { file: string; name: string }>
  /** Top-level function / const → its text. */
  decls: Map<string, string>
  /** The name the default export is declared under. */
  defaultName: string | null
}

const DECLARATION = /^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+(\w+)|^(?:export\s+)?const\s+(\w+)\b/
const TOP_LEVEL = /^(?:export|const|function|async function|class|type|interface|let|var|import)\b/

function parseSource(file: string, files: Map<string, string>): ParsedFile {
  const src = files.get(file) ?? ''
  const resolveImport = (from: string, spec: string) => resolveImportIn(from, spec, files)
  const imports: ParsedFile['imports'] = new Map()
  for (const m of src.matchAll(/import\s+(type\s+)?([^'"]*?)\s+from\s+['"]([^'"]+)['"]/g)) {
    if (m[1]) continue
    const target = resolveImport(file, m[3])
    if (!target) continue
    const clause = m[2]
    const defaultImport = clause.trim().startsWith('{') ? null : clause.match(/^\s*(\w+)/)
    if (defaultImport) imports.set(defaultImport[1], { file: target, name: 'default' })
    const named = clause.match(/\{([^}]*)\}/)
    for (const part of named ? named[1].split(',') : []) {
      const text = part.trim()
      if (!text || text.startsWith('type ')) continue
      const [original, local] = text.split(/\s+as\s+/)
      imports.set((local ?? original).trim(), { file: target, name: original.trim() })
    }
  }
  // `const X = lazy(() => import('…'))`, and `const loadX = () => import('…')` + `lazy(loadX)`.
  for (const m of src.matchAll(/const\s+(\w+)\s*=\s*\w+\(\s*\(\)\s*=>\s*import\(\s*['"]([^'"]+)['"]\s*\)\s*\)/g)) {
    const target = resolveImport(file, m[2])
    if (target) imports.set(m[1], { file: target, name: 'default' })
  }
  const loaders = new Map<string, string>()
  for (const m of src.matchAll(/const\s+(\w+)\s*=\s*\(\)\s*=>\s*import\(\s*['"]([^'"]+)['"]\s*\)/g)) loaders.set(m[1], m[2])
  for (const m of src.matchAll(/const\s+(\w+)\s*=\s*\w+\(\s*(\w+)\s*\)/g)) {
    const spec = loaders.get(m[2])
    const target = spec ? resolveImport(file, spec) : null
    if (target) imports.set(m[1], { file: target, name: 'default' })
  }

  const decls = new Map<string, string>()
  let defaultName: string | null = null
  let current: string | null = null
  for (const line of src.split('\n')) {
    const declared = line.match(DECLARATION)
    if (declared) {
      current = declared[1] ?? declared[2]
      decls.set(current, '')
      if (/^export\s+default\s/.test(line)) defaultName = current
    } else if (TOP_LEVEL.test(line)) {
      current = null
      const named = line.match(/^export\s+default\s+(?:\w+\()*(\w+)/)
      if (named) defaultName = named[1]
    }
    if (current) decls.set(current, `${decls.get(current)}${line}\n`)
  }
  return { imports, decls, defaultName }
}

const parsed = new Map<string, ParsedFile>()
function parse(file: string): ParsedFile {
  let out = parsed.get(file)
  if (!out) {
    out = parseSource(file, FILES)
    parsed.set(file, out)
  }
  return out
}

/** A call `name(` / `name<T>(`, or an element `<Name`. */
const USE = /(?<![\w.$])([A-Za-z_]\w*)\s*(?:<[^<>()]*>)?\(|<([A-Z]\w*)[\s/>]/g

interface ReaderOptions {
  /** `file#name` declarations that are not followed (and are not themselves a read). */
  stop?: readonly string[]
  /** Calls that do not count: `[identifier, pattern]`: the identifier is skipped in a body where the pattern matches. */
  optOut?: readonly (readonly [string, RegExp])[]
  /** Parse this instead of the globbed sources (the positive controls). */
  files?: Map<string, string>
}

/**
 * `reads(file, name)`: the chain of declarations from `file#name` to one whose
 * text matches `seed`, or `null`.
 */
function makeReader(seed: RegExp, options: ReaderOptions = {}) {
  const stop = new Set(options.stop ?? [])
  const local = options.files
  const cache = new Map<string, ParsedFile>()
  const parseOf = (file: string): ParsedFile => {
    if (!local) return parse(file)
    let out = cache.get(file)
    if (!out) {
      out = parseSource(file, local)
      cache.set(file, out)
    }
    return out
  }
  const memo = new Map<string, string[] | null>()
  function reads(file: string, name: string): string[] | null {
    const key = `${file}#${name}`
    if (stop.has(key)) return null
    if (memo.has(key)) return memo.get(key) ?? null
    memo.set(key, null) // a cycle answers "no" on the way round
    const { imports, decls, defaultName } = parseOf(file)
    const real = name === 'default' ? defaultName : name
    const body = real ? decls.get(real) : undefined
    let found: string[] | null = null
    if (body !== undefined && real) {
      if (seed.test(body)) found = [`${file}#${real}`]
      else {
        const seen = new Set<string>([real])
        for (const m of body.matchAll(USE)) {
          const id = m[1] ?? m[2]
          if (seen.has(id)) continue
          seen.add(id)
          if (options.optOut?.some(([ident, pattern]) => ident === id && pattern.test(body))) continue
          const imported = imports.get(id)
          const next = imported ? reads(imported.file, imported.name) : decls.has(id) ? reads(file, id) : null
          if (next) {
            found = [`${file}#${real}`, ...next]
            break
          }
        }
      }
    }
    memo.set(key, found)
    return found
  }
  return reads
}

// ---------------------------------------------------------------------------
// The route table, from App.tsx
// ---------------------------------------------------------------------------

interface AppRoute {
  route: string
  component: string
  /** The page module, `null` for a component that is not a lazy page import (the eager redirects). */
  file: string | null
}

function appRoutes(): AppRoute[] {
  const app = FILES.get('App.tsx') ?? ''
  const lazy = new Map<string, string>()
  for (const m of app.matchAll(/const (\w+) = lazy\(\(\) => import\('@\/([\w/-]+)'\)\)/g)) lazy.set(m[1], `${m[2]}.tsx`)
  const out: AppRoute[] = []
  // `[^}]*`: a management route may carry `releases: true` after the component.
  for (const m of app.matchAll(/\{\s*path:\s*'([^']+)',\s*component:\s*(\w+)[^}]*\}/g)) {
    out.push({ route: `/${m[1]}`, component: m[2], file: lazy.get(m[2]) ?? null })
  }
  return out
}

/** A component that shows nothing of its own: it sends the reader to another route. */
const isRedirect = (route: AppRoute) => /Redirect$/.test(route.component)

// ---------------------------------------------------------------------------
// What counts as a read, and what does not
// ---------------------------------------------------------------------------

/**
 * Release readers that are NOT the page's data being filtered. Each is here
 * for a reason; a new one needs one too.
 */
const RELEASE_NOT_A_DATA_READ = [
  // Marks a panel that is NOT filtered by the release (it reads the selection to decide whether to show).
  'components/ui/AllReleasesBadge.tsx#default',
  // A chart's zoom is remembered per release; the chart's data comes from its own section.
  'components/charts/zoom/useChartZoom.ts#useChartZoom',
  // Navigates away when the release changes; fetches nothing.
  'hooks/useReleaseChangeRedirect.ts#useReleaseChangeRedirect',
  // What a saved view captures; the page's data hooks are followed on their own.
  'components/reports/useReportViewsMenu.ts#useReportViewsMenu',
  // The names offered in a suite dropdown. The page's numbers come from other reads.
  'hooks/useSuiteOptions.ts#useSuiteOptions',
]

/**
 * A `useRuns` call that names `ignoreGlobalRelease` or its own `projectId`
 * sends no release (`hooks/useRuns.ts`), and `useSuiteDetail` with
 * `releaseScoped: false` likewise. A body where every such call opts out does
 * not read the release; one opt-out beside a plain call still does, which the
 * patterns below cannot see, so they are only applied where the body has
 * exactly one call (checked in `optsOut`).
 */
function optsOut(identifier: string, flag: RegExp): readonly [string, RegExp] {
  // One call of `identifier` in the body, and the flag inside its parentheses.
  return [identifier, new RegExp(`^(?![\\s\\S]*${identifier}\\([\\s\\S]*${identifier}\\()[\\s\\S]*${identifier}\\([^)]*${flag.source}`)]
}
const RELEASE_OPT_OUTS = [optsOut('useRuns', /\{\s*projectId\s*\}/), optsOut('useRuns', /ignoreGlobalRelease:\s*true/)]

/**
 * Pages whose release read is real but is not the page's content. `stop`: a
 * declaration inside the page that is not followed. `ignore`: an identifier
 * the page's own default export calls. Each has `because`, and the check below
 * fails when the page gains ANY OTHER path to the release.
 */
const RELEASE_READ_IS_INCIDENTAL: Record<string, { stop?: string[]; ignore?: string[]; because: string }> = {
  '/runs/compare': {
    ignore: ['useRuns'],
    because: 'its one useRuns read fills the suite dropdown; the comparison is two runs by id',
  },
}

/** The window store read by something that is not the page's window. */
const WINDOW_NOT_A_PAGE_WINDOW = [
  'components/charts/zoom/useChartZoom.ts#useChartZoom',
  'components/reports/useReportViewsMenu.ts#useReportViewsMenu',
]

const RELEASE_SEED = /useReleaseScope\(/
const WINDOW_SEED = /useTimeWindowStore\(/

function releaseChain(route: AppRoute): string[] | null {
  if (!route.file) return null
  const incidental = RELEASE_READ_IS_INCIDENTAL[route.route]
  const ignore = (incidental?.ignore ?? []).map((id) => [id, /[\s\S]/] as const)
  // The ignore list applies to the PAGE's own default export only: its body is
  // the one that matches first, and a nested declaration is a `stop`.
  const reads = makeReader(RELEASE_SEED, {
    stop: [...RELEASE_NOT_A_DATA_READ, ...(incidental?.stop ?? [])],
    optOut: RELEASE_OPT_OUTS,
  })
  if (ignore.length === 0) return reads(route.file, 'default')
  const page = parse(route.file)
  const body = page.defaultName ? page.decls.get(page.defaultName) ?? '' : ''
  if (RELEASE_SEED.test(body)) return [`${route.file}#${page.defaultName}`]
  const ignored = new Set(incidental?.ignore)
  for (const m of body.matchAll(USE)) {
    const id = m[1] ?? m[2]
    if (ignored.has(id)) continue
    const imported = page.imports.get(id)
    const next = imported ? reads(imported.file, imported.name) : page.decls.has(id) && id !== page.defaultName ? reads(route.file, id) : null
    if (next) return [`${route.file}#${page.defaultName}`, ...next]
  }
  return null
}

const windowReads = makeReader(WINDOW_SEED, { stop: WINDOW_NOT_A_PAGE_WINDOW })
const suiteInAddress = makeReader(/\.get\('suite'\)/)
const suiteInPage = makeReader(/usePageSuiteFilter\(/)

/** The option set a page snaps the stored window to: `snapToAllowed(stored, NAME)` → `const NAME = [...]`. */
function pageWindowOptions(file: string): number[] | 'default' | null {
  const src = FILES.get(file) ?? ''
  const call = src.match(/snapToAllowed\(\s*\w+,\s*(\w+)\s*\)/)
  if (!call) return null
  if (call[1] === 'DEFAULT_WINDOW_OPTIONS') return 'default'
  const literal = src.match(new RegExp(`const ${call[1]}\\b[^=]*=\\s*\\[([^\\]]*)\\]`))
  return literal ? literal[1].split(',').map((n) => Number(n.trim())) : null
}

const show = (chain: string[] | null) => (chain ? chain.join(' > ') : 'no read')

describe('route dimensions — held to the code', () => {
  const routes = appRoutes()
  const pages = routes.filter((r) => !isRedirect(r))

  it('parses the route table and the page modules it names', () => {
    // If App.tsx changes shape, every check below would iterate nothing and
    // pass. These are the assertions that notice.
    expect(routes.length).toBeGreaterThan(70)
    expect(pages.every((r) => r.file !== null && FILES.has(r.file)), 'a routed page has no source').toBe(true)
    expect(routes.find((r) => r.route === '/releases')?.file).toBe('pages/ReleasesPage.tsx')
    expect(routes.find((r) => r.route === '/coverage/suite')?.component).toBe('SuiteByNameRedirect')
    expect(routes.filter(isRedirect).map((r) => r.route).sort()).toEqual([
      '/agents/run/:runId',
      '/coverage/suite',
      '/deep-investigate/:runId',
      '/flaky-coach',
      '/intelligence',
      '/quarantine',
      '/reviews',
      '/runs/:runId/intelligence',
    ])
  })

  it('has a row for every routed page, and no row for a route that is gone', () => {
    const declared = new Set(declaredRoutes())
    const missing = pages.filter((r) => !declared.has(r.route)).map((r) => `${r.route}  (${r.file})`)
    expect(
      missing,
      'these routes have no row in ROUTE_DIMENSIONS (config/routeScope.ts), so the scope strip cannot say what ' +
        `their numbers cover. Read the page, then add the row:\n${missing.join('\n')}`,
    ).toEqual([])
    const routed = new Set(pages.map((r) => r.route))
    const stale = [...declared].filter((route) => !routed.has(route))
    expect(stale, `rows for routes App.tsx no longer registers as a page:\n${stale.join('\n')}`).toEqual([])
  })

  it('finds each row again from a real address', () => {
    expect(routeDimensions('/runs/7f3c/tests/9a1b')).toEqual(routeDimensions('/runs/:runId/tests/:testId'))
    expect(routeDimensions('/runs/compare')?.suite).toBe('address')
    // Static over dynamic, as React Router ranks them.
    expect(routeDimensions('/releases/attribution-rules')?.project).toBe('single')
    expect(routeDimensions('/releases/3d2e')?.project).toBe('any')
    expect(routeDimensions('/overview/?release=x#top')?.release).toBe('applied')
    expect(routeDimensions('/no-such-page')).toBeNull()
    expect(routeDimensions('/flaky-coach')).toBeNull()
  })

  it('keeps the single-project list equal to the rows marked single', () => {
    const single = declaredRoutes().filter((route) => routeDimensions(route)?.project === 'single')
    expect(single).toEqual(singleProjectRoutes())
  })

  it('says "applied" or "part" exactly where the page reads the release', () => {
    const wrong: string[] = []
    for (const route of pages) {
      const chain = releaseChain(route)
      const declared = routeDimensions(route.route)?.release ?? 'none'
      if (chain && declared === 'none') {
        wrong.push(`${route.route}: declared not applied, but the page reads the release: ${show(chain)}`)
      }
      if (!chain && declared !== 'none') {
        wrong.push(`${route.route}: declared ${declared}, but nothing the page calls reads the release`)
      }
    }
    expect(
      wrong,
      'the release column of ROUTE_DIMENSIONS disagrees with the pages. The scope strip would tell the reader the ' +
        `wrong thing about every number on these pages:\n${wrong.join('\n')}`,
    ).toEqual([])
  })

  it('keeps every incidental-read exception true and needed', () => {
    for (const [path, exception] of Object.entries(RELEASE_READ_IS_INCIDENTAL)) {
      const route = routes.find((r) => r.route === path)
      expect(route?.file, `${path} is not a routed page`).toBeTruthy()
      if (!route?.file) continue
      const unexcepted = makeReader(RELEASE_SEED, { stop: RELEASE_NOT_A_DATA_READ, optOut: RELEASE_OPT_OUTS })
      expect(
        unexcepted(route.file, 'default'),
        `${path} no longer reads the release at all: drop its exception (${exception.because})`,
      ).not.toBeNull()
    }
    // The compare page's exception names its ONE read; a second would be content.
    const compare = FILES.get('pages/RunComparePage.tsx') ?? ''
    expect(compare.match(/useRuns\(/g)?.length).toBe(1)
    expect(compare).toContain('collectSuiteOptions(runs)')
    // The releases page's read opts out by naming its own project.
    expect(FILES.get('pages/ReleasesPage.tsx')).toContain('useRuns(undefined, { projectId })')
  })

  it('says "shared" exactly where the page reads the shared window', () => {
    const wrong: string[] = []
    for (const route of pages) {
      if (!route.file) continue
      const chain = windowReads(route.file, 'default')
      const dims = routeDimensions(route.route)
      const declared = dims?.window ?? 'none'
      // `own` may still read the store (Explore seeds its chart's days from it).
      if (chain && declared === 'none') wrong.push(`${route.route}: declared no window, but reads the store: ${show(chain)}`)
      if (!chain && declared === 'shared') wrong.push(`${route.route}: declared shared, but never reads the store`)
      if (declared !== 'shared') continue
      const options = pageWindowOptions(route.file)
      const expected = options === 'default' ? [1, 7, 14, 30, 90] : options
      if (expected && String(expected) !== String(dims?.windowOptions)) {
        wrong.push(`${route.route}: the page offers [${expected}], the row says [${dims?.windowOptions}]`)
      }
    }
    expect(wrong, `the window column of ROUTE_DIMENSIONS disagrees with the pages:\n${wrong.join('\n')}`).toEqual([])
  })

  it('says where each page keeps its suite filter', () => {
    const wrong: string[] = []
    const ownSuite: string[] = []
    for (const route of pages) {
      if (!route.file) continue
      const found = suiteInAddress(route.file, 'default') ? 'address' : suiteInPage(route.file, 'default') ? 'local' : 'none'
      const declared = routeDimensions(route.route)?.suite ?? 'none'
      // `page` (the page is one suite's, named by the path) has no filter to find.
      if (declared === 'page') ownSuite.push(route.route)
      if (found !== (declared === 'page' ? 'none' : declared)) wrong.push(`${route.route}: declared ${declared}, the page keeps it: ${found}`)
    }
    expect(wrong, `the suite column of ROUTE_DIMENSIONS disagrees with the pages:\n${wrong.join('\n')}`).toEqual([])
    // A literal list: marking a page as "one suite's" is a decision, not a way past the check above.
    expect(ownSuite).toEqual(['/suites/:suiteId'])
  })

  it('resolves the pages this was written against', () => {
    const at = (path: string) => routes.find((r) => r.route === path) as AppRoute
    // Direct, through a data hook, through a lazy section, and not at all.
    expect(releaseChain(at('/runs'))).toEqual(['pages/RunsPage.tsx#RunsPage'])
    expect(show(releaseChain(at('/coverage')))).toContain('hooks/useMetrics.ts#useCoverage')
    expect(releaseChain(at('/live'))).toBeNull()
    expect(releaseChain(at('/suites'))).toBeNull()
    // One file, two answers: `useRun` (one run by id) is not `useRuns`.
    expect(makeReader(RELEASE_SEED)('hooks/useRuns.ts', 'useRuns')).not.toBeNull()
    expect(makeReader(RELEASE_SEED)('hooks/useRuns.ts', 'useRun')).toBeNull()
    // A run's page lists earlier runs to compare against, with `ignoreGlobalRelease`; the releases page's only
    // runs read names its own project. Neither is a read.
    expect(releaseChain(at('/runs/:runId'))).toBeNull()
    expect(makeReader(RELEASE_SEED, { stop: RELEASE_NOT_A_DATA_READ })(at('/runs/:runId').file as string, 'default')).toContain(
      'components/ai/PreviousRunAICard.tsx#BaselinePicker',
    )
    expect(releaseChain(at('/releases'))).toBeNull()
    expect(makeReader(RELEASE_SEED, { stop: RELEASE_NOT_A_DATA_READ })(at('/releases').file as string, 'default')).not.toBeNull()
  })

  it('detects a page that starts reading the release, and one that stops', () => {
    // Positive controls on planted sources: a reader broken by a formatting
    // change would otherwise report every page clean for ever.
    const planted = (page: string) =>
      new Map([
        ['pages/PlantedPage.tsx', page],
        [
          'hooks/usePlanted.ts',
          [
            "import { useReleaseScope } from './useReleaseScope'",
            'export function usePlantedRuns() {',
            '  const release = useReleaseScope()',
            '  return release',
            '}',
            'export function usePlantedRun(id: string) {',
            '  return id',
            '}',
          ].join('\n'),
        ],
        ['components/Panel.tsx', ["import { usePlantedRuns } from '@/hooks/usePlanted'", 'export default function Panel() {', '  usePlantedRuns()', '  return null', '}'].join('\n')],
      ])
    const page = (body: string, imports: string) => [imports, 'export default function PlantedPage() {', body, '}'].join('\n')

    const viaHook = planted(page('  usePlantedRuns()\n  return null', "import { usePlantedRuns } from '@/hooks/usePlanted'"))
    expect(makeReader(RELEASE_SEED, { files: viaHook })('pages/PlantedPage.tsx', 'default')).toEqual([
      'pages/PlantedPage.tsx#PlantedPage',
      'hooks/usePlanted.ts#usePlantedRuns',
    ])
    const viaLazyPanel = planted(page('  return <Panel />', "const Panel = lazy(() => import('@/components/Panel'))"))
    expect(makeReader(RELEASE_SEED, { files: viaLazyPanel })('pages/PlantedPage.tsx', 'default')).toEqual([
      'pages/PlantedPage.tsx#PlantedPage',
      'components/Panel.tsx#Panel',
      'hooks/usePlanted.ts#usePlantedRuns',
    ])
    // The sibling hook in the same file is not a read.
    const unscoped = planted(page("  usePlantedRun('1')\n  return null", "import { usePlantedRun } from '@/hooks/usePlanted'"))
    expect(makeReader(RELEASE_SEED, { files: unscoped })('pages/PlantedPage.tsx', 'default')).toBeNull()
    // A stop is honoured, and an opt-out only when the one call carries it.
    expect(makeReader(RELEASE_SEED, { files: viaHook, stop: ['hooks/usePlanted.ts#usePlantedRuns'] })('pages/PlantedPage.tsx', 'default')).toBeNull()
    const [, onlyCallOptsOut] = optsOut('useRuns', /ignoreGlobalRelease:\s*true/)
    expect(onlyCallOptsOut.test('const a = useRuns(q, { ignoreGlobalRelease: true })')).toBe(true)
    expect(onlyCallOptsOut.test('const a = useRuns(q)')).toBe(false)
    expect(onlyCallOptsOut.test('const a = useRuns(q)\nconst b = useRuns(p, { ignoreGlobalRelease: true })')).toBe(false)
  })
})
