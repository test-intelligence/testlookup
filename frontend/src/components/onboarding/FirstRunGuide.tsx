import { useState } from 'react'
import { Link } from 'react-router-dom'
import ScopedLink from '@/components/ui/ScopedLink'
import { Rocket, Copy, Check, AlertTriangle, ArrowRight, ListChecks, BookOpen, X } from 'lucide-react'
import { copyTextToClipboard } from '@/utils/clipboard'
import { backendUrl } from '@/services/api'
import { useCliWheel } from '@/hooks/useCliWheel'
import { usePermissions } from '@/hooks/usePermissions'
import { buildSteps } from './firstRunSteps'
import { CLI_UPLOAD_PANEL_ID } from './cliUploadCommands'

function CommandRow({ command }: { command: string }) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'failed'>('idle')
  const onCopy = async () => {
    const ok = await copyTextToClipboard(command)
    // On a plain-HTTP self-host both clipboard paths (the secure-context async
    // API and the legacy execCommand fallback) can be blocked; surface that
    // instead of leaving the click silently inert, and point the user at the
    // manual copy so the command is still reachable.
    setStatus(ok ? 'copied' : 'failed')
    setTimeout(() => setStatus('idle'), ok ? 1500 : 4000)
  }
  return (
    <div className="mt-2">
      <div className="flex items-center justify-between gap-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2">
        <code className="font-mono text-sm text-[var(--color-text-secondary)] truncate select-all">{command}</code>
        <button
          type="button"
          onClick={onCopy}
          aria-label={`Copy command: ${command}`}
          className="shrink-0 text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors"
        >
          {status === 'copied' && <Check className="h-3.5 w-3.5 text-[var(--status-passed-ink)]" />}
          {status === 'failed' && <AlertTriangle className="h-3.5 w-3.5 text-[var(--status-broken-ink)]" />}
          {status === 'idle' && <Copy className="h-3.5 w-3.5" />}
        </button>
      </div>
      {status === 'failed' && (
        <p role="status" className="mt-1 text-2xs text-[var(--status-broken-ink)]">
          Couldn't copy automatically — select the command above and press{' '}
          <kbd className="font-mono">Ctrl/⌘-C</kbd>.
        </p>
      )}
    </div>
  )
}

/**
 * First-run guide shown on the dashboard when a project has no runs yet —
 * turns an empty dashboard into a clear "here's how to get value" path.
 * Presentational + dismissible (the parent owns persistence via onDismiss).
 */
/**
 * D-68: where the key for the ingest curl comes from depends on the role. A
 * viewer or tester can own none (the API's floor is QA_ENGINEER), so they are
 * told who can upload.
 *
 * Issue 991: the links say the names on screen. Only an administrator can
 * generate a project key (Admin → Project → Streaming API keys); a QA lead was
 * sent there too and found no Generate button. A QA lead and a QA engineer use
 * a key of their own (My API keys): under Admin → Account for a QA lead, and
 * through My profile for a QA engineer, whose sidebar has no Admin item.
 */
function KeyHint() {
  const { canAccessManagement, hasRole, isAdmin } = usePermissions()
  if (!hasRole('QA_ENGINEER')) {
    return (
      <p className="mt-1.5 text-2xs text-[var(--color-text-faint)]">
        Your role cannot hold an API key. Ask a QA engineer or a QA lead to upload the first report.
      </p>
    )
  }
  const [to, label] = isAdmin
    ? ['/settings/api-keys', 'Admin → Project → Streaming API keys']
    : ['/settings/my-api-keys', canAccessManagement ? 'Admin → Account → My API keys' : 'My profile → My API keys']
  return (
    <p className="mt-1.5 text-2xs text-[var(--color-text-faint)]">
      {isAdmin ? 'Generate a project key under' : 'Generate a key of your own under'}{' '}
      <ScopedLink to={to} hintInTitleOnly className="text-[var(--color-accent-ink)] hover:underline">
        {label}
      </ScopedLink>{' '}
      and pass it as the <code className="font-mono">X-API-Key</code> above.
    </p>
  )
}

/**
 * D-126: the Runs page's Upload report form is the shortest way in, but step 2
 * named only the CLI and the API. Shown to the roles that can upload
 * (QA_ENGINEER and above, the ingest floor).
 */
function UploadLink() {
  const { hasRole } = usePermissions()
  if (!hasRole('QA_ENGINEER')) return null
  return (
    <p className="mt-1.5 text-sm text-[var(--color-text-muted)]" data-testid="first-run-upload">
      Have a report file?{' '}
      <ScopedLink to="/runs?upload=1" hintInTitleOnly className="text-[var(--color-accent-ink)] hover:underline">
        Upload a report
      </ScopedLink>{' '}
      on the Runs page.
    </p>
  )
}

/**
 * Issue 987: the CLI command above works once the CLI knows this server and
 * holds a key. Getting started's "Upload from the CLI" panel has that whole
 * path (install, `testlookup init`, upload) with this server's address filled in.
 */
