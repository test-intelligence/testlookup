import { Fragment, useLayoutEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Check, Copy, Key, Loader2, Plus, ShieldAlert, Trash2, X } from 'lucide-react'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import { helpTopicParam } from '@/components/help/helpTopics'
import EmptyState from '@/components/ui/EmptyState'
import ProjectRequiredEmptyState from '@/components/ui/ProjectRequiredEmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import DataUnavailable from '@/components/ui/DataUnavailable'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { revocationImpact } from './keyRevocation'
import InlineFormSection from '@/components/ui/inPage/InlineFormSection'
import InlineRowSection from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot, type InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { serverReason } from '@/services/apiErrors'
import { apiKeyService } from '@/services/apiKeyService'
import { refreshApiKeys, useApiKeys } from '@/hooks/useApiKeys'
import { usePermissions } from '@/hooks/usePermissions'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { copyTextToClipboard } from '@/utils/clipboard'
import { formatCompactDateTime } from '@/utils/formatters'
import type { ApiKey, ApiKeyCreatedResponse } from '@/types/apiKey'
import { readRunsCommand, streamIngestCommand } from './apiKeysCurl'

const STREAM_WRITE_SCOPE = 'stream:write'
const READ_SCOPE = 'project:read'

/** What a project key may do, one scope each (issue 955). Every scope is on "My API keys" and in the API. */
const KEY_ACCESS = [
  { scope: STREAM_WRITE_SCOPE, label: 'Upload results from CI' },
  { scope: READ_SCOPE, label: 'Read only' },
] as const

/**
 * Two API-key surfaces, named apart (UX redesign P5 item 3): this page is the
 * PROJECT's keys, for CI result streaming; the keys a person owns are "My API
 * keys" on the Users page (`MY_API_KEYS_HREF`).
 *
 * W27b PAN-06: no modal and no native confirm. A generated key's one-time
 * secret is shown once, IN THE PAGE, in the `API key generated` section that
 * takes the generate form's place (X / Done / Escape close it and drop the
 * key from state); while it is shown, Generate streaming key asks before it
 * replaces it. A key row's Revoke asks in a row under it.
 */
const STREAMING_API_KEYS_TITLE = 'Streaming API keys'
const MY_API_KEYS_HREF = '/settings/my-api-keys'
const HELP_TOPIC = helpTopicParam('/settings/api-keys')

/** The table stamp ('Sep 18, 11:50', fixed en-US, W29a UIX-10); '—' when missing or invalid. */
function formatDateTime(value: string | null): string {
  return formatCompactDateTime(value)
}

function CopyButton({ value, label = 'Copy' }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  const onCopy = async () => {
    const ok = await copyTextToClipboard(value)
    if (ok) {
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } else {
      toast.error('Clipboard access denied — copy manually')
    }
  }
  return (
    <button
      type="button"
      onClick={onCopy}
      className="inline-flex items-center gap-1.5 rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-2 py-1 text-xs text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
    >
      {copied ? <Check className="h-3.5 w-3.5 text-[var(--status-passed-ink)]" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? 'Copied' : label}
    </button>
  )
}

