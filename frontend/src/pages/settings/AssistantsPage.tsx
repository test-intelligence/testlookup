/**
 * Connected assistants (Settings › Security & access, administrators): who let ChatGPT, Claude or another assistant use
 * TestLookup as them, and which assistants may ask.
 *
 * A person's own list is on their profile (`ConnectedAssistantsCard`); this is everybody's. Ending a connection refuses
 * its next request. Disabling an assistant ends every connection made through it and stops new ones.
 *
 * Two things here can look fine and not work, so each row says so: a connection or an assistant the server's settings
 * no longer allow, and a registered assistant whose return address is not in those settings yet.
 */
import { Fragment, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Lock, Plug, Plus } from 'lucide-react'
import toast from 'react-hot-toast'

import { scopeText } from '@/components/account/assistantScopes'
import { helpTopicParam } from '@/components/help/helpTopics'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import Field from '@/components/ui/Field'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import InlineFormSection from '@/components/ui/inPage/InlineFormSection'
import InlineRowSection from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot, type InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import PageHeader from '@/components/ui/PageHeader'
import Pagination from '@/components/ui/Pagination'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import { Table, Td, Th } from '@/components/ui/Table'
import {
  CONNECTIONS_PAGE_SIZE, refreshAssistantAdmin, useAssistantClients, useEveryonesAssistants,
} from '@/hooks/useAssistantAdmin'
import { usePermissions } from '@/hooks/usePermissions'
import { serverReason } from '@/services/apiErrors'
import {
  disableAssistantClient, disconnectAssistant, enableAssistantClient, registerAssistantClient,
  type AssistantClient, type PersonsConnectedAssistant,
} from '@/services/oauthService'
import { copyTextToClipboard } from '@/utils/clipboard'
import { formatCompactDateTime } from '@/utils/formatCompactDateTime'

const HELP_TOPIC = helpTopicParam('/settings/assistants')
const MUTED = 'm-0 text-xs text-[var(--color-text-muted)]'
const WARNING = 'm-0 mt-1 text-xs text-[var(--ui-warning-ink)]'
const BY_HAND = 'registered by an administrator'

const personOf = ({ full_name, username }: PersonsConnectedAssistant) => full_name || username
const isOff = (error: unknown) => (error as { response?: { status?: number } } | null)?.response?.status === 404

export default function AssistantsPage() {
  const { isAdmin } = usePermissions()
  if (!isAdmin) {
    return (
      <EmptyState
        icon={<Lock className="h-6 w-6" />}
        title="Admin access required"
        description="Everybody's connected assistants are restricted to platform administrators. Yours are under Admin, Account, My assistants."
      />
    )
  }
  return <Assistants />
}

function Assistants() {
  const clients = useAssistantClients()
  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Connected assistants"
        subtitle="Who connected ChatGPT, Claude or another assistant, and which assistants may connect"
        helpTopic={HELP_TOPIC}
      />
      {isOff(clients.error) ? (
        <EmptyState
          icon={<Plug className="h-6 w-6" />}
          testId="assistants-off"
          title="Signing in from an assistant is turned off"
          description="It is a server setting, MCP_OAUTH_ENABLED. Until it is on, assistants can use API keys only, and nothing is listed here."
        />
      ) : (
        <>
          <Connections />
          <Clients read={clients} />
        </>
      )}
    </div>
  )
}

// ── Everybody's connections ───────────────────────────────────────────────────

