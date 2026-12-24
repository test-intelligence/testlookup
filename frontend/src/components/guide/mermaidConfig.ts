/**
 * The Mermaid configuration the documentation renders with.
 *
 * This is a separate module so that exactly one configuration exists. The CI
 * check that measures whether diagram labels fit inside their boxes renders
 * the guide's diagrams in a harness rather than in the app, and a harness that
 * configured Mermaid its own way would be testing something the reader never
 * sees. Both import from here.
 *
 * Split into "read the palette" and "build the config" because only the first
 * half needs a live document: the CI spec builds the config in Node and hands
 * the plain object to the browser.
 */
import type { MermaidConfig } from 'mermaid'

export interface DiagramPalette {
  text: string
  muted: string
  accent: string
  surface: string
  border: string
  font: string
}

/** Reads a CSS custom property, falling back when there is no document. */
export function cssVar(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value || fallback
}

/**
 * The active theme's colours. The app ships six themes and the CSS custom
 * properties are the single source for them, so the diagram reads the same
 * variables every other component does rather than carrying a second palette
 * that would drift.
 */
export function readDiagramPalette(): DiagramPalette {
  return {
    text: cssVar('--color-text', '#e6e6e6'),
    muted: cssVar('--color-text-muted', '#9aa0a6'),
    accent: cssVar('--color-accent', '#3b82f6'),
    surface: cssVar('--color-bg-secondary', '#181d25'),
    border: cssVar('--color-border', '#2a2f38'),
    font: cssVar('--font-sans', 'system-ui, sans-serif'),
  }
}

export function mermaidConfig(palette: DiagramPalette): MermaidConfig {
  const { text, muted, accent, surface, border, font } = palette
  return {
    startOnLoad: false,
    securityLevel: 'strict',
    // Mermaid must not put anything on the page by itself.
    //
    // On a render failure its default is to draw an error graphic — "Syntax
    // error in text / mermaid version 11.17.2" — into the temporary element it
    // created under <body>, and NOT to remove it (see `errorRenderer.draw`
    // followed by a bare `throw` in mermaid's render()). In a single-page app
    // that element then sits at the bottom of EVERY page for the rest of the
    // session, including pages with no diagrams at all, and a second attempt
    // adds a second copy. Reported from /docs/troubleshooting, which has no
    // diagrams of its own.
    //
    // With this set, mermaid calls removeTempElements() and rethrows, which is
    // what this component already handles: it shows the diagram source in
    // place, where the reader can see which diagram is broken.
    suppressErrorRendering: true,
    // The layout engine, named. Mermaid 12's default was `elk`, and its engine
    // (elkjs, EPL-2.0 OR GPL-3.0-or-later) is not shipped, because
    // scripts/license-allowlist.json does not accept that license
    // (stubs/elkjs/lib/elk.bundled.js). Without this line every flowchart asked
    // Mermaid 12 for ELK, failed, and showed its source. `dagre` is the engine Mermaid 11
    // drew these diagrams with, so they keep the layout they had.
    layout: 'dagre',
    // 'base' is the only theme that honours themeVariables fully.
    theme: 'base',
    // A CONCRETE stack, never 'inherit'. Mermaid sizes every node box by
    // measuring its label in a detached element; under 'inherit' that element
    // resolves the font differently from the finished SVG, so the boxes come
    // out narrower than the text and every label is clipped ("Backend AP",
    // "MCP serve"). The app uses one sans stack across all six themes, so
    // naming it here costs nothing and keeps measurement and rendering in the
    // same font.
    fontFamily: font,
    themeVariables: {
      background: 'transparent',
      fontFamily: font,
      primaryColor: surface,
      primaryTextColor: text,
      primaryBorderColor: accent,
      secondaryColor: surface,
      tertiaryColor: surface,
      lineColor: muted,
      textColor: text,
      mainBkg: surface,
      nodeBorder: accent,
      clusterBkg: 'transparent',
      clusterBorder: border,
      edgeLabelBackground: surface,
    },
  }
}
