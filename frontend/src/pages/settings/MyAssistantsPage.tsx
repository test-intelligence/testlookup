/**
 * My assistants (Admin › Account, `/settings/my-assistants`, every role): the whole path from "I want ChatGPT or
 * Claude to read my test results" to a working connection, without opening the repository's guides (issue 990).
 *
 * In order: the address to paste, the steps inside each assistant, what the assistant can then do, and the list of
 * what is connected as you (`ConnectedAssistantsCard`, also on the profile).
 *
 * Two addresses are shown and neither is made up here:
 *   - the MCP server's, for an assistant that signs in (ChatGPT, a Claude connector): the operator's own
 *     `MCP_OAUTH_RESOURCES`, read from `GET /api/v1/oauth/connect-details`. That call is a 404 while signing in from
 *     an assistant is off; the page then says so, says who turns it on, and still gives the way with an API key;
 *   - the API's, for the Claude Desktop extension, which runs on the reader's computer: `backendUrl`, the address
 *     this page itself reaches the API at, so it is right behind a proxy and with a separate API host alike.
 */
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import useSWR from 'swr'

import ConnectedAssistantsCard from '@/components/account/ConnectedAssistantsCard'
import { scopeText } from '@/components/account/assistantScopes'
import { helpTopicParam } from '@/components/help/helpTopics'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import PageHeader from '@/components/ui/PageHeader'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import Tabs from '@/components/ui/Tabs'
import { useTabParam } from '@/components/ui/useTabParam'
import { usePermissions } from '@/hooks/usePermissions'
import { backendUrl } from '@/services/api'
import { getAssistantConnectDetails, type AssistantConnectDetails } from '@/services/oauthService'
import { copyTextToClipboard } from '@/utils/clipboard'

const HELP_TOPIC = helpTopicParam('/settings/my-assistants')
const TEXT = 'm-0 text-sm text-[var(--color-text-secondary)]'
const MUTED = 'm-0 text-sm text-[var(--color-text-muted)]'
const LINK = 'text-[var(--color-accent-ink)] hover:underline'
const STEPS = 'm-0 list-decimal space-y-2 pl-5 text-sm text-[var(--color-text-secondary)]'
const FIRST_QUESTION = '“Which projects can you see in TestLookup?”'
const EXTENSION_FILE = 'testlookup-claude-desktop.mcpb'
const RELEASES = 'https://github.com/test-intelligence/testlookup/releases'

const ASSISTANTS = ['chatgpt', 'claude', 'claude-desktop', 'terminal'] as const
type Assistant = (typeof ASSISTANTS)[number]
const ASSISTANT_TABS: readonly { id: Assistant; label: string }[] = [
  { id: 'chatgpt', label: 'ChatGPT' },
  { id: 'claude', label: 'Claude' },
  { id: 'claude-desktop', label: 'Claude Desktop' },
  { id: 'terminal', label: 'Claude Code and Codex' },
]

type Loaded = 'loading' | 'off' | { failed: unknown } | AssistantConnectDetails
const isDetails = (loaded: Loaded): loaded is AssistantConnectDetails =>
  typeof loaded === 'object' && 'server_addresses' in loaded
const isOff = (error: unknown) => (error as { response?: { status?: number } } | null)?.response?.status === 404

/** The address this page reaches the API at, without the trailing slash: what the Claude Desktop extension needs. */
const apiAddress = () => backendUrl('/').replace(/\/+$/, '')

