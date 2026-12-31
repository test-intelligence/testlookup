import { useEffect, useState } from 'react'
import { CheckCircle2, GitBranch, Save, TestTube, Trash2, XCircle } from 'lucide-react'
import toast from 'react-hot-toast'
import DataUnavailable from '@/components/ui/DataUnavailable'
import ExperimentalBadge from '@/components/ui/ExperimentalBadge'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import PageHeader from '@/components/ui/PageHeader'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import ProjectRequiredEmptyState from '@/components/ui/ProjectRequiredEmptyState'
import { helpTopicParam } from '@/components/help/helpTopics'
import { useProjectStore, ALL_PROJECTS_ID } from '@/store/projectStore'
import { usePermissions } from '@/hooks/usePermissions'
import { serverReason } from '@/services/apiErrors'
import {
  githubIntegrationService,
  type GitHubConnectionTestResponse,
  type GitHubIntegrationRead,
  type GitHubIntegrationWrite,
  type PrCommentMode,
} from '@/services/githubIntegrationService'
import { formatCompactDateTime } from '@/utils/formatters'
import { GitHubAppAdminCard, GitHubAuthMethod } from './GitHubAppSection'
import PrDraftSettings from './PrDraftSettings'
import { useGitHubAppCallback } from '@/hooks/useGitHubAppCallback'

const PR_COMMENT_MODES: { value: PrCommentMode; label: string }[] = [
  { value: 'off', label: 'Off — never comment on PRs' },
  { value: 'failures_only', label: 'Failures only — comment when tests fail (default)' },
  { value: 'always', label: 'Always — comment on every PR run' },
]

const HELP_TOPIC = helpTopicParam('/settings/github')

/**
 * GitHub Checks integration settings — Tier 1 item 5.
 *
 * QA_LEAD+ configures a single GitHub repo per project. On every
 * ingested test run with a full 40-char commit SHA, TestLookup posts
 * a check run to that commit so developers see a green/red check on
 * their PR alongside the CI results.
 *
 * The page is project-scoped — when viewing in All Projects mode,
 * prompts the user to pick a specific project.
 *
 * W27b PAN-06: Remove asks in the page, inside the Repository card under its
 * action row (`InlineConfirm`), never with the browser's prompt.
 */
export default function GitHubIntegrationPage() {
  const activeProjectId = useProjectStore((s) => s.activeProjectId)

  if (!activeProjectId || activeProjectId === ALL_PROJECTS_ID) {
    return (
      <div className="space-y-4">
        <PageHeader compact helpTopic={HELP_TOPIC} title="GitHub Integration" subtitle="Per-project GitHub Checks API configuration" actions={<ExperimentalBadge />} />
        <ProjectRequiredEmptyState
          description="GitHub integration settings are configured per project."
        />
      </div>
    )
  }
  // Keyed: a repository or a typed token must never be saved into another project.
  return <GitHubIntegrationForProject key={activeProjectId} projectId={activeProjectId} />
}