function Connections() {
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [confirming, setConfirming] = useState<string | null>(null)
  const [ending, setEnding] = useState(false)
  useEffect(() => {
    const wanted = search.trim()
    // Nothing new to search for, as when the page opens: a timer would throw the reader back to the first page.
    if (wanted === query) return
    const id = setTimeout(() => { setQuery(wanted); setPage(1) }, 300)
    return () => clearTimeout(id)
  }, [search, query])
  const { data, error, isLoading, mutate } = useEveryonesAssistants(query, page)
  const total = data?.total ?? 0
  const pages = Math.max(1, Math.ceil(total / CONNECTIONS_PAGE_SIZE))
  // Ending the last connection of the last page leaves that page empty: go to the one before it.
  if (data && !isLoading && page > pages) setPage(pages)

  const end = async (connection: PersonsConnectedAssistant) => {
    setEnding(true)
    try {
      await disconnectAssistant(connection.id)
      toast.success(`${connection.client_name} disconnected for ${personOf(connection)}`)
    } catch (caught) {
      toast.error(serverReason(caught) ?? 'That connection could not be ended.')
    } finally {
      setEnding(false)
      setConfirming(null)
      void refreshAssistantAdmin()
    }
  }

  return (
    <section className="card flex flex-col gap-3" aria-labelledby="assistant-connections">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="assistant-connections" className={PANEL_TITLE_CLASS}>
          Connections{data && !error ? ` (${total})` : ''}
        </h2>
        <input
          type="search"
          className="input w-72"
          aria-label="Search connections"
          placeholder="Search person, project or assistant"
          maxLength={100}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      {error ? (
        <DataUnavailable error={error} onRetry={() => void mutate()} testId="connections-unavailable" />
      ) : !data ? (
        <div className="flex justify-center py-8"><LoadingSpinner /></div>
      ) : data.connections.length === 0 ? (
        <EmptyState compact title={query ? `No connection matches “${query}”.` : 'Nobody has connected an assistant.'} />
      ) : (
        <Table density="dense" aria-labelledby="assistant-connections">
          <thead>
            <tr>
              <Th>Person</Th>
              <Th>Assistant</Th>
              <Th>Project and permissions</Th>
              <Th>Last used</Th>
              <Th><span className="sr-only">Action</span></Th>
            </tr>
          </thead>
          <tbody>
            {data.connections.map((connection) => (
              <Fragment key={connection.id}>
                <tr className="table-row align-top" data-connection={connection.id}>
                  <Td className="break-words">
                    {personOf(connection)}
                    {connection.full_name && <p className={MUTED}>{connection.username}</p>}
                  </Td>
                  <Td className="break-words">
                    {connection.client_name}
                    <p className={MUTED}>{connection.client_host ?? BY_HAND}</p>
                    <p className={MUTED}>
                      Allowed {formatCompactDateTime(connection.approved_at)}
                      {connection.client_address && ` from ${connection.client_address}`}
                    </p>
                  </Td>
                  <Td className="break-words">
                    {connection.project_name}
                    {connection.scopes.map((scope) => <p key={scope} className={MUTED}>{scopeText(scope)}</p>)}
                    {!connection.is_allowed && (
                      <p className={WARNING}>Not working: the server&rsquo;s settings no longer allow it.</p>
                    )}
                  </Td>
                  <Td>
                    {formatCompactDateTime(connection.last_used_at)}
                    <p className={MUTED}>Ends {formatCompactDateTime(connection.expires_at)}</p>
                  </Td>
                  <Td className="text-right">
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      aria-label={`Disconnect ${connection.client_name} for ${personOf(connection)}`}
                      onClick={() => setConfirming(connection.id)}
                    >
                      Disconnect
                    </button>
                  </Td>
                </tr>
                {confirming === connection.id && (
                  <InlineRowSection colSpan={5}>
                    <InlineConfirm
                      message={
                        <>
                          Disconnect <strong>{connection.client_name}</strong> for <strong>{personOf(connection)}</strong>?
                          Its next request is refused. They can connect it again.
                        </>
                      }
                      confirmLabel="Disconnect"
                      cancelLabel="Keep"
                      tone="danger"
                      busy={ending}
                      onConfirm={() => void end(connection)}
                      onCancel={() => setConfirming(null)}
                    />
                  </InlineRowSection>
                )}
              </Fragment>
            ))}
          </tbody>
        </Table>
      )}
      {data && !error && <Pagination page={page} pages={pages} total={total} onChange={setPage} />}
    </section>
  )
}

// ── The assistants that may connect ───────────────────────────────────────────

function stateOf(client: AssistantClient): ReactNode {
  if (!client.is_active) return 'Disabled'
  if (client.is_allowed) return 'Allowed'
  return (
    <>
      Not allowed
      <p className={WARNING}>Its site is no longer in <code>MCP_OAUTH_CLIENT_ID_HOSTS</code>.</p>
    </>
  )
}

