import { useState } from 'react'
import useSWR from 'swr'
import { pullRequests, type PullRequestPreview, type ReviewedDraft } from '@/services/pullRequests'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { serverReason } from '@/services/apiErrors'
import type { ManagedTestCaseUpdateBody } from '@/types/test-management'
import SignatureFields from '@/components/testManagement/SignatureFields'
import { useSigning } from '@/components/testManagement/useSigning'
import CaseEditForm from './CaseEditForm'

interface Props {
  data: PullRequestPreview
  draft: ReviewedDraft
  refresh: () => Promise<unknown>
  busy: boolean
  setBusy: (value: boolean) => void
  notify: (value: string) => void
}

function EditDraft({ project, draft, close, accept }: {
  project: string; draft: ReviewedDraft; close: () => void; accept: (body: ManagedTestCaseUpdateBody) => Promise<void>
}) {
  const { data, error, isLoading } = useSWR(['edit-pr-draft', project, draft.id, draft.version],
    () => testCaseEditingService.getCaseFresh(draft.id), { revalidateOnFocus: false })
  if (isLoading) return <p role="status">Loading editable fields…</p>
  if (error || !data || data.id !== draft.id || data.project_id !== project || data.version !== draft.version || data.status !== 'draft') {
    return <div role="alert">Could not open this version. Reload the review before editing.
      <button type="button" className="btn-ghost" onClick={close}>Cancel</button>
    </div>
  }
  return <CaseEditForm caseItem={data} suiteOptions={[]} onCancel={close} onAccept={accept} />
}

const hasEvidence = (draft: ReviewedDraft) => draft.evidence.some(e => e.scope === 'case')

export default function PullRequestDecisions({ data, draft, refresh, busy, setBusy, notify }: Props) {
  const [mode, setMode] = useState<'edit' | 'reject' | 'bulk' | null>(null)
  const [reason, setReason] = useState('')
  const [comment, setComment] = useState('')
  const [checked, check] = useState<string[]>([])
  const signing = useSigning(data.project_id, 'reject')
  const pending = draft.disposition === 'pending'
  const eligible = data.cases.filter(c => c.disposition === 'pending' && c.bulk_eligible && !c.observation && hasEvidence(c))
  const selected = eligible.filter(c => checked.includes(c.id))
  const close = () => {
    setMode(null)
    setComment('')
    setReason('')
    check([])
  }

  async function decide(write: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    notify('')
    try {
      try {
        await write()
      } catch (error) {
        notify(serverReason(error) ?? 'Could not save this decision. Check your changes and try again.')
        signing.settled()
        if ((error as { response?: { status?: number } })?.response?.status !== 409) return
      }
      close()
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  if (!data.can_decide || (!pending && !eligible.length)) return null
  const cancel = <button type="button" disabled={busy} className="btn-secondary" onClick={close}>Cancel</button>
  if (mode === 'edit' && pending) {
    return <EditDraft project={data.project_id} draft={draft} close={close}
      accept={edit => decide(() => pullRequests.acceptDraft(data.batch_id, draft, edit))} />
  }
  if (mode === 'reject' && pending) {
    const reject = () => {
      if (reason && signing.ready) void decide(() => pullRequests.rejectDraft(data.batch_id, draft, reason, comment, signing.signature))
    }
    return <form className="space-y-3" onSubmit={e => {
      e.preventDefault()
      reject()
    }}>
      <label className="block text-xs font-medium">Rejection reason
        <select className="input mt-1 w-full" required value={reason} disabled={busy} onChange={e => setReason(e.target.value)}>
          <option value="">Choose a reason</option>
          {data.rejection_reasons.map(item => <option key={item} value={item}>{item[0].toUpperCase() + item.slice(1)}</option>)}
        </select>
      </label>
      <label className="block text-xs font-medium">Comment (optional)
        <textarea className="input mt-1 w-full" value={comment} disabled={busy} maxLength={500} onChange={e => setComment(e.target.value)} />
      </label>
      <SignatureFields signing={signing} disabled={busy} onEnter={reject} />
      <div className="flex flex-wrap gap-2">
        <button className="btn-primary" type="submit" disabled={busy || !reason || !signing.ready}>Confirm rejection</button>
        {cancel}
      </div>
    </form>
  }
  if (mode === 'bulk' && eligible.length) {
    return <fieldset className="space-y-2" disabled={busy}>
      <legend className="font-semibold">Select drafts to accept</legend>
      <p className="text-xs">Review drafts describing current behaviour individually.</p>
      {eligible.map(c => <label key={c.id} className="flex items-start gap-2">
        <input type="checkbox" className="mt-1" checked={checked.includes(c.id)} onChange={e =>
          check(e.target.checked ? [...checked, c.id] : checked.filter(id => id !== c.id))} />
        {c.title}
      </label>)}
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-primary" disabled={!selected.length}
          onClick={() => void decide(() => pullRequests.acceptDrafts(data.batch_id, selected))}>
          Accept selected ({selected.length})
        </button>
        {cancel}
      </div>
    </fieldset>
  }
  return <div className="space-y-2 border-t border-[var(--color-border)] pt-3">
    <p className="text-xs text-[var(--color-text-muted)]">Accepted cases stay in Draft until reviewed.</p>
    <div className="flex flex-wrap gap-2">
      {pending && <>
        <button type="button" className="btn-primary" disabled={busy || !hasEvidence(draft)}
          onClick={() => void decide(() => pullRequests.acceptDraft(data.batch_id, draft))}>Accept</button>
        <button type="button" className="btn-secondary" disabled={busy || !hasEvidence(draft)}
          onClick={() => setMode('edit')}>Edit and accept</button>
        <button type="button" className="btn-secondary" disabled={busy} onClick={() => setMode('reject')}>Reject</button>
      </>}
      {!!eligible.length && <button type="button" className="btn-ghost" disabled={busy}
        onClick={() => setMode('bulk')}>Select drafts</button>}
    </div>
  </div>
}
