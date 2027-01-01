import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowRight, Check, Copy, Terminal } from 'lucide-react'
import { copyTextToClipboard } from '@/utils/clipboard'
import { backendUrl } from '@/services/api'
import { useCliWheel } from '@/hooks/useCliWheel'
import { usePermissions } from '@/hooks/usePermissions'
import {
  CLI_UPLOAD_PANEL_ID, CONNECT_RUNNER_LINK, SAMPLE_REPORT_PATH, cliUploadBlock, cliUploadCommands, serverAddress,
} from './cliUploadCommands'

type CopyState = 'idle' | 'copied' | 'failed'

/**
 * A copy button that says what happened, in words: "Copied" for two seconds,
 * or that the browser refused (a plain-HTTP address can block both clipboard
 * paths), so the click is never silently inert.
 */
function useCopy(text: string): [CopyState, () => void] {
  const [state, setState] = useState<CopyState>('idle')
  const copy = () => {
    void copyTextToClipboard(text).then((ok) => {
      setState(ok ? 'copied' : 'failed')
      setTimeout(() => setState('idle'), ok ? 2000 : 5000)
    })
  }
  return [state, copy]
}

function CopyResult({ state, copied }: { state: CopyState; copied: string }) {
  if (state === 'copied') {
    return (
      <span role="status" className="inline-flex items-center gap-1 text-xs text-[var(--status-passed-ink)]">
        <Check className="h-3.5 w-3.5" /> {copied}
      </span>
    )
  }
  if (state === 'failed') {
    return (
      <span role="status" className="inline-flex items-center gap-1 text-xs text-[var(--status-broken-ink)]">
        <AlertTriangle className="h-3.5 w-3.5" /> Could not copy. Select the text and copy it by hand.
      </span>
    )
  }
  return null
}

function CommandRow({ n, label, command }: { n: number; label: string; command: string }) {
  const [state, copy] = useCopy(command)
  return (
    <li className="flex gap-3" data-cli-command="">
      <span className="shrink-0 flex h-6 w-6 items-center justify-center rounded-full bg-[var(--color-bg-secondary)] text-xs font-semibold text-[var(--color-text-secondary)]">
        {n}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-sm font-medium text-[var(--color-text)]">{label}</span>
          <CopyResult state={state} copied="Copied" />
        </div>
        <div className="mt-1.5 flex items-center justify-between gap-2 rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2">
          <code className="min-w-0 break-all font-mono text-sm text-[var(--color-text-secondary)] select-all">{command}</code>
          <button
            type="button"
            onClick={copy}
            aria-label={`Copy the command: ${label}`}
            title="Copy this command"
            className="shrink-0 text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors"
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </li>
  )
}

/** Where a personal key is created, by the name on screen for this person (guide: Administration, "API keys"). */
function KeySentence() {
  const { canAccessManagement } = usePermissions()
  return (
    <p className="text-sm text-[var(--color-text-muted)]" data-testid="cli-upload-key">
      <code className="font-mono">testlookup init</code> asks for an API key and checks it before it saves anything.{' '}
      <Link to="/settings/my-api-keys" className="text-[var(--color-accent-ink)] hover:underline">
        {canAccessManagement ? 'Admin → Account → My API keys' : 'My profile → My API keys'}
      </Link>
      : create a key there and paste it when <code className="font-mono">testlookup init</code> asks. The key is shown once.
      A key with no scopes works; a scoped key needs <code className="font-mono">project:read</code> and{' '}
      <code className="font-mono">project:write</code>.
    </p>
  )
}

/**
 * "Upload from the CLI" (issue 987): a copy-and-paste block with this
 * deployment's address, the selected project's name and the wheel this server
 * really serves (`GET /api/v1/sdk/cli/info`). At most four commands from
 * nothing to an uploaded run.
 *
 * It creates no key and shows none: it links to My API keys, where the
 * permission checks and the show-once rule already live.
 */
