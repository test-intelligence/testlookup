# Diagrams

[Launch content](../README.md)

The diagrams used by the launch content. Each `.svg` here is written by a script of the same name in [src/](src/), using the small builder in [src/lib.mjs](src/lib.mjs). There are no dependencies.

```bash
node docs/product/launch/diagrams/src/choose-your-path.mjs
```

The builder estimates text widths for a wide fallback font and reports any label that does not fit its box, then exits with an error. Fix every report: a diagram is shown in places that do not have the Inter font.

## Conventions

- 1200 px wide, one reading direction, about twelve boxes at most.
- Each diagram has its own white background, so it reads the same on light and dark pages.
- Colour carries meaning: blue for input and user actions, purple for analysis and AI, green for pass and Go, red for fail and No-Go, amber for review and caution, grey for storage and everything else.
- Every label names something that exists in the product: a page, a command, an endpoint, a service, a stage. Check it against the [inventory](../inventory/README.md) before changing it.
- After changing a diagram, open the SVG in a browser and look at it. The builder checks that text fits, not that the layout reads well.
