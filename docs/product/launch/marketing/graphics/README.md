# Launch graphics

[Marketing material](../README.md)

The product overview graphic and the social cards for the launch. The overview, `product-overview.webp`, is made with Gemini like the [launch diagrams](../../diagrams/README.md), and its prompt is recorded [with theirs](../../diagrams/prompts.md). Each card `.svg` is written by a script of the same name in `src/`. Each `.png` is a 1200 × 630 picture of its card, for sites that do not accept SVG.

| File | Size | Use it for |
|---|---|---|
| `product-overview.webp` | 1920 × 1080, 96 KB | The announcement, the README and one-pagers: what goes in, the five things TestLookup does, what comes out. Light background |
| `social-card-launch.svg`, `.png` | 1200 × 630, 12 KB and 123 KB | The launch post and the default link preview |
| `social-card-failures.svg`, `.png` | 1200 × 630, 11 KB and 125 KB | Posts about failure analysis and the six failure categories |
| `social-card-flaky.svg`, `.png` | 1200 × 630, 12 KB and 127 KB | Posts about the flakiness score and quarantine |
| `social-card-release.svg`, `.png` | 1200 × 630, 11 KB and 111 KB | Posts about the release gate and Go or No-Go |
| `social-card-ai.svg`, `.png` | 1200 × 630, 11 KB and 117 KB | Posts about AI setup, local models and offline mode |

Post the PNG on social sites. Use the SVG of a card on pages you control.

## Build

The SVG scripts have no dependencies. Run from the repository root:

```bash
for f in social-card-launch social-card-failures social-card-flaky social-card-release social-card-ai; do
  node "docs/product/launch/marketing/graphics/src/$f.mjs"
done
```

A script reports an error, names the text and exits with code 1 when a headline, a supporting line or a measured label does not fit in the widest font of the stack, or when a headline is over nine words. It still writes the file, so do not commit after an error. Chips and short fixed labels are not measured: look at them.

Then export the PNG of each card. This step needs Playwright with its Chromium, and the Inter and JetBrains Mono fonts installed. The frontend already depends on Playwright, so after `npm ci` and `npx playwright install chromium` in `frontend/`:

```bash
NODE_PATH=frontend/node_modules node docs/product/launch/marketing/graphics/src/export-png.mjs
```

It writes each `social-card-*.png` at 1200 × 630 and device scale 1, prints the size, and exits with code 1 if Playwright or Chromium is missing or a PNG is over 300 KB.

## Rules

- **Rebuild, do not hand-edit.** For a card, change the script in `src/`, run it, and export the PNG again. An `.svg` or `.png` edited by hand is overwritten by the next build.
- **Every word must be true.** Each label and number names something in the product at the commit the launch content describes: a category, a signal weight, a verdict, an exit code, a default. Check a change against the [inventory](../../inventory/README.md), its claims checklist and the reviewed guides. No sample figures presented as results: the cards use shapes, and the only numbers are fixed values from the code.
- **Wordmark.** The mark is the outlined `[testlookup]` from the [brand files](../../../brand/README.md): `wordmark-dark.svg` on the cards. The overview names the product in its title and has no mark. The scripts embed its paths. Do not retype it as text, stretch it or crowd it.
- **Colours.** The cards use the app's default dark theme (`signal` in `frontend/src/index.css`): background `#101318`, card `#181d25`, border `#262d38`, accent blue `#3b82f6`. The wordmark keeps its own blue, `#4493f8`. Green, red and purple appear only for passed or Go, failed or No-Go, and flaky or quarantined; gold marks skipped. Flaky is a marker in the product, not a result status, so it never appears in a bar of results. The overview uses the light palette and the colour meanings of the [launch diagrams](../../diagrams/README.md).
- **Type.** Inter, with Segoe UI, the system font and DejaVu Sans as fallbacks; JetBrains Mono for commands and figures. A card has three sizes: 60 px headline, 24 px supporting line, 20 px labels and footer. A headline has at most nine words.
- **Look at it.** After a change, render the image in the default font and in DejaVu Sans, and look at both, and at a card scaled to 600 px wide, the size of a link preview. The build measures some text, not how the layout reads.
