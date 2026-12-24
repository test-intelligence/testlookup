/**
 * Does every diagram label fit inside the box Mermaid drew for it?
 *
 * A diagram can render perfectly and still be unreadable. Mermaid sizes each
 * node box by MEASURING its label, and if the font it measures in differs from
 * the font the SVG finally renders in, every box comes out too narrow and the
 * labels are cut off — "Backend AP", "MCP serve", "CI syst".
 *
 * No text assertion can see that. `textContent` still holds the whole label
 * when it is visually clipped, so the entire probe suite passed on a diagram
 * nobody could read. This compares the painted geometry instead.
 *
 * One copy, used by two callers: the CI check that renders the guide's diagrams
 * in a harness, and the live probe that reads them off the deployment. They ran
 * as two copies for about an hour and that was already one copy too many.
 *
 * This function is serialised into the browser by `page.evaluate`, so it must
 * not reference anything outside its own body.
 */
export interface DiagramGeometry {
  /** How many node boxes had a label AND a shape to compare. Zero means the check looked at nothing. */
  nodes: number
  /** One entry per label wider than the box it was given. */
  clipped: string[]
}

export function measureDiagramLabels(rootSelector: string): DiagramGeometry {
  const clipped: string[] = []
  let measured = 0

  for (const node of Array.from(document.querySelectorAll(`${rootSelector} g.node`))) {
    // Mermaid 13 draws each label as SVG <text> next to the shape it sits in
    // (up to 12 it was HTML in a <foreignObject>), and sizes the shape from its
    // own estimate of the text's width. Compare the width the browser really
    // gave the text with the shape's. Both boxes are in the node's coordinates,
    // so the scale the page draws the diagram at does not matter.
    const text = node.querySelector<SVGGraphicsElement>('text')
    const shape = node.querySelector<SVGGraphicsElement>('rect, polygon, path, circle, ellipse')
    if (!text || !shape) continue
    measured += 1

    const label = text.getBBox()
    const box = shape.getBBox()
    // 1px of tolerance for sub-pixel rounding.
    if (label.x < box.x - 1 || label.x + label.width > box.x + box.width + 1) {
      const name = text.textContent?.trim() || '(unnamed)'
      clipped.push(`${name} (needs ${Math.round(label.width)}px, got ${Math.round(box.width)}px)`)
    }
  }

  // Only what was measured: counting every g.node let this report 97 boxes and
  // no clipping when Mermaid 13 had left it no label it could read.
  return { nodes: measured, clipped }
}