function GenerateKeyForm({
  projectId,
  projectLabel,
  onCreated,
  onCancel,
}: {
  projectId: string
  projectLabel: string
  onCreated: (key: ApiKeyCreatedResponse) => void
  onCancel: () => void
}) {
  const [name, setName] = useState('')
  const [expiresDays, setExpiresDays] = useState<number | ''>(90)
  const [scope, setScope] = useState<string>(STREAM_WRITE_SCOPE)
  const [submitting, setSubmitting] = useState(false)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return
    setSubmitting(true)
    try {
      const created = await apiKeyService.create({
        name: name.trim(),
        scopes: [scope],
        project_id: projectId,
        expires_days: typeof expiresDays === 'number' ? expiresDays : null,
      })
      await refreshApiKeys()
      onCreated(created)
    } catch (err: unknown) {
      const detail =
        serverReason(err) ??
        (err as Error)?.message ??
        'Failed to generate API key'
      toast.error(detail)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={submit} className="card space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--color-text)]">Generate streaming key</h3>
          <p className="text-xs text-[var(--color-text-muted)] mt-0.5">
            Project-scoped key with the <code className="px-1 bg-[var(--color-bg-secondary)] rounded">{scope}</code> scope.
            Bound to <span className="text-[var(--color-text-secondary)]">{projectLabel}</span>.
          </p>
        </div>
        <button
          type="button"
          onClick={onCancel}
          className="text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
          aria-label="Close"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <label className="space-y-1">
          <span className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">Access</span>
          <select
            value={scope}
            onChange={e => setScope(e.target.value)}
            className="w-full bg-[var(--color-bg-secondary)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-1.5 focus:outline-none focus:ring-2 focus:ring-[var(--color-ring)]"
          >
            {KEY_ACCESS.map(a => <option key={a.scope} value={a.scope}>{a.label}</option>)}
          </select>
        </label>
        <label className="space-y-1">
          <span className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">Name</span>
          <input
            type="text"
            required
            value={name}
            onChange={e => setName(e.target.value)}
            placeholder="ci-runner-prod"
            className="w-full bg-[var(--color-bg-secondary)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-1.5 focus:outline-none focus:ring-2 focus:ring-[var(--color-ring)]"
            maxLength={100}
            minLength={2}
          />
        </label>
        <label className="space-y-1">
          <span className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">Expires (days)</span>
          <input
            type="number"
            min={1}
            max={365}
            value={expiresDays}
            onChange={e => setExpiresDays(e.target.value === '' ? '' : Number(e.target.value))}
            className="w-full bg-[var(--color-bg-secondary)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-1.5 focus:outline-none focus:ring-2 focus:ring-[var(--color-ring)]"
          />
          <span className="text-2xs text-[var(--color-text-muted)]">Leave blank for no expiry</span>
        </label>
      </div>

      <div className="flex items-center justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-1.5 text-sm text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)]"
        >
          Cancel
        </button>
        <button
          type="submit"
          disabled={submitting || !name.trim()}
          className="btn-primary inline-flex items-center gap-1.5"
        >
          {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Key className="h-3.5 w-3.5" />}
          {submitting ? 'Generating…' : 'Generate'}
        </button>
      </div>
    </form>
  )
}

/**
 * The one-time key, shown once in the page (W27b; it was a modal dialog). With a `slot` it keeps that slot
 * dirty while it is shown, so opening the generate form in its place asks first instead of dropping it.
 */