/**
 * The return addresses to warn about. One registered by hand was given the addresses it needs, so each one matters. A
 * published description often lists more than anyone uses: it is a problem only when none of them is allowed.
 */
function blockedAddresses(client: AssistantClient): string[] {
  const all = client.refused_redirect_uris.length === client.redirect_uris.length
  return client.kind === 'registered' || all ? client.refused_redirect_uris : []
}

function BlockedAddresses({ client }: { client: AssistantClient }) {
  const blocked = blockedAddresses(client)
  // A plain-http address can only be one on the person's own machine: those have a switch, not a list.
  const onTheirMachine = blocked.filter((uri) => uri.startsWith('http://'))
  const elsewhere = blocked.filter((uri) => !uri.startsWith('http://'))
  return (
    <>
      {elsewhere.length > 0 && (
        <p className={`${WARNING} [overflow-wrap:anywhere]`}>
          A sign-in cannot return to {elsewhere.join(', ')} until it is in <code>MCP_OAUTH_REDIRECT_URIS</code>.
        </p>
      )}
      {onTheirMachine.length > 0 && (
        <p className={`${WARNING} [overflow-wrap:anywhere]`}>
          A sign-in cannot return to {onTheirMachine.join(', ')} until <code>MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS</code> is on.
        </p>
      )}
    </>
  )
}

function ClientId({ value }: { value: string }) {
  const copy = async () => {
    if (await copyTextToClipboard(value)) toast.success('Client ID copied')
    else toast.error('Clipboard access denied. Copy it by hand.')
  }
  return (
    <span className="flex flex-wrap items-center gap-2">
      <code className="text-xs [overflow-wrap:anywhere]">{value}</code>
      <button type="button" className="btn-secondary btn-sm" onClick={() => void copy()}>Copy</button>
    </span>
  )
}

function Clients({ read }: { read: ReturnType<typeof useAssistantClients> }) {
  const { data: clients, error, mutate } = read
  const slot = useInlineSlot<'register'>()
  const [confirming, setConfirming] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const change = async (client: AssistantClient, send: () => Promise<unknown>, done: string) => {
    setBusy(client.id)
    try {
      await send()
      toast.success(done)
    } catch (caught) {
      toast.error(serverReason(caught) ?? `${client.name} could not be changed.`)
    } finally {
      setBusy(null)
      setConfirming(null)
      void refreshAssistantAdmin()
    }
  }

  return (
    <section className="card flex flex-col gap-3" aria-labelledby="assistant-clients">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="assistant-clients" className={PANEL_TITLE_CLASS}>Assistants</h2>
        <button type="button" className="btn-primary btn-sm inline-flex items-center gap-1.5" onClick={() => slot.open('register')}>
          <Plus className="h-4 w-4" /> Register an assistant
        </button>
      </div>
      <p className="m-0 text-sm text-[var(--color-text-muted)]">
        ChatGPT, Claude and others that describe themselves appear here the first time someone connects one. Register one
        yourself only when it asks for a client ID.
      </p>
      {slot.openKey === 'register' && <RegisterForm slot={slot} />}
      {error ? (
        <DataUnavailable error={error} onRetry={() => void mutate()} testId="assistants-unavailable" />
      ) : !clients ? (
        <div className="flex justify-center py-8"><LoadingSpinner /></div>
      ) : clients.length === 0 ? (
        <EmptyState compact title="No assistant has asked to connect yet." />
      ) : (
        <Table density="dense" aria-labelledby="assistant-clients">
          <thead>
            <tr>
              <Th>Assistant</Th>
              <Th>State</Th>
              <Th numeric>Connections</Th>
              <Th><span className="sr-only">Action</span></Th>
            </tr>
          </thead>
          <tbody>
            {clients.map((client) => (
              <Fragment key={client.id}>
                <tr className="table-row align-top" data-assistant={client.id}>
                  <Td className="break-words">
                    {client.name}
                    <p className={MUTED}>{client.host ?? BY_HAND}</p>
                    {client.kind === 'registered' && <ClientId value={client.client_id} />}
                    {client.is_allowed && <BlockedAddresses client={client} />}
                  </Td>
                  <Td>{stateOf(client)}</Td>
                  <Td numeric>{client.connections}</Td>
                  <Td className="text-right">
                    {client.is_active ? (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        aria-label={`Disable ${client.name}`}
                        onClick={() => setConfirming(client.id)}
                      >
                        Disable
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        aria-label={`Enable ${client.name}`}
                        disabled={busy === client.id}
                        onClick={() => void change(client, () => enableAssistantClient(client.id), `${client.name} may connect again`)}
                      >
                        Enable
                      </button>
                    )}
                  </Td>
                </tr>
                {confirming === client.id && (
                  <InlineRowSection colSpan={4}>
                    <InlineConfirm
                      message={
                        <>
                          Disable <strong>{client.name}</strong>? Nobody can connect it until you enable it again.
                          {client.connections > 0 &&
                            ` This ends its ${client.connections === 1 ? 'connection' : `${client.connections} connections`} now, and enabling it does not bring them back.`}
                        </>
                      }
                      confirmLabel="Disable"
                      tone="danger"
                      busy={busy === client.id}
                      onConfirm={() => void change(client, () => disableAssistantClient(client.id), `${client.name} disabled`)}
                      onCancel={() => setConfirming(null)}
                    />
                  </InlineRowSection>
                )}
              </Fragment>
            ))}
          </tbody>
        </Table>
      )}
    </section>
  )
}

