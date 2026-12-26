import { useEffect, useState } from 'react'
import { providerLabel } from './integrationHealthModel'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { serverReason } from '@/services/apiErrors'
import { prDraftSettingsService as service, type DraftSettings, type GitProvider } from '@/services/prDraftSettingsService'

const input = 'input mt-1 w-full text-sm'
const button = 'btn-ghost text-xs'
const lines = (value: string) => value.split('\n').map((item) => item.trim()).filter(Boolean)

export default function PrDraftSettings({ projectId, host = 'github' }: { projectId: string; host?: GitProvider }) {
  const merge = host === 'gitlab'
  const request = merge ? 'merge request' : 'pull request'
  const [settings, setSettings] = useState<DraftSettings | null>(null)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let cancelled = false
    service.get(projectId, host).then(
      (data) => { if (!cancelled) setSettings(data) },
      () => { if (!cancelled) setFailed(true) },
    )
    return () => { cancelled = true }
  }, [projectId, host, retry])

  return (
    <section aria-label={merge ? 'Merge request drafting' : 'Pull request drafting'} className="card space-y-3 p-4 text-sm">
      <h3 className="font-semibold">Draft tests from {request}s</h3>
      {failed ? (
        <div role="alert">
          Could not load {request} settings.{' '}
          <button type="button" className={button} onClick={() => { setFailed(false); setRetry(retry + 1) }}>Retry</button>
        </div>
      ) : settings ? (
        <DraftForm projectId={projectId} initial={settings} />
      ) : <p role="status">Loading {request} settings…</p>}
    </section>
  )
}

