import { Fragment, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { providerLabel, settingsPathFor } from '../settings/integrationHealthModel'
import PullRequestReview from './PullRequestReview'
import PullRequestMeasures from './PullRequestMeasures'
import { reviewUrl } from './prReviewUrl'
import useSWR, { useSWRConfig } from 'swr'
import Pagination from '@/components/ui/Pagination'
import { Table, Th, Td, Tr } from '@/components/ui/Table'
import { usePermissions } from '@/hooks/usePermissions'
import { useProjectStore } from '@/store/projectStore'
import { pageSize, pullRequests, type Authorship, type PullRequestDetail, type PullRequest, type PullRequestCaseLink } from '@/services/pullRequests'
import { formatCompactDateTime, shortAgo } from '@/utils/formatters'

function CaseLink({ item }: { item: PullRequestCaseLink }) {
  return <Link className="underline" to={`/test-management?case=${encodeURIComponent(item.id)}`}>{item.title}</Link>
}

const statusNames: Record<string, string> = {
  received: 'Received', fetching: 'Reading files', ready: 'Ready', generating: 'Generating',
  drafted: 'Drafted', no_tests: 'No tests', failed: 'Failed', skipped: 'Skipped', superseded: 'Superseded',
}

const reasonNames: Record<string, string> = {
  draft: 'Waiting for the author to mark this PR ready.', closed: 'This PR is closed.',
  merged: 'This PR has merged.', 'Excluded bot': 'The author is excluded by this project’s bot settings.',
}

function Status({ state, reason, lab }: { state: string; reason: string | null; lab?: boolean }) {
  const hint = reason && (reasonNames[reason] ?? reason)
  return <>
    <span className="font-medium">{statusNames[state] ?? state}</span>
    {reason && <p className="text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">{lab ? hint?.replace('this PR', 'this merge request').replace('This PR', 'This merge request') : hint}</p>}
  </>
}

function Pager({ name, offset, more, move }: {
  name: string; offset: number; more: boolean; move: (offset: number) => void
}) {
  if (!more && !offset) return null
  return (
    <div className="mt-2 flex gap-1">
      <button className="btn-ghost" type="button" disabled={!offset}
        onClick={() => move(offset - pageSize)}>Previous {name}</button>
      <button className="btn-ghost" type="button" disabled={!more}
        onClick={() => move(offset + pageSize)}>Next {name}</button>
    </div>
  )
}

const authorLabels = { agent: 'Agent', person: 'Person', unknown: 'Unknown' }

function AuthorshipEditor({ projectId, pr, refresh }: {
  projectId: string; pr: PullRequestDetail; refresh: () => void
}) {
  const [label, setLabel] = useState(pr.authorship ?? 'unknown')
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState(false)
  async function save() {
    if (saving || !pr.can_correct || !pr.authorship || !pr.authorship_reason) return
    setSaving(true)
    setFailed(false)
    try {
      await pullRequests.correct(projectId, pr.id, {
        head: pr.head_sha, previous: pr.authorship, previous_reason: pr.authorship_reason, label,
      })
      refresh()
    } catch {
      setFailed(true)
    } finally {
      setSaving(false)
    }
  }
  return <div className="flex flex-wrap items-center gap-2">
    <p><strong>{authorLabels[pr.authorship ?? 'unknown']}</strong> · {pr.authorship_description ?? 'Insufficient author information'}. Authorship is a hint.</p>
    {pr.can_correct && <>
      <select className="input w-auto" aria-label="Correct authorship" value={label}
        disabled={saving} onChange={e => setLabel(e.target.value as Authorship)}>
        {Object.entries(authorLabels).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </select>
      <button type="button" className="btn-secondary btn-sm" disabled={saving || label === pr.authorship}
        onClick={() => void save()}>{saving ? 'Saving…' : 'Save label'}</button>
    </>}
    {failed && <p role="alert">Could not save this label. Refresh and check the current pull request.</p>}
  </div>
}

function Detail({ projectId, item, refresh }: { projectId: string; item: PullRequest; refresh: () => void }) {
  const { mutate: revalidate } = useSWRConfig()
  const [snapshotOffset, setSnapshotOffset] = useState(0)
  const [runOffset, setRunOffset] = useState(0)
  const [sending, setSending] = useState(false)
  const [attempt, setAttempt] = useState<number | null>(null)
  const [failed, setFailed] = useState(false)
  const { data, error, mutate } = useSWR(
    ['project-pr-detail', projectId, item.id, snapshotOffset, runOffset],
    () => pullRequests.detail(projectId, item.id, snapshotOffset, runOffset),
  )
  if (error) return <p role="alert">Could not load pull request details. <button type="button" className="btn-ghost" onClick={() => void mutate()}>Retry</button></p>
  if (!data) return <p role="status">Loading pull request details…</p>
  const lab = data.provider === 'gitlab'
  const reported = data.provider === 'ci'
  const retry = !reported && data.state === 'open' ? data.retry : null
  async function generate() {
    if (!retry || sending) return
    setSending(true)
    setFailed(false)
    setAttempt(null)
    try {
      const result = await pullRequests.generate(projectId, item.id, retry)
      setAttempt(result.attempt)
    } catch {
      setFailed(true)
    } finally {
      refresh()
      await mutate()
      setSending(false)
    }
  }
  return (
    <section aria-label={`Details for ${lab ? 'merge request !' : 'pull request #'}${data.number}`} className="space-y-3 text-sm [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-3">
        <AuthorshipEditor key={[data.id, data.head_sha, data.authorship, data.authorship_reason].join('/')}
          pr={data} projectId={projectId} refresh={() => {
            refresh()
            void revalidate(key => Array.isArray(key) && key[1] === projectId &&
              (key[0] === 'pr-measures' || (key[0] === 'project-pr-detail' && key[2] === item.id)))
          }} />
        {reported ? <span>Reported by the build. The Git host has not verified this change.</span> :
        <a className="text-[var(--color-accent-ink)] underline" href={data.url} target="_blank" rel="noopener noreferrer">
          Open {lab ? '!' : '#'}{data.number} on {providerLabel(data.provider || 'github')}
        </a>}
        <span>Base branch <code>{data.base_branch}</code></span>
        <span>Head <code>{data.head_sha.slice(0, 12)}</code></span>
        {(retry || ['failed', 'skipped'].includes(data.snapshot_state)) && (
          <div className="flex items-center gap-2">
            <button type="button" className="btn-secondary btn-sm" disabled={!retry || sending}
              onClick={() => void generate()}>{sending ? 'Queuing…' : 'Generate again'}</button>
            {!retry && <span className="text-xs">Draft generation is unavailable.</span>}
          </div>
        )}
        {attempt && <span role="status">Attempt {attempt} queued.</span>}
        {failed && <span role="alert">Could not confirm generation. Check the latest attempt before retrying.</span>}
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <h4 className="font-semibold">Commit history</h4>
          <ul className="mt-1 space-y-2">
            {data.snapshots.map((s) => (
              <li key={s.id}>
                <code>{s.head_sha.slice(0, 12)}</code> · <Status lab={lab} state={s.state} reason={s.reason} />
                <p className="text-xs text-[var(--color-text-muted)]">
                  Attempt {s.attempt} · {formatCompactDateTime(s.created_at)}{!reported && s.is_fork && ' · Fork'}
                </p>
                {s.latest_batch_id && (
                  <Link className="text-[var(--color-accent-ink)] underline" to={reviewUrl(s.latest_batch_id)}>
                    Review attempt {s.latest_batch_attempt}
                  </Link>
                )}
                {!!s.duplicate_count && (
                  <div className="mt-1">
                    <p>{s.duplicate_count} {s.duplicate_count === 1 ? 'duplicate' : 'duplicates'} left out</p>
                    {s.duplicates?.length ? (
                      <ul className="ml-4 list-disc">
                        {s.duplicates.map((item) => <li key={item.id}><CaseLink item={item} /></li>)}
                      </ul>
                    ) : <p>Matching cases are no longer available.</p>}
                  </div>
                )}
                {s.similar_cases?.map(({ draft, existing }) => (
                  <p key={draft.id} className="mt-1">
                    <CaseLink item={draft} /> · Similar case exists · <CaseLink item={existing} />
                  </p>
                ))}
              </li>
            ))}
          </ul>
          <Pager name="commits" offset={snapshotOffset} more={data.more_snapshots} move={setSnapshotOffset} />
        </div>
        <div>
          <h4 className="font-semibold">Test runs</h4>
          {!data.runs.length && <p>No matching runs on this page.</p>}
          <ul className="mt-1 space-y-2">
            {data.runs.map((run) => (
              <li key={run.id}>
                <Link className="underline" to={`/runs/${run.id}`}>Build {run.build_number}</Link>
                {' · '}{run.status}{run.commit_hash && <> · <code>{run.commit_hash.slice(0, 12)}</code></>}
              </li>
            ))}
          </ul>
          <Pager name="runs" offset={runOffset} more={data.more_runs} move={setRunOffset} />
        </div>
      </div>
    </section>
  )
}

export default function PullRequestsTab({ projectId }: { projectId: string | null }) {
  const [params, setParams] = useSearchParams()
  const batch = params.get('prBatch')
  const linked = params.get('project')
  const projects = useProjectStore(s => s.projects)
  const setActiveProject = useProjectStore(s => s.setActiveProject)
  const target = linked && projects?.find(p => p.id === linked)
  useEffect(() => {
    if (!linked) return
    if (linked !== projectId) {
      if (target) setActiveProject(target)
      return
    }
    const next = new URLSearchParams(params)
    next.delete('project')
    setParams(next, { replace: true })
  }, [linked, projectId, target, setActiveProject, params, setParams])
  // Never resolve a shared-repository link using a different project's active selection.
  if (linked && linked !== projectId) {
    return !target && projects?.length
      ? <p role="alert">The linked project is unavailable. <Link className="underline" to="/test-management?tab=pull-requests">View pull requests</Link></p>
      : <p role="status">Opening the linked project…</p>
  }
  if (!projectId) return <p className="card p-4 text-sm">Choose a project to view its pull requests.</p>
  if (batch) return <PullRequestReview key={projectId + batch} projectId={projectId} batchId={batch} />
  const number = params.get('prNumber') ?? ''
  const initialQuery = /^[1-9]\d{0,18}$/.test(number) ? number : ''
  return <ProjectRequests key={projectId + initialQuery} projectId={projectId} initialQuery={initialQuery} />
}

function ProjectRequests({ projectId, initialQuery }: { projectId: string; initialQuery: string }) {
  const { canViewSettings } = usePermissions()
  const [showMeasures, setShowMeasures] = useState(false)
  const [search, setSearch] = useState(initialQuery)
  const [query, setQuery] = useState(initialQuery)
  const [state, setState] = useState('')
  const [authorship, setAuthorship] = useState('')
  const [status, setStatus] = useState('')
  const [expanded, setExpanded] = useState<string | null>(null)
  const [page, setPage] = useState(1)
  const { data, error, mutate, isValidating } = useSWR(
    ['project-pull-requests', projectId, query, state, status, page, authorship],
    () => pullRequests.list(projectId, query, state, status, page, authorship),
    { keepPreviousData: false },
  )

  const host = data?.git_provider || 'github'
  const lab = host === 'gitlab'
  const name = lab ? 'merge request' : 'pull request'
  const stateLabel = lab ? 'MR state' : 'PR state'
  function goTo(next: number) {
    setExpanded(null)
    setPage(next)
  }
  function clearFilters() {
    goTo(1)
    setSearch('')
    setQuery('')
    setState('')
    setStatus('')
    setAuthorship('')
  }
  return (
    <section aria-label={lab ? 'Merge requests' : 'Pull requests'} className="space-y-3 text-sm">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => {
        e.preventDefault()
        goTo(1)
        setQuery(search.trim())
      }}>
        <label className="min-w-0 flex-1 text-xs">Find a {name}
          <input type="search" className="input mt-1 w-full" maxLength={150} placeholder="Number, title, author or repository"
            value={search} onChange={(e) => setSearch(e.target.value)} />
        </label>
        <button type="submit" className="btn-secondary">Search</button>
        <label className="text-xs">{stateLabel}
          <select className="input mt-1 block" value={state} onChange={(e) => { goTo(1); setState(e.target.value) }}>
            <option value="">All states</option>
            <option value="open">Open</option>
            <option value="draft">Draft</option>
            <option value="merged">Merged</option>
            <option value="closed">Closed</option>
          </select>
        </label>
        <label className="text-xs">Authorship
          <select className="input mt-1 block" value={authorship} onChange={e => { goTo(1); setAuthorship(e.target.value) }}>
            <option value="">All authors</option>
            {Object.entries(authorLabels).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select>
        </label>
        <label className="text-xs">Drafting status
          <select className="input mt-1 block" value={status} onChange={(e) => { goTo(1); setStatus(e.target.value) }}>
            <option value="">All statuses</option>
            {Object.entries(statusNames).filter(([value]) => value !== 'superseded').map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
        </label>
        {(search || query || state || status || authorship) && <button type="button" className="btn-ghost" onClick={clearFilters}>Clear filters</button>}
        {canViewSettings && <button type="button" className="btn-ghost" aria-expanded={showMeasures}
          onClick={() => setShowMeasures(open => !open)}>Review measures</button>}
        <button type="button" className="btn-ghost" disabled={isValidating}
          onClick={() => { setExpanded(null); void mutate() }}>Refresh</button>
      </form>
      {showMeasures && canViewSettings && <PullRequestMeasures projectId={projectId} settings={settingsPathFor(host) ?? '/settings/integrations'} />}
      {error ? (
        <p role="alert">Could not load pull requests. <button className="btn-ghost" type="button" onClick={() => void mutate()}>Retry</button></p>
      ) : !data ? (
        <p role="status">Loading pull requests…</p>
      ) : !data.items.length ? (
        <div className="card space-y-2 p-4">
          {page > 1 ? (
            <button type="button" className="btn-ghost" onClick={() => goTo(1)}>Return to the first page</button>
          ) : query || state || status || authorship ? (
            <p>No {name}s match these filters.</p>
          ) : (
            <>
              <h3 className="font-semibold">No {name}s yet</h3>
              <p>Connect a repository in Admin → Integrations → {providerLabel(host)} and enable {lab ? 'MR' : 'PR'} drafting for this project.
                A QA lead or administrator can set it up. {lab ? 'Merge requests' : 'Pull requests'} appear after a successful poll or webhook refresh.</p>
              {canViewSettings && <Link to={settingsPathFor(host) ?? '/settings/integrations'} className="underline">Open {providerLabel(host)} settings</Link>}
              <p>For isolated installations, report a snapshot from CI with <code>testlookup upload change</code>.</p>
            </>
          )}
        </div>
      ) : (
        <div className="card overflow-x-auto">
          <Table density="dense" aria-label={`Project ${name}s`}>
            <thead>
              <Tr><Th>{lab ? 'Merge request' : 'Pull request'}</Th><Th>Author</Th><Th>{stateLabel}</Th><Th>Drafting</Th><Th numeric>Drafts</Th><Th>First seen</Th></Tr>
            </thead>
            <tbody>
              {data.items.map((pr) => {
                const open = expanded === pr.id
                return (
                  <Fragment key={pr.id}>
                    <Tr selected={open}>
                      <Td className="max-w-sm whitespace-normal [overflow-wrap:anywhere]">
                        <button className="text-left font-medium underline" type="button" aria-expanded={open}
                          onClick={() => setExpanded(open ? null : pr.id)}>{pr.provider === 'gitlab' ? '!' : '#'}{pr.number} {pr.title}</button>
                        <p className="text-xs text-[var(--color-text-muted)]">{pr.repository}</p>
                        {pr.provider === 'ci' && <span className="text-xs">Build report · Unverified</span>}
                      </Td>
                      <Td className="max-w-40 whitespace-normal [overflow-wrap:anywhere]">{pr.author_login ?? '—'}
                        <span className="block text-xs text-[var(--color-text-muted)]" title={pr.authorship_description}>{authorLabels[pr.authorship ?? 'unknown']}</span>
                      </Td>
                      <Td className="capitalize">{pr.state}</Td>
                      <Td className="max-w-56 whitespace-normal"><Status lab={pr.provider === 'gitlab'} state={pr.snapshot_state} reason={pr.reason} /></Td>
                      <Td numeric>{pr.draft_count}</Td>
                      <Td><time dateTime={pr.created_at} title={formatCompactDateTime(pr.created_at)}>{shortAgo(pr.created_at)}</time></Td>
                    </Tr>
                    {open && (
                      <Tr>
                        <Td colSpan={6} className="whitespace-normal">
                          <Detail projectId={projectId} item={pr} refresh={() => void mutate()} />
                        </Td>
                      </Tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </Table>
          <Pagination page={page} pages={Math.ceil(data.total / pageSize)} total={data.total} onChange={goTo} />
        </div>
      )}
    </section>
  )
}