function RegisterForm({ slot }: { slot: InlineSlot<'register'> }) {
  const [name, setName] = useState('')
  const [addresses, setAddresses] = useState('')
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [made, setMade] = useState<AssistantClient | null>(null)
  const wanted = addresses.split(/\s+/).filter(Boolean)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setSaving(true)
    setRefusal(null)
    try {
      setMade(await registerAssistantClient({ name: name.trim(), redirect_uris: wanted }))
      void refreshAssistantAdmin()
    } catch (caught) {
      setRefusal(serverReason(caught) ?? 'The assistant could not be registered. Try again.')
    } finally {
      setSaving(false)
    }
  }

  if (made) {
    return (
      <InlineFormSection
        key="made"
        title={<>{made.name} is registered</>}
        headingLevel={3}
        onClose={slot.close}
        slot={slot}
        footer={<button type="button" className="btn-secondary" onClick={slot.close}>Done</button>}
      >
        <div className="flex flex-col gap-2 text-sm">
          <p className="m-0">Type this client ID into the assistant. There is no client secret.</p>
          <ClientId value={made.client_id} />
          <BlockedAddresses client={made} />
        </div>
      </InlineFormSection>
    )
  }
  return (
    <InlineFormSection
      key="form"
      title="Register an assistant"
      headingLevel={3}
      onClose={slot.close}
      canClose={!saving}
      slot={slot}
      busy={saving}
      onSubmit={(event) => void submit(event)}
      footer={
        <>
          <button type="button" className="btn-secondary" onClick={slot.close} disabled={saving}>Cancel</button>
          <button type="submit" className="btn-primary" disabled={saving || !name.trim() || wanted.length === 0}>
            {saving ? 'Registering…' : 'Register'}
          </button>
        </>
      }
    >
      <div className="flex max-w-2xl flex-col gap-3 text-sm">
        <div>
          <Field label="Name" labelClassName="mb-1 block text-[var(--color-text-muted)]">
            {(id) => (
              <input id={id} className="input w-full" maxLength={200} value={name} onChange={(event) => setName(event.target.value)} />
            )}
          </Field>
          <p className={`${MUTED} mt-1`}>People see it on the page where they allow the assistant.</p>
        </div>
        <div>
          <Field label="Return addresses, one per line" labelClassName="mb-1 block text-[var(--color-text-muted)]">
            {(id) => (
              <textarea
                id={id}
                className="input w-full font-mono text-xs"
                rows={3}
                spellCheck={false}
                placeholder="https://assistant.example.com/oauth/callback"
                value={addresses}
                onChange={(event) => setAddresses(event.target.value)}
              />
            )}
          </Field>
          <p className={`${MUTED} mt-1`}>
            The assistant shows it as its callback or redirect URL. The server&rsquo;s <code>MCP_OAUTH_REDIRECT_URIS</code>{' '}
            must list it too.
          </p>
        </div>
        {refusal && <p role="alert" className="m-0 text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
      </div>
    </InlineFormSection>
  )
}
