/**
 * Issue 1000: an action must not be drawn only while the pointer is over its row or card.
 *
 * **Edit** / **Archive** on a project card, delete on a conversation in the chat list and copy on a role's action
 * were `opacity-0 group-hover:opacity-100`: a reader who did not happen to hover never found them. They are always
 * shown now (or sit behind a visible ⋯ button, `components/ui/OverflowMenu`). This scan keeps it that way: no class
 * that reveals an element on hover, read from the sources.
 *
 * What it refuses, on one line of a production source:
 *  - a class that shows an element when its group (or a peer) is hovered: `group-hover:opacity-100`,
 *    `group-hover:visible`, `group-hover:flex` / `block` / `inline…` / `grid` (the element is hidden without it);
 *  - an element hidden by `opacity-0`, `invisible` or `hidden` that its own `hover:` (or its group's
 *    `focus-within:`) shows again.
 * A hover that only brightens something already visible (`opacity-70 hover:opacity-100`) is not refused.
 */
import { describe, expect, it } from 'vitest'

const SOURCES = import.meta.glob('/src/**/*.{ts,tsx,css}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const production = Object.entries(SOURCES).filter(([path]) => !/\.test\.tsx?$/.test(path) && !path.startsWith('/src/test/'))

const SHOWN = '(?:opacity-(?:[1-9]\\d?|100)|visible|flex|block|inline|inline-flex|inline-block|grid|table-cell)'
/** Shown when the group or a peer is hovered: the element is hidden until then. */
const GROUP_REVEAL = new RegExp(`(?<![\\w-])(?:group|peer)-hover(?:/[\\w-]+)?:${SHOWN}(?![\\w-])`)
/** Hidden … */
const HIDDEN = /(?<![\w:-])(?:opacity-0|invisible|hidden)(?![\w-])/
/** … and shown again by its own hover, or by focus inside its group. */
const SELF_REVEAL = new RegExp(`(?<![\\w-])(?:hover|group-focus-within(?:/[\\w-]+)?|focus-within):${SHOWN}(?![\\w-])`)

const hoverOnly = (line: string): boolean => GROUP_REVEAL.test(line) || (HIDDEN.test(line) && SELF_REVEAL.test(line))

/**
 * Reviewed exceptions: `path` → why. Keep it short; an entry names the issue that will remove it.
 * (Empty: the three places issue 1000 named were fixed, and no file owned by another change uses the pattern.)
 */
const ALLOWED: Record<string, string> = {}

describe('no action is shown only on hover (issue 1000)', () => {
  it('the scan reads the app (positive control)', () => {
    expect(production.length).toBeGreaterThan(400)
    expect(production.some(([path]) => path === '/src/pages/ProjectsPage.tsx')).toBe(true)
    expect(production.some(([path]) => path === '/src/pages/ChatPage.tsx')).toBe(true)
  })

  it('no source reveals an element on hover', () => {
    const found: string[] = []
    for (const [path, text] of production) {
      if (path in ALLOWED) continue
      text.split('\n').forEach((line, i) => {
        if (hoverOnly(line)) found.push(`${path}:${i + 1}`)
      })
    }
    expect(found).toEqual([])
  })

  it('every allowed file still exists and still needs its entry', () => {
    for (const path of Object.keys(ALLOWED)) {
      const text = SOURCES[path]
      expect(text, `${path} is in the allowlist but is not a source`).toBeDefined()
      expect(text.split('\n').some(hoverOnly), `${path} no longer needs its allowlist entry`).toBe(true)
    }
  })

  it('the rule matches what it forbids, and nothing else (positive control)', () => {
    // The three lines issue 1000 named, as they were.
    expect(hoverOnly('<div className="absolute top-3 right-3 flex gap-2 opacity-0 group-hover:opacity-100 transition-opacity">')).toBe(true)
    expect(hoverOnly('className="opacity-0 group-hover:opacity-100 text-[var(--color-text-muted)] transition-all"')).toBe(true)
    expect(hoverOnly('<span className="hidden group-hover:inline-flex">')).toBe(true)
    expect(hoverOnly('<span className="invisible group-hover/row:visible">')).toBe(true)
    // Split over two lines of a clsx(): the reveal alone is enough.
    expect(hoverOnly("  'group-hover:opacity-100',")).toBe(true)
    expect(hoverOnly('<button className="opacity-0 hover:opacity-100">')).toBe(true)
    expect(hoverOnly('<button className="opacity-0 group-focus-within:opacity-100">')).toBe(true)
    // Always visible: a hover that changes a colour, brightens, or scales.
    expect(hoverOnly('<button className="text-[var(--color-text-muted)] hover:text-[var(--status-failed-ink)]">')).toBe(false)
    expect(hoverOnly("selected ? 'scale-110' : 'opacity-70 hover:opacity-100'")).toBe(false)
    expect(hoverOnly('<a className="group-hover:text-[var(--color-accent)]">')).toBe(false)
    expect(hoverOnly('<div className="overflow-hidden rounded-md hover:scale-105">')).toBe(false)
    expect(hoverOnly('<input className="hidden" />')).toBe(false)
  })
})
