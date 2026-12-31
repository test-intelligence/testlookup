import { useState } from 'react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import { Copy, Check, User, Code, Server, Shield } from 'lucide-react'
import { copyTextToClipboard } from '@/utils/clipboard'

const ROLE_CONFIG: Record<string, { label: string; icon: React.ElementType; colour: string }> = {
  qa:              { label: 'QA',              icon: User,   colour: 'text-[var(--color-text)]' },
  developer:       { label: 'Developer',       icon: Code,   colour: 'text-[var(--status-flaky-ink)]' },
  sre:             { label: 'SRE',             icon: Server, colour: 'text-[var(--status-broken-ink)]' },
  release_manager: { label: 'Release Manager', icon: Shield, colour: 'text-[var(--status-passed-ink)]' },
}

interface RoleActionCardProps {
  roleActions: Record<string, string>
  filterRoles?: string[] | null   // if set, only show these roles
  compact?: boolean               // condensed single-column layout
}

export default function RoleActionCard({ roleActions, filterRoles, compact }: RoleActionCardProps) {
  const [copiedRole, setCopiedRole] = useState<string | null>(null)
  const [hidden, setHidden] = useState<string[]>([])

  const given = Object.entries(ROLE_CONFIG).filter(([key]) => roleActions[key] && (!filterRoles || filterRoles.includes(key)))
  const chosen = given.filter(([key]) => !hidden.includes(key))
  // Never none: without the card there is no chip to bring a role back.
  const roles = chosen.length ? chosen : given

  if (roles.length === 0) return null

  const shown = roles.map(([key]) => key)
  const toggle = (role: string) => {
    const next = shown.includes(role) ? shown.filter((key) => key !== role) : [...shown, role]
    if (next.length) setHidden(given.map(([key]) => key).filter((key) => !next.includes(key)))
  }

  const handleCopy = async (role: string, text: string) => {
    if (!(await copyTextToClipboard(text))) {
      toast.error('Clipboard access denied — copy manually')
      return
    }
    setCopiedRole(role)
    setTimeout(() => setCopiedRole(null), 1500)
  }

  const showFilterChips = !filterRoles  // only show filter chips if no preset filter

  return (
    <div className="space-y-2">
      {/* Filter chips */}
      {showFilterChips && Object.keys(roleActions).length > 1 && (
        <div className="flex flex-wrap gap-1.5">
          {given.map(([key, cfg]) => (
            <button
              key={key}
              onClick={() => toggle(key)}
              className={clsx(
                'px-2 py-0.5 rounded text-2xs font-medium transition-colors border',
                shown.includes(key)
                  ? `${cfg.colour} border-current bg-[var(--color-bg-secondary)]`
                  : 'text-[var(--color-text-faint)] border-[var(--color-border)] bg-transparent hover:text-[var(--color-text-muted)]',
              )}
            >
              {cfg.label}
            </button>
          ))}
        </div>
      )}

      {/* Action cards */}
      <div className={clsx(compact ? 'space-y-1.5' : 'grid grid-cols-1 md:grid-cols-2 gap-2')}>
        {roles.map(([key, cfg]) => {
          const Icon = cfg.icon
          return (
            <div
              key={key}
              className="bg-[var(--color-bg-secondary)]/60 rounded-lg px-3 py-2 flex items-start gap-2"
            >
              <Icon className={clsx('h-4 w-4 mt-0.5 shrink-0', cfg.colour)} />
              <div className="flex-1 min-w-0">
                {/* leading-tight (W29d fit remedy 4): the eyebrow's 16 px line pushed the test-case page past its fold budget on CI's DejaVu. */}
                <p className="eyebrow leading-tight text-[var(--color-text-muted)] uppercase">{cfg.label}</p>
                <p className="text-sm text-[var(--color-text-secondary)] leading-relaxed">{roleActions[key]}</p>
              </div>
              {/* Issue 1000: always shown (it was drawn only while the pointer was over the card). */}
              <button
                type="button"
                onClick={() => void handleCopy(key, roleActions[key])}
                className="shrink-0 rounded p-0.5 text-[var(--color-text-muted)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] transition-colors"
                title="Copy to clipboard"
                aria-label={`Copy the ${cfg.label} action`}
              >
                {copiedRole === key
                  ? <Check className="h-3.5 w-3.5 text-[var(--status-passed-ink)]" />
                  : <Copy className="h-3.5 w-3.5" />}
              </button>
            </div>
          )
        })}
      </div>
    </div>
  )
}
