/**
 * TestLookup's stand-in for `elkjs/lib/elk.bundled.js`.
 *
 * Mermaid 12 depends on elkjs for its `elk` layout and imports this one
 * module, from a chunk it loads only when a diagram is laid out by ELK. elkjs
 * is licensed EPL-2.0 OR GPL-3.0-or-later, which
 * scripts/license-allowlist.json does not accept. So package.json points every
 * `elkjs` at this folder (`dependencies` + `overrides`): the real package is
 * never installed, never in the lockfile and never in an image.
 *
 * `elk` is Mermaid 12's default layout, so the guide names another:
 * `layout: 'dagre'` in src/components/guide/mermaidConfig.ts. A diagram that
 * is laid out by ELK all the same fails with the message below, and
 * `MermaidDiagram` then shows the diagram's source in place, as it does for
 * any diagram that cannot be drawn.
 *
 * Only this path is exported (package.json `exports`), so a Mermaid release
 * that imports elkjs any other way fails the build instead of shipping without
 * the layout engine it expects.
 */
export default class ELK {
  layout() {
    return Promise.reject(new Error('The ELK layout is not available in TestLookup: elkjs is not shipped.'))
  }
}