export function CreatedKeyModal({
  created,
  baseUrl,
  projectLabel,
  onClose,
  slot,
}: {
  created: ApiKeyCreatedResponse
  baseUrl: string
  projectLabel: string
  onClose: () => void
  slot?: InlineSlot
}) {
  // A layout effect: the slot is dirty before the browser can deliver the next click.
  const setSlotDirty = slot?.setDirty
  useLayoutEffect(() => {
    setSlotDirty?.(true)
  }, [setSlotDirty])
  const propertiesSnippet = useMemo(
    () =>
      `# testlookup.properties — drop into src/test/resources/ (Java/TestNG/JUnit)
# or the project root (pytest, jest, mocha, go). All SDKs honour these keys.
testlookup.endpoint=${baseUrl}
testlookup.api.key=${created.raw_key}
testlookup.project=${projectLabel}
testlookup.launch=Smoke suite
# Optional CI metadata — usually injected by your CI runner:
# testlookup.build=\${CI_BUILD_NUMBER}
# testlookup.branch=\${CI_BRANCH}
# testlookup.commit=\${CI_COMMIT_SHA}
`,
    [created.raw_key, baseUrl, projectLabel],
  )

  // The files and the Python example send results, which a read-only key may not.
  const uploads = created.scopes.length === 0 || created.scopes.includes(STREAM_WRITE_SCOPE)
  const curlSnippet = useMemo(
    () => (uploads
      ? streamIngestCommand(created.raw_key, baseUrl)
      : readRunsCommand(created.raw_key, baseUrl, created.project_id ?? '')),
    [uploads, created.raw_key, created.project_id, baseUrl],
  )

  const pythonSnippet = useMemo(
    () =>
      `import asyncio
from testlookup_reporter import LiveStream

async def main():
    # All config below can also live in testlookup.properties
    # (the file shown above on this page).
    async with LiveStream(
        base_url="${baseUrl}",
        api_key="${created.raw_key}",
        run_id="ci-build-1",
        launch_name="Smoke suite",
    ) as s:
        await s.record("test_login", "PASSED", 120)
        await s.record("test_logout", "FAILED", 340, error="AssertionError")

asyncio.run(main())`,
    [created.raw_key, baseUrl],
  )

  return (
    <InlineFormSection
      title={<span className="text-[var(--status-passed-ink)]">API key generated</span>}
      titleId="api-key-generated-title"
      headingLevel={3}
      description={
        <p className="m-0 text-xs">
          Copy the key now — it won't be shown again. Store it in {uploads ? 'your CI secret manager' : 'a secret manager'}.
        </p>
      }
      onClose={onClose}
      slot={slot}
      footer={
        <button
          type="button"
          onClick={onClose}
          className="btn-primary"
        >
          Done
        </button>
      }
    >
      {/* In the page (W27b): the section grows with its three snippets and the page scrolls; the modal's
          max-h + overflow-y-auto (its Done was once pushed off a 720 px viewport) has no job here. */}
      <div className="space-y-4">
        <div className="rounded border border-[var(--status-passed-bd)]/40 bg-[var(--status-passed-bg)]/20 p-3">
          <div className="flex items-center justify-between gap-2">
            <code className="font-mono text-sm text-[var(--status-passed-ink)] break-all">{created.raw_key}</code>
            <CopyButton value={created.raw_key} label="Copy key" />
          </div>
        </div>

        {uploads && <div className="space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">testlookup.properties</p>
            <CopyButton value={propertiesSnippet} label="Copy file" />
          </div>
          <pre className="overflow-x-auto rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3 text-xs text-[var(--color-text-secondary)]">
            {propertiesSnippet}
          </pre>
        </div>}

        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">curl</p>
            <CopyButton value={curlSnippet} label="Copy snippet" />
          </div>
          <pre className="overflow-x-auto rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3 text-xs text-[var(--color-text-secondary)]">
            {curlSnippet}
          </pre>
        </div>

        {uploads && <div className="space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">Python (testlookup-reporter ≥ 1.1)</p>
            <CopyButton value={pythonSnippet} label="Copy snippet" />
          </div>
          <pre className="overflow-x-auto rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-3 text-xs text-[var(--color-text-secondary)]">
            {pythonSnippet}
          </pre>
        </div>}
      </div>
    </InlineFormSection>
  )
}