export default function MyAssistantsPage() {
  // Not retried by itself: a 404 is an answer ("turned off"), and a failure shows Retry.
  const { data, error, isLoading, isValidating, mutate } = useSWR('assistant-connect-details', getAssistantConnectDetails, {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  })
  const [assistant, setAssistant] = useTabParam(ASSISTANTS, 'chatgpt')
  const { isAdmin, canGenerateApiKeys } = usePermissions()

  const loaded: Loaded = data
    ? data
    : isLoading || (error && isValidating)
      ? 'loading'
      : isOff(error) ? 'off' : { failed: error }
  const load = () => mutate()
  const details = isDetails(loaded) ? loaded : null
  const signInSteps = details ? null : <NoSignIn loaded={loaded} />

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="My assistants"
        subtitle="Connect ChatGPT, Claude or another assistant to TestLookup as you, and see what is connected"
        helpTopic={HELP_TOPIC}
      />

      <section className="card flex flex-col gap-3" data-testid="assistant-address" aria-labelledby="assistant-address-title">
        <h2 id="assistant-address-title" className={PANEL_TITLE_CLASS}>1. Copy the server address</h2>
        {loaded === 'loading' && <div className="flex justify-center py-4"><LoadingSpinner /></div>}
        {loaded === 'off' && <SignInIsOff />}
        {typeof loaded === 'object' && 'failed' in loaded && (
          <DataUnavailable error={loaded.failed} onRetry={() => void load()} testId="assistant-address-unavailable" />
        )}
        {details && <ServerAddresses addresses={details.server_addresses} />}
      </section>

      <section className="card flex flex-col gap-3" data-testid="assistant-steps" aria-labelledby="assistant-steps-title">
        <h2 id="assistant-steps-title" className={PANEL_TITLE_CLASS}>2. Add it in your assistant</h2>
        <Tabs items={ASSISTANT_TABS} value={assistant} onChange={setAssistant} ariaLabel="Which assistant" />
        <div data-assistant-steps={assistant} className="flex flex-col gap-3">
          {assistant === 'chatgpt' && (signInSteps ?? <ChatGptSteps />)}
          {assistant === 'claude' && (signInSteps ?? <ClaudeSteps />)}
          {assistant === 'claude-desktop' && <ClaudeDesktopSteps canOwnKeys={canGenerateApiKeys} canSignIn={Boolean(details)} />}
          {assistant === 'terminal' && <TerminalSteps canOwnKeys={canGenerateApiKeys} canSignIn={Boolean(details)} />}
        </div>
      </section>

      <section className="card flex flex-col gap-3" data-testid="assistant-abilities" aria-labelledby="assistant-abilities-title">
        <h2 id="assistant-abilities-title" className={PANEL_TITLE_CLASS}>What the assistant can do</h2>
        <Abilities details={details} />
      </section>

      <ConnectedAssistantsCard />
      <p className={MUTED} data-testid="assistant-elsewhere">
        An assistant that uses an API key is not in this list. To stop it, revoke its key under{' '}
        <Link to="/settings/my-api-keys" className={LINK}>My API keys</Link>.
        {isAdmin && (
          <>
            {' '}Everybody&rsquo;s connections are under Admin, Security &amp; access,{' '}
            <Link to="/settings/assistants" className={LINK}>Connected assistants</Link>.
          </>
        )}
      </p>
    </div>
  )
}

// ── 1. The address ────────────────────────────────────────────────────────────

function CopyableAddress({ value, what }: { value: string; what: string }) {
  const copy = async () => {
    if (await copyTextToClipboard(value)) toast.success(`${what} copied`)
    else toast.error('Clipboard access denied. Copy it by hand.')
  }
  return (
    <span className="flex flex-wrap items-center gap-2" data-copyable-address="">
      <code className="rounded bg-[var(--color-bg-secondary)] px-2 py-1 text-sm text-[var(--color-text)] [overflow-wrap:anywhere]">
        {value}
      </code>
      <button type="button" className="btn-secondary btn-sm" aria-label={`Copy the ${what.toLowerCase()}`} onClick={() => void copy()}>
        Copy
      </button>
    </span>
  )
}

function ServerAddresses({ addresses }: { addresses: string[] }) {
  if (addresses.length === 0) {
    return (
      <p role="status" className={TEXT}>
        Signing in from an assistant is turned on, but this TestLookup has no server address set. The person who runs
        the server sets it (<code>MCP_OAUTH_RESOURCES</code>). Ask a TestLookup administrator.
      </p>
    )
  }
  return (
    <>
      <p className={TEXT}>
        This is the address of this TestLookup&rsquo;s MCP server, the part an assistant talks to. Paste it where your
        assistant asks for a server address or URL.
      </p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Server address">
        {addresses.map((address) => (
          <li key={address}><CopyableAddress value={address} what="Server address" /></li>
        ))}
      </ul>
      {addresses.length > 1 && (
        <p className={MUTED}>
          This TestLookup has {addresses.length} server addresses. They reach the same data. Use the one your team was
          told to use.
        </p>
      )}
    </>
  )
}

