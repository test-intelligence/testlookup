/**
 * Regression: Mermaid is installed without elkjs, and the guide's diagrams do
 * not need it.
 *
 * Context (2026-12-11): Dependabot's Mermaid 11 → 12 (PR 627) could not land as
 * it was. Mermaid 12 makes elkjs a hard dependency and `elk` its DEFAULT
 * layout, and elkjs is licensed EPL-2.0 OR GPL-3.0-or-later, which
 * scripts/license-allowlist.json refuses. So:
 *
 *   - package.json points every `elkjs` at `stubs/elkjs`, a stand-in whose
 *     `layout()` rejects: the real package is never installed or shipped;
 *   - `mermaidConfig` names `layout: 'dagre'`, the engine Mermaid 11 drew the
 *     guide's diagrams with. Without it every flowchart asks for ELK, fails,
 *     and `MermaidDiagram` shows its source instead of a drawing (10 of the
 *     guide's 13 diagrams, when this was written).
 *
 * Mermaid 13 (2026-12-23, PR 821) no longer depends on elkjs: ELK moved to a
 * layout plugin of its own, which is not installed. The stand-in stays wired so
 * that no dependency can bring the real package in.
 *
 * This guards against two well-meaning changes: dropping the odd `file:`
 * dependency, which puts the real elkjs back in the lockfile and in every
 * image, and dropping the `layout` line as a default, which un-draws the
 * guide's flowcharts. `tests/docs-diagrams.spec.ts` draws them in a browser.
 *
 * Strategy: source-text invariants over package.json and package-lock.json via
 * Vite's `?raw` import (as `eslintTen.upgrade.test.ts`: no Node built-ins),
 * plus the stand-in itself, imported by the path Mermaid 12 imported.
 */
import ELK from 'elkjs/lib/elk.bundled.js'
import { describe, expect, it } from 'vitest'

import packageLockSource from '../../../package-lock.json?raw'
import packageJsonSource from '../../../package.json?raw'
import { mermaidConfig } from './mermaidConfig'

describe('Mermaid 13 without elkjs (regression)', () => {
  const pkg = JSON.parse(packageJsonSource) as {
    dependencies: Record<string, string>
    overrides: Record<string, unknown>
  }
  const lock = JSON.parse(packageLockSource) as {
    packages: Record<string, { resolved?: string; link?: boolean; version?: string; dependencies?: Record<string, string> }>
  }

  it('is on Mermaid 13, which does not depend on elkjs', () => {
    expect(pkg.dependencies.mermaid).toMatch(/^\^?13\./)
    expect(lock.packages['node_modules/mermaid'].version).toMatch(/^13\./)
    const dependants = Object.entries(lock.packages).filter(([key, meta]) => key !== '' && meta.dependencies?.elkjs)
    expect(dependants.map(([key]) => key)).toEqual([])
  })

  it('points the project and every dependency at the stand-in', () => {
    expect(pkg.dependencies.elkjs).toBe('file:./stubs/elkjs')
    // `$elkjs` is npm's reference to the project's own `elkjs` dependency.
    expect(pkg.overrides.elkjs).toBe('$elkjs')
  })

  it('has no elkjs from the registry in the lockfile', () => {
    const installed = Object.entries(lock.packages).filter(([key]) => key.endsWith('node_modules/elkjs'))
    expect(installed.map(([key]) => key)).toEqual(['node_modules/elkjs'])
    expect(installed[0][1]).toEqual({ resolved: 'stubs/elkjs', link: true })
    const fromRegistry = Object.entries(lock.packages).filter(([, meta]) => /\/elkjs\/-\/elkjs-/.test(meta.resolved ?? ''))
    expect(fromRegistry.map(([key]) => key)).toEqual([])
  })

  it('an import of elkjs gets the stand-in: a layout is refused, by name', async () => {
    await expect(new ELK().layout()).rejects.toThrow('The ELK layout is not available in TestLookup')
  })

  it("draws the guide's diagrams with dagre, not elk", () => {
    const palette = { text: '#000', muted: '#000', accent: '#000', surface: '#fff', border: '#000', font: 'sans-serif' }
    expect(mermaidConfig(palette).layout).toBe('dagre')
  })
})
