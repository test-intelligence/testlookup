import { FlaskConical } from 'lucide-react'

/**
 * Small "Experimental" badge rendered next to a page header when the
 * feature is flagged as experimental in the OSS stability labels.
 *
 * Usage:
 *   <PageHeader title="Quarantine" actions={<ExperimentalBadge />} />
 *
 * Or inline:
 *   <div className="flex items-center gap-2">
 *     <h2>LLM Cost Budget</h2>
 *     <ExperimentalBadge />
 *   </div>
 */
export default function ExperimentalBadge() {
  return (
    <span
      className="inline-flex items-center gap-1 text-2xs px-2 py-0.5 rounded-full border border-[var(--status-broken-bd)]/40 text-[var(--status-broken-ink)] bg-[var(--status-broken-bg)]/10"
      title="This feature is experimental and may change or be removed. It is off by default and must be enabled via Admin → System → Feature flags."
    >
      <FlaskConical className="h-3 w-3" />
      Experimental
    </span>
  )
}
