import { useState, type ReactNode } from 'react'
import { providerLabel } from '../settings/integrationHealthModel'
import { Link } from 'react-router-dom'
import { ArrowLeft, ArrowRight, ExternalLink, GitPullRequest } from 'lucide-react'
import useSWR from 'swr'
import GeneratedCaseContent from '@/components/rag/GeneratedCaseContent'
import { pullRequests, type ChangeEvidence, type PullRequestPreview, type ReviewedDraft } from '@/services/pullRequests'
import { formatCompactDateTime } from '@/utils/formatters'
import { listUrl, reviewUrl } from './prReviewUrl'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import GeneratedTestFiles from './GeneratedTestFiles'
import PullRequestDecisions from './PullRequestDecisions'

const omittedPageSize = 25
const textMuted = 'text-xs text-[var(--color-text-muted)]'
const link = 'inline-flex items-center gap-1 text-[var(--color-accent-ink)] hover:underline'
const dispositions = {
  pending: 'Awaiting decision', accepted: 'Accepted', rejected: 'Rejected',
  retired: 'Retired', in_lifecycle: 'In case review',
}
const kinds: Record<string, string> = {
  title: 'PR title', description: 'PR description', ticket: 'Ticket', requirement: 'Requirement',
  knowledge: 'Document', added: 'Added lines', removed: 'Removed lines', function: 'Function',
  test: 'Test', case: 'Existing case',
}

function EvidencePanel({ rows, lab, host }: { host: string; rows: ChangeEvidence[]; lab: boolean }) {
  const [activeId, setActiveId] = useState<string | null>(null)
  const selected = rows.find(e => e.id === activeId) ?? rows[0]
  return <section aria-label="Change evidence" className="min-w-0 space-y-3">
    <h4 className="font-semibold">Change evidence <span className={textMuted}>({rows.length})</span></h4>
    {!selected ? <p>No verified excerpts remain for this draft.</p> : <>
      <div className="flex flex-wrap gap-1.5">
        {rows.map((e, idx) => (
          <button key={e.id} type="button" aria-pressed={selected.id === e.id}
            className="rounded-md border border-[var(--color-border)] px-2.5 py-1 text-xs aria-pressed:border-[var(--color-primary)] aria-pressed:bg-[var(--color-bg-secondary)] aria-pressed:font-semibold"
            onClick={() => setActiveId(e.id)}>
            {idx + 1} · {lab ? (kinds[e.kind] ?? e.kind).replace('PR ', 'MR ') : kinds[e.kind] ?? e.kind}
          </button>
        ))}
      </div>
      <div className="overflow-hidden rounded-lg border border-[var(--color-border)]">
        <div className="space-y-1 border-b border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-2">
          <p className="text-xs font-medium">{selected.source}</p>
          <p className={textMuted}>
            {selected.scope === 'case' ? 'Case' : 'Behaviour'} · {selected.side === 'base' ? 'Before' : selected.side === 'head' ? 'After' : 'Source text'}
            {' · '}{selected.first_line === selected.last_line ? `Line ${selected.first_line}` : `Lines ${selected.first_line}–${selected.last_line}`}
          </p>
        </div>
        <div className="max-h-80 overflow-y-auto py-2 font-mono text-xs leading-5">
          {selected.excerpt.split('\n').map((line, i) => (
            <div key={i} className="flex items-start gap-3 px-3">
              <span aria-hidden="true" className="select-none tabular-nums text-[var(--color-text-muted)]">{i + selected.first_line}</span>
              <code className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{line}</code>
            </div>
          ))}
        </div>
      </div>
      {selected.url && <a href={selected.url} target="_blank" rel="noopener noreferrer" className={link}>
        View {selected.commit_sha.slice(0, 12)} on {host} <ExternalLink size={13} />
      </a>}
    </>}
  </section>
}