function SignInIsOff() {
  return (
    <div role="status" data-testid="assistant-sign-in-off" className="flex flex-col gap-2">
      <p className="m-0 text-sm text-[var(--color-text)]">
        Signing in from an assistant is turned off in this TestLookup, so there is no address to paste into ChatGPT or
        Claude.
      </p>
      <p className={TEXT}>
        It is a server setting (<code>MCP_OAUTH_ENABLED</code>). The person who runs this TestLookup server turns it
        on; ask a TestLookup administrator. Until then, Claude Desktop can connect with an API key: choose{' '}
        <strong>Claude Desktop</strong> below.
      </p>
    </div>
  )
}

/** In place of the steps of an assistant that signs in, while there is no address to give it. */
function NoSignIn({ loaded }: { loaded: Loaded }) {
  if (loaded === 'off') {
    return (
      <p className={TEXT} data-testid="assistant-needs-sign-in">
        This assistant connects by signing in to TestLookup, and that is turned off here (see above). Once it is on,
        the steps are shown here.
      </p>
    )
  }
  return <p className={MUTED}>The steps are shown once the server address above has loaded.</p>
}

// ── 2. The steps ──────────────────────────────────────────────────────────────

const Label = ({ children }: { children: ReactNode }) => <strong className="font-semibold text-[var(--color-text)]">{children}</strong>

/** The last steps are the same for every assistant that signs in: TestLookup's own page. */
function AllowStep({ opener }: { opener: string }) {
  return (
    <li>
      {opener} opens TestLookup in your browser. Sign in if it asks, read the page, choose <Label>one project</Label>{' '}
      and what the assistant may do, then choose <Label>Allow</Label>. If your account has two-factor sign-in, the
      page asks for a code.
    </li>
  )
}

function ChatGptSteps() {
  return (
    <>
      <ol className={STEPS} aria-label="Steps for ChatGPT">
        <li>
          In ChatGPT, open{' '}
          <a href="https://chatgpt.com/plugins" target="_blank" rel="noreferrer" className={LINK}>chatgpt.com/plugins</a>,
          choose the plus button, then <Label>Add custom MCP server</Label>.
        </li>
        <li>
          Give it a name, paste the server address from step 1 as the URL and choose <Label>OAuth</Label>. Leave the
          client ID and the secret empty.
        </li>
        <li>Confirm that you understand the warning, then choose <Label>Create as a plugin</Label>.</li>
        <AllowStep opener="ChatGPT" />
        <li>
          Install the plugin if ChatGPT asks. In a new chat type <code>@</code>, choose TestLookup and ask:{' '}
          {FIRST_QUESTION}
        </li>
      </ol>
      <p className={MUTED}>
        If ChatGPT has no <Label>Add custom MCP server</Label> choice, your ChatGPT plan does not include it or your
        workspace&rsquo;s administrator has not allowed it.
      </p>
    </>
  )
}

function ClaudeSteps() {
  return (
    <>
      <ol className={STEPS} aria-label="Steps for Claude">
        <li>
          In Claude, open{' '}
          <a href="https://claude.ai/customize/connectors" target="_blank" rel="noreferrer" className={LINK}>
            claude.ai/customize/connectors
          </a>
          , choose <Label>+ Add</Label>, then <Label>Add custom connector</Label>.
        </li>
        <li>
          Paste the server address from step 1 as the URL and choose <Label>OAuth</Label>. If Claude asks which client
          to use, choose <Label>Claude&rsquo;s OAuth client (CIMD)</Label>.
        </li>
        <li>Choose <Label>Add</Label>, then <Label>Connect</Label>.</li>
        <AllowStep opener="Claude" />
        <li>
          In a new chat choose <Label>+</Label>, then <Label>Connectors</Label>, and switch TestLookup on. Ask:{' '}
          {FIRST_QUESTION}
        </li>
      </ol>
      <p className={MUTED}>
        The connector then works in Claude on the web, in the desktop app and on a phone. On a Team or Enterprise plan
        an owner adds the connector for the organization.
      </p>
    </>
  )
}

interface KeyHolder { canOwnKeys: boolean; canSignIn: boolean }