function GitHubIntegrationForProject({ projectId }: { projectId: string }) {
  const { canAccessManagement: canEdit, isAdmin } = usePermissions()
  const activeProject = useProjectStore((s) => s.activeProject)

  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [existing, setExisting] = useState<GitHubIntegrationRead | null>(null)
  const [form, setForm] = useState<GitHubIntegrationWrite>({
    enabled: true,
    repo_owner: '',
    repo_name: '',
    api_base_url: 'https://api.github.com',
    pr_comment_mode: 'failures_only',
    auth_kind: 'pat',
  })
  const [patDraft, setPatDraft] = useState<string>('')
  // W19 INT-06: bumped after the GitHub App callback records an installation, to re-read the row.
  const [reloadKey, setReloadKey] = useState(0)
  const [testing, setTesting] = useState(false)
  const [lastTest, setLastTest] = useState<GitHubConnectionTestResponse | null>(null)
  // Remove asks in the Repository card first (W27b).
  const [confirmingRemove, setConfirmingRemove] = useState(false)

  useEffect(() => {
    let cancelled = false
    async function load() {
      setLoading(true)
      setLoadError(null)
      try {
        const data = await githubIntegrationService.get(projectId)
        if (cancelled) return
        setExisting(data)
        setForm({
          enabled: data.enabled,
          repo_owner: data.repo_owner,
          repo_name: data.repo_name,
          api_base_url: data.api_base_url,
          pr_comment_mode: data.pr_comment_mode ?? 'failures_only',
          auth_kind: data.auth_kind ?? 'pat',
        })
      } catch (err: unknown) {
        if (cancelled) return
        const status = (err as { response?: { status?: number } })?.response?.status
        if (status === 404) {
          setExisting(null)
        } else {
          setLoadError(err)
          toast.error('Could not load GitHub integration')
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [projectId, reloadKey])

  useGitHubAppCallback(true, () => setReloadKey((k) => k + 1))

  if (loading) return <LoadingSpinner size="lg" />

  async function save() {
    try {
      const payload: GitHubIntegrationWrite = {
        ...form,
        pat: patDraft ? patDraft : undefined,
      }
      const saved = await githubIntegrationService.upsert(projectId, payload)
      setExisting(saved)
      setPatDraft('')
      toast.success('GitHub integration saved')
    } catch (err) {
      toast.error(`Failed to save: ${serverReason(err) ?? (err as Error).message}`)
    }
  }

  async function test() {
    if (testing) return
    setTesting(true)
    try {
      const result = await githubIntegrationService.test(projectId)
      setLastTest(result)
      if (result.success) toast.success('Connection OK')
      else toast.error(result.message)
    } catch (err) {
      toast.error(`Test failed: ${serverReason(err) ?? (err as Error).message}`)
    } finally {
      setTesting(false)
    }
  }

  async function remove() {
    try {
      await githubIntegrationService.remove(projectId)
      setExisting(null)
      setForm({
        enabled: true,
        repo_owner: '',
        repo_name: '',
        api_base_url: 'https://api.github.com',
        pr_comment_mode: 'failures_only',
      })
      setPatDraft('')
      setLastTest(null)
      toast.success('Integration removed')
    } catch (err) {
      toast.error(`Failed to remove: ${serverReason(err) ?? (err as Error).message}`)
    }
  }

  if (loadError) {
    return (
      <div className="space-y-4">
        <PageHeader compact helpTopic={HELP_TOPIC} title="GitHub Integration" subtitle={`Post check runs for ${activeProject?.name || 'this project'}`} />
        <DataUnavailable error={loadError} onRetry={() => setReloadKey((k) => k + 1)} testId="github-integration-unavailable" />
        {isAdmin && <GitHubAppAdminCard />}
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        helpTopic={HELP_TOPIC}
        title="GitHub Integration"
        subtitle={`Post check runs for ${activeProject?.name || 'this project'}`}
      />

      <section className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg-card)] p-4 space-y-3">
        <div className="flex items-center gap-2">
          <GitBranch className="h-4 w-4 text-[var(--color-accent)]" />
          <h3 className="text-sm font-semibold text-[var(--color-text)]">Repository</h3>
          {existing && (
            <span
              className={`ml-auto text-2xs px-2 py-0.5 rounded border ${
                existing.enabled
                  ? 'border-[var(--status-passed-bd)]/40 text-[var(--status-passed-ink)] bg-[var(--status-passed-bg)]/10'
                  : 'border-[var(--color-border)] text-[var(--color-text-muted)]'
              }`}
            >
              {existing.enabled ? 'ENABLED' : 'DISABLED'}
            </span>
          )}
        </div>

        {/* Two columns of fields (P5 item 4): owner | name always, the API
            URL | token pair from 1280 px, where each half is still wide
            enough for a GitHub Enterprise URL. `items-end` keeps the two
            inputs level when the token's longer label wraps. */}
        <div className="grid grid-cols-2 gap-3">
          <FieldText
            label="Owner / Organization"
            value={form.repo_owner}
            onChange={(v) => setForm({ ...form, repo_owner: v })}
            disabled={!canEdit}
            placeholder="acme-corp"
          />
          <FieldText
            label="Repository name"
            value={form.repo_name}
            onChange={(v) => setForm({ ...form, repo_name: v })}
            disabled={!canEdit}
            placeholder="webapp"
          />
        </div>

        <div data-github-connection="" className="grid grid-cols-1 items-end gap-3 xl:grid-cols-2">
          <FieldText
            label="API base URL"
            value={form.api_base_url}
            onChange={(v) => setForm({ ...form, api_base_url: v })}
            disabled={!canEdit}
            placeholder="https://api.github.com (or https://ghe.corp.com/api/v3)"
          />

          <FieldText
            label={`Personal Access Token${existing?.has_pat ? ' (leave empty to keep the stored token)' : ''}`}
            value={patDraft}
            onChange={setPatDraft}
            disabled={!canEdit}
            placeholder="ghp_..."
            type="password"
          />
        </div>

        <GitHubAuthMethod
          projectId={projectId}
          authKind={form.auth_kind ?? 'pat'}
          installationId={existing?.installation_id ?? null}
          hasPat={Boolean(existing?.has_pat)}
          canEdit={canEdit}
          canInstallApp={isAdmin}
          onChange={(kind) => setForm({ ...form, auth_kind: kind })}
        />

        <label className="text-xs flex items-center gap-2">
          <input
            type="checkbox"
            checked={form.enabled}
            disabled={!canEdit}
            onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
          />
          <span>Post a check run on every ingested test run</span>
        </label>

        <label className="text-xs block">
          <span className="text-[var(--color-text-muted)]">PR summary comment</span>
          <select
            value={form.pr_comment_mode}
            disabled={!canEdit}
            onChange={(e) =>
              setForm({ ...form, pr_comment_mode: e.target.value as PrCommentMode })
            }
            className="mt-1 w-full px-2 py-1.5 text-sm bg-[var(--color-bg-secondary)] border border-[var(--color-border)] rounded"
          >
            {PR_COMMENT_MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
          <span className="mt-1 block text-[var(--color-text-faint)]">
            When a run carries PR context (auto-detected in CI), TestLookup keeps
            one sticky comment on the PR summarizing newly-failed, known-flaky,
            and fixed tests. &quot;Failures only&quot; still updates an existing
            comment when the PR goes green.
          </span>
        </label>

        {lastTest && (
          <div
            className={`rounded-md border p-2 text-xs ${
              lastTest.success
                ? 'border-[var(--status-passed-bd)]/40 bg-[var(--status-passed-bg)]/10 text-[var(--status-passed-ink)]'
                : 'border-[var(--status-failed-bd)]/40 bg-[var(--status-failed-bg)]/10 text-[var(--status-failed-ink)]'
            }`}
          >
            {lastTest.success ? (
              <CheckCircle2 className="h-3.5 w-3.5 inline mr-1" />
            ) : (
              <XCircle className="h-3.5 w-3.5 inline mr-1" />
            )}
            {lastTest.message}
            {lastTest.repo_html_url && (
              <>
                {' · '}
                <a
                  href={lastTest.repo_html_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="underline"
                >
                  Open repo
                </a>
              </>
            )}
          </div>
        )}

        {existing?.last_error && (
          <div className="rounded-md border border-[var(--status-broken-bd)]/40 bg-[var(--status-broken-bg)]/10 p-2 text-xs text-[var(--status-broken-ink)]">
            <strong>Last error:</strong> {existing.last_error}
            {existing.last_error_at && (
              <span className="text-[var(--color-text-faint)] ml-1">
                ({formatCompactDateTime(existing.last_error_at)})
              </span>
            )}
          </div>
        )}

        {existing?.last_posted_at && (
          <div className="text-xs text-[var(--color-text-faint)]">
            Last posted: {formatCompactDateTime(existing.last_posted_at)}
          </div>
        )}

        {canEdit && (
          <div className="flex items-center gap-2 pt-1">
            <button
              type="button"
              onClick={save}
              className="btn-primary text-xs flex items-center gap-1.5"
            >
              <Save className="h-3 w-3" /> Save
            </button>
            <button
              type="button"
              onClick={test}
              disabled={testing}
              className="btn-secondary text-xs flex items-center gap-1.5"
            >
              <TestTube className="h-3 w-3" />
              {testing ? 'Testing…' : 'Test connection'}
            </button>
            {existing && (
              <button
                type="button"
                onClick={() => setConfirmingRemove(true)}
                className="ml-auto text-xs text-[var(--status-failed-ink)] hover:underline flex items-center gap-1"
              >
                <Trash2 className="h-3 w-3" /> Remove
              </button>
            )}
          </div>
        )}

        {canEdit && existing && confirmingRemove && (
          <InlineConfirm
            message="Delete GitHub integration for this project?"
            confirmLabel="Delete"
            tone="danger"
            onConfirm={() => { setConfirmingRemove(false); void remove() }}
            onCancel={() => setConfirmingRemove(false)}
          />
        )}
      </section>

      <section className="text-xs text-[var(--color-text-muted)] space-y-1">
        <p>
          <strong>How it works.</strong> On every ingested test run with a
          full 40-character commit SHA, TestLookup posts a check run to{' '}
          <code>POST /repos/&#123;owner&#125;/&#123;repo&#125;/check-runs</code>{' '}
          containing pass/fail counts, branch, build number, and a deep link
          to the Run Intelligence page.
        </p>
        <p>
          <strong>PR summary comment.</strong> When a run arrives with PR
          context (repo + PR number, auto-detected by the SDKs/CLI in CI) that
          matches this repository, TestLookup upserts a single sticky comment
          on the PR listing newly-failed tests vs the baseline run,
          known-flaky failures (from quarantine + the flaky coach), and tests
          fixed by the PR. Re-runs update the same comment.
        </p>
        <p>
          <strong>Offline mode:</strong> when <code>AI_OFFLINE_MODE=true</code>{' '}
          the integration is a silent no-op regardless of the feature flag.
        </p>
        <p>
          <strong>Feature flag:</strong> check runs and run summaries use{' '}
          <code>github_checks</code> in <em>Settings → Feature Flags</em>.
          Requires a Personal Access Token with <code>repo</code> scope (or{' '}
          <code>checks:write</code> on a fine-grained token).
        </p>
      </section>
      <PrDraftSettings key={existing?.updated_at ?? 'no-integration'} projectId={projectId} />
      {/* W19 INT-06: the deployment's GitHub App, administrators only. */}
      {isAdmin && <GitHubAppAdminCard />}
    </div>
  )
}

function FieldText({
  label,
  value,
  onChange,
  disabled,
  placeholder,
  type = 'text',
}: {
  label: string
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  placeholder?: string
  type?: 'text' | 'password'
}) {
  return (
    <label className="text-xs block">
      <span className="text-[var(--color-text-muted)]">{label}</span>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        placeholder={placeholder}
        className="mt-1 w-full px-2 py-1.5 text-sm bg-[var(--color-bg-secondary)] border border-[var(--color-border)] rounded"
      />
    </label>
  )
}