function Draft({ draft, older, children, lab, host }: { host: string; lab: boolean; draft: ReviewedDraft; older: boolean; children: ReactNode }) {
  return <div className="grid gap-5 md:grid-cols-2">
    <article className="min-w-0 space-y-3" aria-label="Generated case">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <strong>{dispositions[draft.disposition]}</strong>
        {older && draft.disposition === 'pending' && <strong>Based on an older commit</strong>}
        {draft.pr_rejection_reason && <span>· {draft.pr_rejection_reason}</span>}
        {draft.pr_decided_at && <span>· {formatCompactDateTime(draft.pr_decided_at)}</span>}
        {draft.change_type && <span>· {draft.change_type}</span>}
        {draft.observation && <span className="rounded bg-[var(--color-bg-secondary)] px-2 py-1 font-medium">Describes current behaviour</span>}
      </div>
      {draft.cited_lines_changed && draft.disposition === 'accepted' && (
        <p className="rounded bg-[var(--color-bg-secondary)] p-3 text-sm">
          <strong>{draft.status === 'needs_update' ? 'Needs update' : 'Review the case'}</strong>
          {' · '}Cited lines changed. Check the case against the latest commit.
        </p>
      )}
      {draft.similar_id && <p className="text-xs">Similar case exists · <Link className="underline"
        to={`/test-management?tab=cases&case=${encodeURIComponent(draft.similar_id)}`}>{draft.similar_title}</Link></p>}
      <GeneratedCaseContent tc={draft} />
      <div className={textMuted}>
        {draft.severity} severity{draft.feature_area && ` · ${draft.feature_area}`}{!!draft.tags?.length && ` · ${draft.tags.join(', ')}`}
      </div>
      {draft.confidence_note && <p className="border-l-2 border-[var(--color-border)] pl-3 text-xs">
        <strong>Review note</strong> · {draft.confidence_note}
      </p>}
      <Link className={link} to={`/test-management?tab=cases&case=${encodeURIComponent(draft.id)}`}>Open case <ArrowRight size={14} /></Link>
      {children}
    </article>
    <EvidencePanel host={host} lab={lab} rows={draft.evidence} />
  </div>
}

function Omissions({ data, offset, move, busy }: {
  data: PullRequestPreview; offset: number; move: (next: number) => void; busy: boolean
}) {
  if (!data.manifest_available) return <p>The file list for this attempt is no longer available.</p>
  if (!data.omission_total) return <p className={textMuted}>No file omissions recorded.</p>
  return <details className="space-y-2">
    <summary className="cursor-pointer font-medium">Files and excerpts left out ({data.omission_total})</summary>
    <ul className="max-h-64 overflow-y-auto text-xs leading-6">
      {data.omissions.map((item, idx) => (
        <li key={idx}><code>{item.path ?? `${item.count} unlisted files`}</code> · {item.reason.replace(/_/g, ' ')}</li>
      ))}
    </ul>
    {data.omission_total > omittedPageSize && <div className="flex flex-wrap items-center gap-2">
      <button className="btn-ghost" type="button" disabled={busy || !offset}
        onClick={() => move(offset - omittedPageSize)}>Previous omissions</button>
      <span className={textMuted}>{offset + 1}–{offset + data.omissions.length} of {data.omission_total}</span>
      <button className="btn-ghost" type="button" disabled={busy || offset + data.omissions.length >= data.omission_total}
        onClick={() => move(offset + omittedPageSize)}>Next omissions</button>
    </div>}
  </details>
}

function AgentVisibility({ draft, allowed, busy, save }: {
  draft: ReviewedDraft; allowed: boolean; busy: boolean; save: () => Promise<void>
}) {
  const [confirm, setConfirm] = useState(false)
  const hidden = !!draft.hidden_from_agents
  if (draft.pr_delivery_started) return <p className={textMuted}>Delivery has started. This test can no longer be hidden.</p>
  if (!allowed && !hidden) return null
  return <div className="space-y-2">
    {hidden && <p className="font-medium">Hidden from coding agents · Sandbox only</p>}
    {allowed && (confirm ? <InlineConfirm busy={busy} tone="danger"
      message={hidden
        ? 'Allow project agents to see this case again? Other hidden cases still restrict project access.'
        : 'Hide this case and block patch downloads and repository delivery? Agent keys across this project will only have access to PR draft requests and progress.'}
      confirmLabel={hidden ? 'Make visible' : 'Hide case'}
      onCancel={() => setConfirm(false)} onConfirm={() => { setConfirm(false); void save() }} />
      : <button type="button" className="btn-secondary" disabled={busy} onClick={() => setConfirm(true)}>
        {hidden ? 'Show to coding agents' : 'Hide from coding agents'}
      </button>)}
  </div>
}

