import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useLocation } from 'react-router-dom'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { useProjectStore, ALL_PROJECTS_ID } from '@/store/projectStore'
import { bitbucketService as service, type Connection, type Edition } from '@/services/bitbucketService'
import { serverReason } from '@/services/apiErrors'
import PrDraftSettings from './PrDraftSettings'
import { providerLabel } from './integrationHealthModel'

const CLOUD = 'https://api.bitbucket.org'
const input = 'input mt-1 block w-full text-sm'

export default function BitbucketSettings() {
  const { hash } = useLocation()
  return <BitbucketPanel key={hash} hash={hash} />
}

function BitbucketPanel({ hash }: { hash: string }) {
  const project = useProjectStore(s => s.activeProjectId)
  const name = useProjectStore(s => s.activeProject?.name)
  const section = useRef<HTMLDetailsElement>(null)
  const [edition, setEdition] = useState<Edition>(hash === '#bitbucket_cloud' ? 'bitbucket_cloud' : 'bitbucket_dc')
  const [open, setOpen] = useState(hash === '#bitbucket_cloud' || hash === '#bitbucket_dc')

  useEffect(() => {
    if (hash === '#bitbucket_cloud' || hash === '#bitbucket_dc') {
      section.current?.scrollIntoView?.({ block: 'start' })
    }
  }, [hash])

  return <details ref={section} open={open} onToggle={event => setOpen(event.currentTarget.open)}
    className="card mt-4 space-y-3 p-4 text-sm">
    <summary className="cursor-pointer font-semibold">Bitbucket pull request drafts</summary>
    {open && (!project || project === ALL_PROJECTS_ID
      ? <p>Select a project to manage its repository.</p>
      : <>
        <p className="break-words">Project · {name || project}</p>
        <label className="block max-w-md">Bitbucket edition
          <select className={input} value={edition}
            onChange={e => setEdition(e.target.value === 'bitbucket_cloud' ? 'bitbucket_cloud' : 'bitbucket_dc')}>
            <option value="bitbucket_dc">Data Center (Stash)</option>
            <option value="bitbucket_cloud">Cloud</option>
          </select>
        </label>
        <ConnectionForm key={project + edition} project={project} edition={edition} />
      </>)}
  </details>
}

function ConnectionForm({ project, edition }: { project: string; edition: Edition }) {
  const cloud = edition === 'bitbucket_cloud'
  const [row, setRow] = useState<Connection | null>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [retry, setRetry] = useState(0)
  const token = useRef<HTMLInputElement>(null)
  useEffect(() => {
    let cancelled = false
    service.get(project, edition).then(
      data => { if (!cancelled) setRow(data) },
      () => { if (!cancelled) setError('Could not read this connection. Check your project role.') },
    )
    return () => { cancelled = true }
  }, [project, edition, retry])

  if (row === undefined) return error
    ? <p role="alert">{error} <button type="button" className="btn-ghost"
        onClick={() => { setError(''); setRetry(retry + 1) }}>Retry</button></p>
    : <p role="status">Loading connection…</p>

  async function change(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    setNotice('')
    setConfirm(false)
    try {
      if (event) {
        const fields = new FormData(event.currentTarget)
        const value = token.current?.value ?? ''
        if (token.current) token.current.value = ''
        const saved = await service.save(project, edition, {
          expected_id: row?.id ?? null,
          api_base: cloud ? CLOUD : String(fields.get('base')).trim(),
          repository: String(fields.get('repository')).trim(),
          comment_author: String(fields.get('author')).trim() || null,
          token: value,
        })
        setRow(saved)
        setNotice('Connection saved. Review the draft settings and create a new webhook secret.')
      } else if (row) {
        await service.disconnect(project, edition, row.id)
        setRow(null)
        setNotice('Connection removed.')
      }
    } catch (reason) {
      setError(serverReason(reason) ?? 'Could not change this connection. Reload and try again.')
    } finally {
      setBusy(false)
    }
  }

  return <>
    <form key={row?.id ?? 'new'} onSubmit={event => void change(event)} className="space-y-3">
      <p className="text-xs">Preview · Verify {providerLabel(edition)} compatibility in a test repository before use.
        Saving stores the credential. The first successful poll confirms read access.</p>
      {row && <p>Switch off drafting before changing the connection. Saving invalidates the old webhook secret.</p>}
      <fieldset disabled={busy || confirm} className="grid gap-3 sm:grid-cols-2">
        <label>HTTPS base URL
          <input className={input} name="base" type="url" required readOnly={cloud}
            defaultValue={cloud ? CLOUD : row?.api_base} placeholder="https://stash.example.org" />
        </label>
        <label>{cloud ? 'Workspace and repository' : 'Project key and repository'}
          <input className={input} name="repository" required defaultValue={row?.repository} placeholder="acme/demo" />
        </label>
        <label>{cloud ? 'Repository access token' : 'Personal access token'}
          <input ref={token} type="password" autoComplete="new-password" required className={input}
            placeholder={row ? 'Enter a new token to replace this connection' : undefined} />
        </label>
        <label>{cloud ? 'Service user UUID in braces' : 'Numeric service user ID'}
          <input className={input} name="author" defaultValue={row?.comment_author ?? ''} />
          <span className="text-xs">Required for comments only. Use the dedicated account that owns the token.</span>
        </label>
        <div className="flex flex-wrap gap-2">
          <button type="submit" className="btn-primary">Save Bitbucket connection</button>
          {row && <button type="button" className="btn-secondary" onClick={() => setConfirm(true)}>Disconnect</button>}
        </div>
      </fieldset>
    </form>
    {confirm && <InlineConfirm message="Remove this credential and its webhook secret?"
      tone="danger" confirmLabel="Remove connection" onConfirm={() => void change()} onCancel={() => setConfirm(false)} />}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {row && <PrDraftSettings key={`draft-${row.id}`} projectId={project} host={edition} />}
  </>
}
