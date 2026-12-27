# Diagrams

[Launch content](../README.md)

The diagrams used by the launch content. Each `.webp` here was made with Google Gemini from the prompt recorded in [prompts.md](prompts.md). The diagrams on the architecture and pipeline pages are made the same way and live in [docs/architecture/diagrams](../../../architecture/diagrams/README.md).

## Change a diagram

1. Change its prompt in [prompts.md](prompts.md) first. The prompt holds every word that the picture shows.
2. Attach the current picture to a Gemini chat, so that the style stays the same, and send the prompt. Ask for small corrections as edits to the result.
3. Read every word, arrow and number in the result at full size and compare it with the code. An image model can misspell a label, move an arrow or add a box that does not exist.
4. Save it as a 1920 × 1080 WebP at quality 88, which is about 70 to 110 KB. Keep the file name, so that the pages that use it do not change.
5. Update the alt text on each page that shows it. The alt text says what the picture says, for people who cannot see it.

## Conventions

- Landscape 16:9, one reading direction, a title and one grey line under it.
- Each diagram has its own white background, so it reads the same on light and dark pages.
- Colour carries meaning: blue for input and user actions, purple for analysis and AI, green for pass and Go, red for fail and No-Go, amber for review and caution, grey for storage and everything else.
- Every label names something that exists in the product: a page, a command, an endpoint, a service, a stage. Check it against the [inventory](../inventory/README.md) before changing it.
- No logos of other products, and no product screenshots made by a model. Screenshots come from a running instance.
- Keep rules, limits and exceptions in the text of the page. A picture shows the main path.