function ApiKeysPageContent({ isAdmin }: { isAdmin: boolean }) {
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const project = useProjectStore(s => s.activeProject)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID
  const projectId = isAllProjects ? null : (activeProjectId ?? null)
  const projectLabel = project?.name ?? 'this project'

  const { data: fetchedKeys, isLoading, error, mutate } = useApiKeys(projectId)
  // Only keys bound to THIS project. The server already narrows an admin's
  // list to it, but answers a non-admin with every key they own, bound to any
  // project or none (`GET /api/v1/keys` ignores `project_id` for them) — which
  // listed personal keys here as this project's streaming keys. Those are on
  // "My API keys". With no project picked yet there is no project's key to
  // show: `project_id === null` would match exactly the personal ones.
  const keys = useMemo(
    () => fetchedKeys?.filter(key => projectId !== null && key.project_id === projectId),
    [fetchedKeys, projectId],
  )
  // W27b: the generate form and the generated key share one place (between the pointer and the keys card),
  // one at a time; the key's section keeps the slot dirty, so Generate streaming key asks before replacing it.
  const slot = useInlineSlot<'generate' | 'created'>()
  const [created, setCreated] = useState<{
    key: ApiKeyCreatedResponse
    projectLabel: string
  } | null>(null)
  // The one-time key lives only while its section is the open one: replaced (after the question) or closed,
  // it is dropped from state.
  if (created && slot.openKey !== 'created') setCreated(null)
  const [revokingId, setRevokingId] = useState<string | null>(null)
  // A key row's Revoke question, under that row (one at a time; nothing is sent until its own button).
  const [confirmingRevoke, setConfirmingRevoke] = useState<string | null>(null)

  // Same-origin base URL is what clients will hit; useful for snippet generation.
  const baseUrl = typeof window !== 'undefined' ? window.location.origin : ''

  const onRevoke = async (key: ApiKey) => {
    setRevokingId(key.id)
    try {
      await apiKeyService.revoke(key.id)
      await refreshApiKeys()
      toast.success('API key revoked')
    } catch (err: unknown) {
      const detail =
        serverReason(err) ??
        (err as Error)?.message ??
        'Failed to revoke key'
      toast.error(detail)
    } finally {
      setRevokingId(null)
    }
  }

  if (isAllProjects) {
    return (
      <div className="space-y-4">
        <PageHeader compact helpTopic={HELP_TOPIC} title={STREAMING_API_KEYS_TITLE} subtitle="The keys CI uses to stream results, one project at a time" />
        <ProjectRequiredEmptyState
          icon={<Key className="h-10 w-10" />}
          description="Streaming API keys are bound to a single project."
        />
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        helpTopic={HELP_TOPIC}
        title={STREAMING_API_KEYS_TITLE}
        subtitle={`Project-bound keys CI uses to stream results into ${projectLabel}`}
        actions={
          isAdmin ? (
            <button
              type="button"
              onClick={() => slot.open('generate')}
              disabled={!projectId || slot.openKey === 'generate'}
              className="btn-primary inline-flex items-center gap-1.5"
            >
              <Plus className="h-3.5 w-3.5" />
              Generate streaming key
            </button>
          ) : null
        }
      />

      <p data-my-api-keys-pointer="" className="text-xs text-[var(--color-text-muted)]">
        Keys you own yourself, for your own scripts and pipelines, are under{' '}
        <Link to={MY_API_KEYS_HREF} className="text-[var(--color-accent-ink)] hover:underline">My API keys</Link>.
      </p>

      {!isAdmin && (
        <div className="card flex items-center gap-3 border-[var(--status-broken-bd)]/30 bg-[var(--status-broken-bg)]/10 py-3 px-4">
          <ShieldAlert className="h-4 w-4 text-[var(--status-broken-ink)] flex-shrink-0" />
          <p className="text-sm text-[var(--status-broken-ink)]">
            Project-scoped streaming keys can only be generated by an Administrator. Ask an admin to mint one for this project.
            {' '}This list shows the ones you own; an Administrator sees every key bound to the project.
          </p>
        </div>
      )}

      {slot.openKey === 'generate' && projectId && (
        <GenerateKeyForm
          projectId={projectId}
          projectLabel={projectLabel}
          onCreated={(key) => {
            slot.open('created')
            setCreated({ key, projectLabel })
          }}
          onCancel={() => slot.close()}
        />
      )}
      {/* W27b: the generated key, shown once in the generate form's place (it was a modal dialog). */}
      {slot.openKey === 'created' && created && (
        <CreatedKeyModal
          created={created.key}
          baseUrl={baseUrl}
          projectLabel={created.projectLabel}
          slot={slot}
          onClose={() => {
            setCreated(null)
            slot.close()
          }}
        />
      )}

      <div className="card p-0 overflow-hidden">
        {isLoading ? (
          <div className="flex justify-center py-10"><LoadingSpinner size="lg" /></div>
        ) : error ? (
          <DataUnavailable error={error} onRetry={() => { void mutate() }} testId="api-keys-unavailable" />
        ) : !keys || keys.length === 0 ? (
          <div className="px-4 py-10">
            <EmptyState
              icon={<Key className="h-10 w-10" />}
              title="No streaming keys yet"
              description={
                isAdmin
                  ? 'Generate a streaming key to start ingesting test execution status from CI.'
                  : 'None of your keys are bound to this project.'
              }
            />
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-[var(--color-bg-secondary)]/40 text-[var(--color-text-muted)]">
              <tr className="text-left">
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-4 py-2 font-medium">Hint</th>
                <th className="px-4 py-2 font-medium">Scopes</th>
                <th className="px-4 py-2 font-medium">Created</th>
                <th className="px-4 py-2 font-medium">Last used</th>
                <th className="px-4 py-2 font-medium">Expires</th>
                <th className="px-4 py-2"></th>
              </tr>
            </thead>
            <tbody>
              {keys.map(key => (
                <Fragment key={key.id}>
                <tr className="border-t border-[var(--color-border)]">
                  <td className="px-4 py-2 text-[var(--color-text)]">{key.name}</td>
                  <td className="px-4 py-2 font-mono text-xs text-[var(--color-text-muted)]">{key.key_hint}</td>
                  <td className="px-4 py-2">
                    {key.scopes.length === 0 ? (
                      <span className="text-xs text-[var(--color-text-muted)]">full access</span>
                    ) : (
                      <div className="flex flex-wrap gap-1">
                        {key.scopes.map(scope => (
                          <span
                            key={scope}
                            className="rounded bg-[var(--color-bg-secondary)] px-1.5 py-0.5 text-2xs font-mono text-[var(--color-text-secondary)]"
                          >
                            {scope}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-2 text-[var(--color-text-muted)]">{formatDateTime(key.created_at)}</td>
                  <td className="px-4 py-2 text-[var(--color-text-muted)]">{formatDateTime(key.last_used_at)}</td>
                  <td className="px-4 py-2 text-[var(--color-text-muted)]">{formatDateTime(key.expires_at)}</td>
                  <td className="px-4 py-2 text-right">
                    <button
                      type="button"
                      onClick={() => setConfirmingRevoke(key.id)}
                      disabled={revokingId === key.id}
                      className="inline-flex items-center gap-1 text-xs text-[var(--status-failed-ink)] hover:text-[var(--status-failed-ink)] disabled:opacity-50"
                    >
                      {revokingId === key.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                      Revoke
                    </button>
                  </td>
                </tr>
                {/* W27b: the Revoke question, in a row under the key's row. */}
                {confirmingRevoke === key.id && (
                  <InlineRowSection colSpan={7}>
                    <InlineConfirm
                      message={<>Revoke &quot;<strong>{key.name}</strong>&quot;? Clients using this key will fail immediately. {revocationImpact(key.active_descendants)}</>}
                      confirmLabel="Revoke"
                      tone="danger"
                      onConfirm={() => { setConfirmingRevoke(null); void onRevoke(key) }}
                      onCancel={() => setConfirmingRevoke(null)}
                    />
                  </InlineRowSection>
                )}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </div>

    </div>
  )
}

export default function ApiKeysPage() {
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const { isAdmin, role } = usePermissions()
  const authSessionKey = useAuthStore(
    s => `${s.sessionGeneration}:${s.user?.id ?? 'anonymous'}`,
  )

  // API-key form and one-time secret state is project-bound. Remounting the
  // content on an authority change prevents either from crossing projects,
  // users, sessions, or permission changes. It also fences late create results
  // because the component that initiated the request is no longer mounted.
  const authorityKey = `${activeProjectId ?? 'no-project'}:${authSessionKey}:${role}`
  return <ApiKeysPageContent key={authorityKey} isAdmin={isAdmin} />
}