/** The key an assistant on the reader's own computer uses. A streaming key is the mistake the guides invited. */
function KeyStep({ canOwnKeys, canSignIn, field }: { canOwnKeys: boolean; canSignIn: boolean; field?: string }) {
  return (
    <li>
      {field ? <>For <Label>{field}</Label>, create</> : 'Create'} a key under Admin, Account,{' '}
      <Link to="/settings/my-api-keys" className={LINK}>My API keys</Link>: choose <Label>Generate key</Label>, set an
      expiry in days and choose the <code>project:read</code> scope. A key with no scopes has your full access, so do
      not give one to an assistant. A key from <Label>Streaming API keys</Label> does not work: it sends results and
      reads nothing.
      {!canOwnKeys && (
        <span className="mt-1 block text-[var(--ui-warning-ink)]" data-testid="assistant-no-keys">
          Your role cannot own API keys; that needs the QA engineer role or higher. Ask an administrator
          {canSignIn ? ', or connect ChatGPT or Claude, which sign in and need no key.' : '.'}
        </span>
      )}
    </li>
  )
}

function ClaudeDesktopSteps({ canOwnKeys, canSignIn }: KeyHolder) {
  return (
    <>
      <p className={TEXT}>
        Claude Desktop runs the connection on your own computer with an extension and an API key. It does not use the
        server address from step 1, and it works while signing in from an assistant is turned off.
      </p>
      <ol className={STEPS} aria-label="Steps for Claude Desktop">
        <li>
          Get the file <code>{EXTENSION_FILE}</code> from the person who runs your TestLookup, or from the{' '}
          <a href={RELEASES} target="_blank" rel="noreferrer" className={LINK}>TestLookup release page</a>. Open it, or
          drag it into the Claude Desktop window, and choose to install it.
        </li>
        <li>
          <span className="flex flex-col gap-1.5">
            <span>For <Label>TestLookup address</Label>, enter the address of this TestLookup&rsquo;s API:</span>
            <CopyableAddress value={apiAddress()} what="TestLookup address" />
          </span>
        </li>
        <KeyStep canOwnKeys={canOwnKeys} canSignIn={canSignIn} field="TestLookup API key" />
        <li>
          Leave <Label>Read only</Label> on if the assistant should only answer questions. Turn the extension on and
          ask: {FIRST_QUESTION}
        </li>
      </ol>
      <p className={MUTED}>
        The first start downloads what the extension needs, which can take a minute. If it does not start, open
        Settings, Developer in Claude Desktop and read the server&rsquo;s log.
      </p>
    </>
  )
}

function TerminalSteps({ canOwnKeys, canSignIn }: KeyHolder) {
  return (
    <>
      <p className={TEXT}>
        Claude Code and Codex work in a developer&rsquo;s terminal. They connect with one command and an API key.
      </p>
      <ol className={STEPS} aria-label="Steps for Claude Code and Codex">
        <KeyStep canOwnKeys={canOwnKeys} canSignIn={canSignIn} />
        <li>
          Follow the section for Claude Code or for Codex in <code>user-guide/assistant-connectors.md</code> in the
          TestLookup repository. It gives the command to run and where the key goes.
        </li>
        <li>Ask: {FIRST_QUESTION}</li>
      </ol>
      <p className={MUTED}>
        More about the server and its tools is in the guide under{' '}
        <Link to="/docs/integrations#mcp-server" className={LINK}>Integrations, MCP server</Link>.
      </p>
    </>
  )
}

// ── What the assistant can do ─────────────────────────────────────────────────

function Abilities({ details }: { details: AssistantConnectDetails | null }) {
  const extra = details ? details.scopes.filter((scope) => scope !== 'project:read') : []
  return (
    <ul className="m-0 list-disc space-y-2 pl-5 text-sm text-[var(--color-text-secondary)]">
      <li>
        It works as you, in the one project you choose when you connect, and can never do more than your own role
        allows. Connect again for another project.
      </li>
      {details && (
        <li data-testid="assistant-scopes">
          It can always: {scopeText('project:read')}.{' '}
          {extra.length > 0
            ? <>When you connect you can also tick: {extra.map(scopeText).join('; ')}.</>
            : 'This TestLookup lets a connected assistant do nothing else.'}
        </li>
      )}
      <li>
        A decision that belongs to a QA lead, a new or edited test case and a recorded result are not made straight
        away. The assistant gives you a link; you approve or reject the change in TestLookup, and the page counts down
        the time you have.
      </li>
      {details && (
        <li data-testid="assistant-ends">
          A connection ends by itself {details.ends_after_days} days after you allowed it, after{' '}
          {details.ends_after_unused_days} days without use, and when you change your password or leave the project.
        </li>
      )}
      <li>An assistant that uses an API key can do what the key&rsquo;s scopes allow, as you.</li>
    </ul>
  )
}
