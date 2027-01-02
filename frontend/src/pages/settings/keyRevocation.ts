/** Both key pages revoke the entire chain. Older servers omit the count. */
export function revocationImpact(count?: number): string {
  if (count == null) return 'Keys created through it will also stop working.'
  if (count === 0) return 'No other keys will stop working.'
  return `${count} other ${count === 1 ? 'key' : 'keys'} created through it will stop working.`
}
