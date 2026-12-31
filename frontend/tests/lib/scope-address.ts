/**
 * The address without the shared scope (issue 993).
 *
 * The pinned project and a time window other than 30 days are part of every
 * app page's address now (`?project=<id>`, `?window=<days>`), written beside
 * the page's own parameters in whichever order the writes landed. A spec that
 * pins what a PAGE puts in its address compares against this: the same address
 * with those two taken out, every other parameter in its place and untouched.
 *
 *   await expect(page).toHaveURL((url) => /\/flaky\?tab=proposed$/.test(withoutScope(url)))
 *
 * A spec about the scope itself asserts on `project` and `window` directly.
 */
export function withoutScope(url: URL | string): string {
  const parsed = new URL(url)
  const kept = parsed.search
    .slice(1)
    .split('&')
    .filter((pair) => pair !== '' && !/^(project|window)=/.test(pair))
  return parsed.origin + parsed.pathname + (kept.length ? `?${kept.join('&')}` : '') + parsed.hash
}