function DraftForm({ projectId, initial }: { projectId: string; initial: DraftSettings }) {
  const [config, setConfig] = useState(initial)
  const [paths, setPaths] = useState(initial.excluded_paths.join('\n'))
  const [agents, setAgents] = useState((initial.agent_accounts ?? []).join('\n'))
  const [bots, setBots] = useState(initial.excluded_bots.join('\n'))
  const [count, setCount] = useState(String(initial.max_cases))
  const [limit, setLimit] = useState(String(initial.acceptance_limit ?? 50))
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [confirming, setConfirming] = useState(false)
  const [secret, setSecret] = useState('')
  const [legacy, setLegacy] = useState(!!initial.legacy_webhook)
  const lab = config.git_provider === 'gitlab'
  const edition = config.git_provider ?? 'github'
  const bitbucket = edition.startsWith('bitbucket_')
  const host = providerLabel(edition)
  const request = lab ? 'merge request' : 'pull request'
  const editable = config.can_edit && !config.active_elsewhere
  const { target } = config
  const invalidCount = !/^[1-8]$/.test(count)
  const invalidLimit = !/^(100|[1-9]?\d)$/.test(limit)
  const invalid = invalidCount || invalidLimit
  const webhook = new URL(config.webhook_path, window.location.origin).href

  async function run(action: 'save' | 'rotate' | 'test') {
    if (busy || !editable) return
    setBusy(true)
    setConfirming(false)
    setError('')
    setNotice('')
    try {
      if (action === 'save') {
        const saved = await service.update(projectId, {
          ...(edition === 'github' ? {} : { git_provider: edition }),
          target, enabled: config.enabled, max_cases: Number(count),
          acceptance_limit: Number(limit),
          excluded_paths: lines(paths), excluded_bots: lines(bots), agent_accounts: lines(agents),
          comment_enabled: config.comment_enabled,
        })
        setConfig(saved)
        setLimit(String(saved.acceptance_limit))
        setPaths(saved.excluded_paths.join('\n'))
        setAgents((saved.agent_accounts ?? []).join('\n'))
        setBots(saved.excluded_bots.join('\n'))
        setNotice(lab ? 'Merge request settings saved.' : 'Pull request settings saved.')
      } else if (target && action === 'rotate') {
        setSecret('')
        const result = edition !== 'github' ? await service.rotate(projectId, target, edition, lab && legacy) : await service.rotate(projectId, target)
        setSecret(result.secret)
        setConfig({ ...config, webhook_configured: true, legacy_webhook: lab && legacy })
      } else if (target) {
        const result = edition !== 'github' ? await service.test(projectId, target, edition) : await service.test(projectId, target)
        if (result.success) setNotice(result.message)
        else setError(result.message)
      }
    } catch (err) {
      setError(serverReason(err) ?? `Could not update ${request} settings. Reload and try again.`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-3">
      <div className="space-y-1">
        <label className="flex items-center gap-2 font-medium">
          <input type="checkbox" checked={config.enabled} disabled={busy || !editable || !target}
            onChange={(event) => setConfig({ ...config, enabled: event.target.checked })} />
          Enable drafts{config.repository ? ` for ${config.repository}` : ''}
        </label>
        <p className="text-xs text-[var(--color-text-muted)]">
          {config.model && config.provider
            ? `Drafting sends ${lab ? 'merge request' : 'PR'} text and selected source code to ${config.provider} / ${config.model}.`
            : 'No model selected.'} Each draft needs human review.
        </p>
        {config.model_warning && <p className="text-xs">This model has not been approved for {lab ? 'merge request' : 'PR'} draft quality. The proposed reference model is gpt-6.3-astra.</p>}
      </div>
      {config.blockers.length > 0 && (
        <div className="rounded-md border border-[var(--color-border)] p-3 text-xs">
          <p className="font-semibold">Drafting is blocked</p>
          <ul className="mt-1 list-disc space-y-1 pl-5">{config.blockers.map((reason) => <li key={reason}>{reason}</li>)}</ul>
        </div>
      )}
      {!config.can_edit && <p className="text-xs">A QA lead or administrator can change these settings.</p>}
      <fieldset disabled={busy || !editable} className="space-y-3">
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <label className="text-xs">Excluded paths, one pattern per line
            <textarea className={input} rows={3} placeholder="vendor/*" value={paths} onChange={(e) => setPaths(e.target.value)} />
          </label>
          <label className="text-xs">Agent accounts, one login per line
            <textarea className={input} rows={3} value={agents} onChange={e => setAgents(e.target.value)} />
            These logins get an Agent label. Only excluded bots skip drafting.
          </label>
          <label className="text-xs">Excluded bot logins, one per line
            <textarea className={input} rows={3} value={bots} onChange={(e) => setBots(e.target.value)} />
          </label>
        </div>
        <div className="flex flex-wrap items-end gap-4">
          <label className="text-xs">Maximum drafts per attempt
            <input className="input mt-1 block w-20" type="number" min={1} max={8} value={count}
              aria-invalid={invalidCount} onChange={(e) => setCount(e.target.value)} />
          </label>
          <label className="text-xs">Warn below acceptance (%)
            <input className="input mt-1 block w-20" type="number" min={0} max={100} value={limit}
              aria-invalid={invalidLimit} onChange={(e) => setLimit(e.target.value)} />
          </label>
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={config.comment_enabled}
              onChange={(e) => setConfig({ ...config, comment_enabled: e.target.checked })} />
            {lab ? 'Update one merge request note for this project' : 'Update one PR comment for this project'}
          </label>
          {config.can_edit && <button type="button" className="btn-primary text-xs" disabled={invalid}
            onClick={() => void run('save')}>Save draft settings</button>}
        </div>
        {config.comment_enabled && (
          <p className="text-xs text-[var(--color-text-muted)]">
            The {lab ? 'note' : 'comment'} shows counts and a TestLookup link. Set PUBLIC_BASE_URL and allow the {host}
            {' '}integration to write {lab ? 'merge request notes' : 'PR comments'}. Drafting continues if {host} refuses the update.
            {' '}Offline mode always blocks these updates.
          </p>
        )}
        {invalidCount && <p role="alert">Choose a whole number from 1 to 8.</p>}
        {invalidLimit && <p role="alert">Choose a whole percentage from 0 to 100.</p>}
      </fieldset>
      {!bitbucket && <details className="space-y-2 text-xs">
        <summary className="cursor-pointer font-semibold">Generated pytest checks</summary>
        <p>Provisional limits · 3 isolated runs, 2 shuffled suite runs and up to 4 changed-line faults per {lab ? 'merge request' : 'pull request'}.</p>
        <p>A test must build, run consistently and catch at least one fault the existing suite misses.
          An unavailable check prevents acceptance. A failed proposal can receive one automatic correction before review.</p>
      </details>}
      {target && (
        <div className="space-y-2 border-t border-[var(--color-border)] pt-3 text-xs">
          <p className="font-semibold">{host} webhook</p>
          <p>Use this URL for {request} events with a JSON payload.</p>
          <code className="block break-all">{webhook}</code>
          <p>{config.auth_kind === 'app'
            ? 'An administrator manages the shared signing secret in GitHub App settings.'
            : 'Use a separate signing secret for this project in the repository webhook settings.'}
            {' '}{config.webhook_configured ? 'Secret configured.' : 'No signing secret configured.'}
          </p>
          {bitbucket && <p>Enable HMAC-SHA256 signatures in X-Hub-Signature. Unsigned deliveries are refused.</p>}
          {lab && <p>{config.legacy_webhook ? 'A legacy secret token is active.' : 'Use a signing token for signed events.'}</p>}
          {editable && lab && (
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={legacy} disabled={busy || confirming}
                onChange={e => setLegacy(e.target.checked)} />
              Create a plain secret token for older GitLab versions without signing support
            </label>
          )}
          {editable && (
            <div className="flex flex-wrap gap-2">
              {config.auth_kind === 'pat' && !confirming && (
                <button type="button" className={button} disabled={busy}
                  onClick={() => config.webhook_configured ? setConfirming(true) : void run('rotate')}>
                  {config.webhook_configured ? 'Rotate webhook secret' : 'Create webhook secret'}
                </button>
              )}
              <button type="button" className={button} disabled={busy || !config.webhook_configured}
                onClick={() => void run('test')}>{bitbucket ? 'Check signature locally' : 'Send test event'}</button>
            </div>
          )}
          {confirming && <InlineConfirm message={`Replace this signing secret? ${host} deliveries will fail until you update the webhook.}`}
            confirmLabel="Replace secret" tone="danger" onConfirm={() => void run('rotate')} onCancel={() => setConfirming(false)} />}
          {secret && (
            <div className="space-y-1">
              <p>Copy this secret now. You cannot view it again after closing.</p>
              <code className="block break-all">{secret}</code>
              <button className={button} type="button" onClick={() => setSecret('')}>Hide secret</button>
            </div>
          )}
          <p className="text-[var(--color-text-muted)]">The test checks {config.legacy_webhook ? 'the token' : 'a signed event'} locally. Verify delivery in {host} after setup.</p>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
    </div>
  )
}