export default function CliUploadPanel({ projectName }: { projectName?: string | null }) {
  const { hasRole } = usePermissions()
  const { data: cli, error: cliError, isLoading } = useCliWheel()
  const wheelUrl = cli?.available && cli.download_url ? backendUrl(cli.download_url) : null
  const commands = cliUploadCommands({ address: serverAddress(backendUrl('/')), projectName, wheelUrl })
  const block = cliUploadBlock(commands)
  const [allState, copyAll] = useCopy(block)
  // Sending results and holding a key both start at QA engineer (the ingest floor).
  const mayUpload = hasRole('QA_ENGINEER')
  const name = projectName?.trim()

  return (
    <section id={CLI_UPLOAD_PANEL_ID} aria-labelledby="cli-upload-title" className="card scroll-mt-4" data-testid="cli-upload-panel">
      <div className="flex items-center gap-3">
        <div className="p-2 rounded-xl bg-[var(--color-bg-secondary)] text-[var(--color-text-muted)]">
          <Terminal className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h2 id="cli-upload-title" className="text-base font-semibold text-[var(--color-text)]">Upload from the CLI</h2>
          <span className="block text-sm text-[var(--color-text-muted)]">
            {name
              ? <>From nothing to a run in <strong className="font-semibold text-[var(--color-text-secondary)]">{name}</strong>, with this server's address filled in.</>
              : 'From nothing to a first run, with this server\'s address filled in.'}
          </span>
        </div>
      </div>

      {!mayUpload && (
        <p className="mt-4 text-sm text-[var(--color-text-muted)]" data-testid="cli-upload-role">
          Uploading results needs the QA engineer role or higher, and so does an API key. Ask a QA engineer or a QA
          lead to upload the first report.
        </p>
      )}

      {mayUpload && isLoading && (
        <p role="status" className="mt-4 text-sm text-[var(--color-text-muted)]">Checking which CLI install this server offers…</p>
      )}

      {mayUpload && !isLoading && (
        <>
          {!wheelUrl && (
            <p className="mt-4 text-sm text-[var(--color-text-muted)]" data-testid="cli-upload-from-source">
              {cliError
                ? 'This server did not answer the CLI download check, so the install below is from a clone of the repository.'
                : 'This server was built without the CLI package, so the install below is from a clone of the repository.'}
            </p>
          )}
          <ol className="mt-4 space-y-4">
            {commands.map((c, i) => (
              <CommandRow key={c.id} n={i + 1} label={c.label} command={c.command} />
            ))}
          </ol>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button type="button" onClick={copyAll} className="btn-secondary btn-sm inline-flex items-center gap-1.5">
              <Copy className="h-3.5 w-3.5" /> Copy all {commands.length} commands
            </button>
            <CopyResult state={allState} copied={`Copied all ${commands.length} commands`} />
          </div>
          <div className="mt-4 space-y-2">
            <KeySentence />
            <p className="text-sm text-[var(--color-text-muted)]">
              The CLI needs Python 3.11 or later{cli?.available && cli.version ? ` (this server offers version ${cli.version})` : ''}.{' '}
              {name
                ? <><code className="font-mono">testlookup init</code> saves {name} as the default project, so the upload needs no project option.</>
                : <>No project is chosen here, so <code className="font-mono">testlookup init</code> lists your projects and asks which one to save as the default.</>}
            </p>
            <p className="text-sm text-[var(--color-text-muted)]">
              Replace <code className="font-mono">{SAMPLE_REPORT_PATH}</code> with your report file, or a directory of
              reports. The build, branch and commit are read from the CI system or from git; anywhere else, add{' '}
              <code className="font-mono">--build</code> and a name.
            </p>
          </div>
        </>
      )}

      <div className="mt-5 border-t border-[var(--color-border)] pt-4" data-testid="cli-upload-runner">
        <h3 className="text-sm font-semibold text-[var(--color-text)]">From a test runner</h3>
        <span className="mt-1 block text-sm text-[var(--color-text-muted)]">
          A reporter sends results while the tests run. It needs a project key, not a personal key: an administrator
          creates one under Admin → Project → Streaming API keys.
        </span>
        <Link to={CONNECT_RUNNER_LINK} className="mt-2 btn-ghost btn-sm inline-flex items-center gap-1.5">
          Connect a test runner <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>
    </section>
  )
}
