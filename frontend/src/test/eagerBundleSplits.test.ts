/**
 * Three things are kept out of the bundle every route downloads first (`scripts/check-bundle-budget.mjs`,
 * 180,000 bytes gzip) by loading them when they are needed. The budget check runs on a build; this test says
 * which import broke it, without a build:
 *
 *  - the sentences a failed request is shown as (`services/apiErrors.ts`, issue 983): the shared interceptor
 *    fetches them when a request fails, and `main.tsx` just after the first render;
 *  - the Help menu's items (`HelpMenuItems.tsx`): fetched when the menu is first opened;
 *  - the banner for a service that is down (`DegradedBanner.tsx`): fetched when a service is down, and by
 *    `main.tsx` just after the first render, so it does not depend on a download at that moment.
 *
 * A static import of one of them from the app shell puts all of it back in the first bundle.
 */
import { describe, expect, it } from 'vitest'

const SHELL = import.meta.glob(
  [
    '/src/main.tsx',
    '/src/App.tsx',
    '/src/services/api.ts',
    '/src/services/apiErrorsCore.ts',
    '/src/store/authStore.ts',
    '/src/components/ErrorBoundary.tsx',
    '/src/components/layout/AppLayout.tsx',
    '/src/components/layout/TopBar.tsx',
    '/src/components/layout/Sidebar.tsx',
    '/src/components/layout/HelpMenu.tsx',
    '/src/components/layout/ReleasePicker.tsx',
  ],
  { query: '?raw', import: 'default', eager: true },
) as Record<string, string>

/** The module names a source imports statically (`import … from '…'`, `export … from '…'`), not through `import()`. */
export function staticImports(source: string): string[] {
  return [...source.matchAll(/^\s*(?:import|export)\s[^'"]*?from\s+['"]([^'"]+)['"]/gm)]
    .concat([...source.matchAll(/^\s*import\s+['"]([^'"]+)['"]/gm)])
    .map((match) => match[1])
}

const DEFERRED = [/(^|\/)apiErrors$/, /(^|\/)HelpMenuItems$/, /(^|\/)DegradedBanner$/, /(^|\/)ScopeStrip$/]

describe('what the app shell loads later stays out of the first bundle', () => {
  it('reads every shell file', () => {
    expect(Object.keys(SHELL)).toHaveLength(11)
  })

  it.each(Object.keys(SHELL))('%s imports none of the deferred modules statically', (path) => {
    const found = staticImports(SHELL[path]).filter((name) => DEFERRED.some((pattern) => pattern.test(name)))
    expect(found).toEqual([])
  })

  it('each deferred module is still fetched by the file that needs it', () => {
    expect(SHELL['/src/services/api.ts']).toContain("import('./apiErrors')")
    expect(SHELL['/src/main.tsx']).toContain("import('./services/apiErrors')")
    expect(SHELL['/src/main.tsx']).toContain("import('./components/layout/DegradedBanner')")
    expect(SHELL['/src/components/layout/AppLayout.tsx']).toContain("lazy(() => import('./DegradedBanner'))")
    expect(SHELL['/src/components/layout/HelpMenu.tsx']).toContain("lazy(() => import('./HelpMenuItems'))")
  })

  it('control: a static import of a deferred module is seen, and a dynamic one is not', () => {
    expect(staticImports("import { failureMessage } from './apiErrors'\n")).toEqual(['./apiErrors'])
    expect(staticImports("import {\n  a,\n  b,\n} from '@/services/apiErrors'\n")).toEqual(['@/services/apiErrors'])
    expect(staticImports("export { a } from './apiErrors'\n")).toEqual(['./apiErrors'])
    expect(staticImports("const later = () => import('./apiErrors')\n")).toEqual([])
    expect(staticImports("import { shouldToastError } from './apiErrorsCore'\n").some((n) => DEFERRED.some((p) => p.test(n)))).toBe(false)
  })
})