export default function PullRequestReview({ projectId, batchId }: { projectId: string; batchId: string }) {
  const [currentId, select] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, notify] = useState('')
  const [offset, move] = useState(0)
  const valid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(batchId)
  const { data, error, mutate, isValidating, isLoading } = useSWR(
    valid ? ['pr-preview', projectId, batchId, offset] : null,
    () => pullRequests.preview(projectId, batchId, offset),
    { keepPreviousData: true },
  )
  const active = data?.cases.find(c => c.id === currentId) ?? data?.cases[0]
  const mismatch = data && (data.project_id !== projectId || data.batch_id !== batchId)
  async function toggleHidden(draft: ReviewedDraft) {
    if (busy || !data?.can_manage_visibility) return
    setBusy(true)
    notify('')
    try {
      await pullRequests.setHidden(projectId, draft, !draft.hidden_from_agents)
    } catch {
      notify('Could not change visibility. Check your access and the latest case and delivery status.')
    } finally {
      await mutate()
      setBusy(false)
    }
  }
  const lab = data?.provider === 'gitlab'
  return <section aria-label={lab ? 'Merge request review' : 'Pull request review'} className="space-y-3 text-sm [overflow-wrap:anywhere]">
    <Link to={listUrl} className={link}><ArrowLeft size={15} /> {lab ? 'Merge requests' : 'Pull requests'}</Link>
    {error || mismatch || !valid ? (
      <p role="alert">Could not load this attempt for the selected project.
        {valid && <button type="button" className="btn-ghost" onClick={() => void mutate()}>Retry</button>}
      </p>
    ) : !data ? <p role="status">Loading pull request review…</p> : <>
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className={textMuted}>{data.repository} · {data.state} · <code>{data.head_sha.slice(0, 12)}</code></p>
          <h3 className="text-lg font-semibold">
            <GitPullRequest size={17} className="mr-1.5 inline" />{lab ? '!' : '#'}{data.number} {data.title}
          </h3>
          <p className={textMuted}>Attempt {data.attempt} · {formatCompactDateTime(data.generated_at)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          {data.previous_batch_id && <Link className={link} to={reviewUrl(data.previous_batch_id)}><ArrowLeft size={13} /> Earlier attempt</Link>}
          {data.next_batch_id && <Link className={link} to={reviewUrl(data.next_batch_id)}>Later attempt <ArrowRight size={13} /></Link>}
          {data.merge_url && data.state === 'merged' && (
            <a className={link} href={data.merge_url} target="_blank" rel="noopener noreferrer">Merge commit <ExternalLink size={13} /></a>
          )}
          {data.url && <a className={link} href={data.url} target="_blank" rel="noopener noreferrer">Open {lab ? 'merge request' : 'PR'} <ExternalLink size={13} /></a>}
        </div>
      </header>
      <div className="card space-y-4 p-4">
        {!active ? <p>{data.reason || 'No cases are available for this attempt.'}</p> : <>
          <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border)] pb-3">
            <label htmlFor="review-draft" className="text-xs font-semibold">Drafts ({data.cases.length})</label>
            <select id="review-draft" className="input min-w-0 max-w-full flex-1 text-sm"
              disabled={busy} value={active.id} onChange={e => { notify(''); select(e.target.value) }}>
              {data.cases.map((tc, idx) => <option key={tc.id} value={tc.id}>
                {idx + 1}. {tc.title} · {dispositions[tc.disposition]}
              </option>)}
            </select>
          </div>
          {notice && <p role="alert">{notice}</p>}
          <Draft host={providerLabel(data.provider || 'github')} lab={lab} key={active.id} draft={active} older={data.older_commit}>
            <PullRequestDecisions key={active.version} data={data} draft={active} busy={busy} setBusy={setBusy}
              refresh={() => mutate()} notify={notify} />
            {active.disposition === 'accepted' && <>
              <AgentVisibility key={String(active.hidden_from_agents)} draft={active} allowed={!!data.can_manage_visibility}
                busy={busy} save={() => toggleHidden(active)} />
              {!data.provider?.startsWith('bitbucket_') && <GeneratedTestFiles caseId={active.id} title={active.title} hidden={active.hidden_from_agents}
                writable={data.can_decide && !data.older_commit} />}
            </>}
          </Draft>
        </>}
      </div>
      {!!data.duplicate_count && <p>{data.duplicate_count} duplicate{data.duplicate_count === 1 ? '' : 's'} left out</p>}
      {isLoading && <span role="status">Loading omissions…</span>}
      <Omissions data={data} offset={offset} move={move} busy={isValidating || busy} />
    </>}
  </section>
}