function CliPanelLink() {
  return (
    <p className="mt-2 text-sm text-[var(--color-text-muted)]" data-testid="first-run-cli-panel">
      First time with the CLI?{' '}
      <Link to={`/getting-started#${CLI_UPLOAD_PANEL_ID}`} className="text-[var(--color-accent-ink)] hover:underline">
        Upload from the CLI
      </Link>{' '}
      has the commands for this server, from install to a first run.
    </p>
  )
}

export default function FirstRunGuide({
  projectName,
  projectId,
  onDismiss,
}: {
  projectName?: string
  projectId?: string
  onDismiss?: () => void
}) {
  // Resolve the ingest curl to the deployment's own backend origin (same-origin
  // behind an ingress, or VITE_API_BASE_URL) so the copy-paste command works on
  // any self-host — not just the local dev machine.
  // W17 DEV-02: the CLI wheel this deployment serves (public route); without one
  // the guide keeps the from-a-clone install.
  const { data: cli } = useCliWheel()
  const wheelUrl = cli?.available && cli.download_url ? backendUrl(cli.download_url) : null
  const steps = buildSteps(projectId, backendUrl('/api/v1/ingest/file'), wheelUrl)
  return (
    <section
      aria-label="Getting started"
      className="card border border-[var(--color-border)] relative"
    >
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss getting started guide"
          className="absolute top-3 right-3 text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors"
        >
          <X className="h-4 w-4" />
        </button>
      )}

      <div className="flex items-center gap-3">
        <div className="p-2 rounded-xl bg-[var(--color-accent-muted)] text-[var(--color-accent-ink)]">
          <Rocket className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-base font-semibold text-[var(--color-text)]">
            Welcome to TestLookup{projectName ? ` — ${projectName}` : ''}
          </h2>
          <p className="text-sm text-[var(--color-text-muted)]">
            No test runs here yet. Three steps to your first failure-intelligence signal.
          </p>
        </div>
      </div>

      <ol className="mt-5 space-y-4">
        {steps.map((s) => (
          <li key={s.n} className="flex gap-3">
            <span className="shrink-0 flex h-6 w-6 items-center justify-center rounded-full bg-[var(--color-bg-secondary)] text-xs font-semibold text-[var(--color-text-secondary)]">
              {s.n}
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-[var(--color-text)]">{s.title}</p>
              <p className="text-sm text-[var(--color-text-muted)]">{s.body}</p>
              {s.uploadLink && <UploadLink />}
              {s.command && <CommandRow command={s.command} />}
              {s.altCommand && (
                <>
                  <p className="mt-2 text-2xs text-[var(--color-text-faint)]">{s.altCommand.label}</p>
                  <CommandRow command={s.altCommand.command} />
                </>
              )}
              {s.cliInstall && (
                <>
                  <p className="mt-2 text-2xs text-[var(--color-text-faint)]">
                    No <code className="font-mono">testlookup</code> command yet?{' '}
                    {s.cliFromDeployment
                      ? 'Install the CLI from this deployment once:'
                      : 'The CLI is in the repo — install it once from a clone:'}
                  </p>
                  <CommandRow command={s.cliInstall} />
                  <CliPanelLink />
                </>
              )}
              {s.apiCommand && (
                <>
                  <p className="mt-2 text-2xs text-[var(--color-text-faint)]">
                    Or POST straight to the ingest API from any CI runner:
                  </p>
                  <CommandRow command={s.apiCommand} />
                  <KeyHint />
                </>
              )}
            </div>
          </li>
        ))}
      </ol>

      <div className="mt-5 flex flex-wrap gap-2">
        <Link to="/failures" className="btn-secondary text-sm inline-flex items-center gap-1.5">
          Failures <ArrowRight className="h-3.5 w-3.5" />
        </Link>
        <ScopedLink to="/flaky" className="btn-ghost text-sm inline-flex items-center gap-1.5">
          Flaky tests <ArrowRight className="h-3.5 w-3.5" />
        </ScopedLink>
        <Link to="/release-gate" className="btn-ghost text-sm inline-flex items-center gap-1.5">
          Run gate <ArrowRight className="h-3.5 w-3.5" />
        </Link>
        <Link to="/getting-started" className="btn-ghost text-sm inline-flex items-center gap-1.5">
          <ListChecks className="h-3.5 w-3.5" /> Getting started
        </Link>
        {/*
          The docs hand-off stays IN-APP (/docs/getting-started), not an
          external github.com/blob/main/GETTING_STARTED.md link. TestLookup is
          local-first and routinely self-hosted air-gapped, where an outbound
          github.com link is simply dead — the exact first-run reader who most
          needs the docs can't reach them. The in-app guide serves the same
          getting-started content off the deployment's own origin, so it always
          resolves. (src/content/guide/getting-started.md, routed by /docs/:docId.)
        */}
        <Link to="/docs/getting-started" className="btn-ghost text-sm inline-flex items-center gap-1.5">
          <BookOpen className="h-3.5 w-3.5" /> Documentation <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>
    </section>
  )
}
