import { useEffect, useRef, useState } from 'react'
import { Sparkles } from 'lucide-react'
import toast from 'react-hot-toast'
import GenerationReviewPanel from '@/components/rag/GenerationReviewPanel'
import { testManagementService as service } from '@/services/testManagementService'
import type { ConfirmedRequirements, Extraction, MissingCaseResult, RagGenerateResponse } from '@/types/rag-generation'

type Job = { id: string; kind: 'extract' | 'generate' } | { id: string; kind: 'missing'; batch: RagGenerateResponse }
type TaskResult = Extraction | RagGenerateResponse | MissingCaseResult
type Props = {
  projectId: string
  onClose: () => void
  /** A generation whose end this form does not show: it closes as soon as the job is queued. */
  onBackground?: (taskId: string) => void
  /** Reviewed drafts were saved. */
  onGenerated?: () => void
}

// The status route is shared by multiple tasks. Never let an unrelated or partial
// response replace a draft, change the case a button acts on, or imply no gaps.
function isCheck(data: TaskResult | null | undefined, batch: RagGenerateResponse): data is MissingCaseResult {
  if (!data || typeof data !== 'object' || !('rejected' in data) || data.batch_id !== batch.batch_id) return false
  const { created_ids, test_cases, rejected, open_questions } = data
  const text = (value: unknown) => typeof value === 'string' && !!value.trim()
  const requirements = new Set(batch.confirmed?.items.map(item => item.id))
  return Array.isArray(created_ids) && Array.isArray(test_cases) && created_ids.length === test_cases.length
    && new Set(created_ids).size === created_ids.length
    && created_ids.every(id => text(id) && !batch.created_ids.includes(id))
    && test_cases.every(tc => text(tc?.title) && text(tc.review_reason)
      && Array.isArray(tc.steps) && tc.steps.length > 0
      && tc.steps.every(step => text(step?.action) && text(step.expected_result))
      && Array.isArray(tc.requirement_refs) && tc.requirement_refs.length > 0
      && tc.requirement_refs.every(ref => requirements.has(ref)))
    && Array.isArray(rejected) && rejected.every(r => text(r?.title) && text(r.reason))
    && Array.isArray(open_questions) && open_questions.every(text)
}

function CheckSummary({ check, confirmed }: { check: MissingCaseResult; confirmed: ConfirmedRequirements }) {
  const count = check.created_ids.length
  // A clean model verdict cannot resolve a question the tester skipped.
  const unanswered = confirmed.items.some(r => r.blocking_ambiguity && !r.answer?.trim())
  return <div className="space-y-1 [overflow-wrap:anywhere]">
    <p role="status" className="font-medium">{count
      ? `Checked. ${count} draft${count === 1 ? '' : 's'} added.`
      : unanswered || check.rejected.length || check.open_questions.length
        ? 'Checked. No drafts added.'
        : 'Checked. No missing cases found.'}</p>
    {unanswered && <p>Review the unanswered requirements before relying on these drafts.</p>}
    {check.rejected.map((gap, i) => <p key={i}>Skipped {gap.title} · {gap.reason}</p>)}
    {check.open_questions.map((q, i) => <p key={i}>Open question · {q}</p>)}
  </div>
}

export default function DescriptionGeneration({ projectId, onClose, onBackground, onGenerated }: Props) {
  const [text, setText] = useState('')
  const [review, setReview] = useState<ConfirmedRequirements>()
  const [result, setResult] = useState<RagGenerateResponse>()
  const [check, setCheck] = useState<MissingCaseResult>()
  const [checkBlocked, setCheckBlocked] = useState(false)
  const [job, setJob] = useState<Job>()
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const pending = review?.items.some(r => r.blocking_ambiguity && !r.answer?.trim())
  const busy = sending || !!job
  const mounted = useRef(false)
  const saved = useRef(onGenerated)

  useEffect(() => { saved.current = onGenerated }, [onGenerated])

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    if (!job) return
    let stopped = false
    let timer: ReturnType<typeof setTimeout>
    const deadline = Date.now() + 330000
    async function poll(current: Job) {
      try {
        const task = await service.aiTaskStatus<TaskResult>(current.id)
        if (stopped) return
        if (task.status === 'pending' && Date.now() < deadline) {
          timer = setTimeout(() => void poll(current), 2000)
          return
        }
        if (task.status === 'pending') {
          setError('The job is still pending. Check its status before starting another.')
          return
        }
        setJob(undefined)
        const data = task.result
        if (task.status === 'failure') {
          setError(task.error || (current.kind === 'missing' ? 'The check failed. Try again.' : 'Generation failed. Try again.'))
        } else if (current.kind === 'missing') {
          if (task.status !== 'success' || !isCheck(data, current.batch)) {
            setCheckBlocked(true)
            setError('Could not verify the result. Check your case list for saved drafts.')
            return
          }
          setCheck(data)
          if (data.created_ids.length) saved.current?.()
        } else if (current.kind === 'extract' && data && 'requirements' in data) {
          if (!data.requirements.length) {
            setError('No requirements found. Describe an action and its expected outcome.')
          } else {
            setReview({ items: data.requirements, questions: data.open_questions.map(question => ({ question, answer: '' })), continue_unanswered: false })
          }
        } else if (current.kind === 'generate' && data && 'generation_mode' in data && data.test_cases?.length) {
          setResult(data)
          saved.current?.()
        } else {
          setError('No results were returned. Check your case list before trying again.')
        }
      } catch {
        if (!stopped) setError('Could not read the job status. Your job may still be running.')
      }
    }
    void poll(job)
    return () => { stopped = true; clearTimeout(timer) }
  }, [job, attempt])

  async function start(kind: Job['kind']) {
    if (busy) return
    setSending(true)
    setError('')
    const input = { project_id: projectId, requirements: text.trim() }
    try {
      if (kind === 'missing') {
        if (!result?.can_check_missing || check || checkBlocked) return
        const queued = await service.aiMissingAsync({ project_id: projectId, batch_id: result.batch_id })
        if (!queued.task_id) throw new Error()
        setJob({ id: queued.task_id, kind, batch: result })
        return
      }
      const queued = kind === 'extract'
        ? await service.aiRequirementsAsync(input)
        : await service.aiGenerateAsync({ ...input, persist: true, ...(review ? { confirmed: review } : {}) })
      if (!queued.task_id) throw new Error()
      if (kind === 'generate' && !review) {
        toast.success(
          'Test cases are being generated in the background and will be saved as drafts.',
          { duration: 7000 },
        )
        onBackground?.(queued.task_id)
        // A late response must not dismiss another form opened in this slot.
        if (mounted.current) onClose()
        return
      }
      setJob({ id: queued.task_id, kind })
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status
      // A lost enqueue response can still mean a paid job is running. Without
      // its id we cannot poll, and submitting it again could spend twice.
      if (kind === 'missing' && (!status || status === 408 || status === 409 || status >= 500)) {
        setCheckBlocked(true)
        setError(status === 409 ? 'A check is already running or complete. See your case list for saved drafts.'
          : 'The check may still be running. Check your case list for saved drafts.')
        return
      }
      setError(status === 429 ? 'Hourly generation limit reached. Try again later.'
        : kind === 'missing' ? 'Could not start the check. Verify model availability and your access.'
        : status === 422 ? 'Check the length of your description, requirements and answers.'
        : 'Could not start generation. Check model availability and your access.')
    } finally { setSending(false) }
  }

  const alert = error && <p role="alert">{result && !job && !checkBlocked && 'Not checked. '}{error} {job && <button type="button" className="underline"
    onClick={() => { setError(''); setAttempt(v => v + 1) }}>Check status</button>}</p>

  if (result) return <div className="space-y-4">
    {result.generation_mode === 'raw' && result.confirmed && result.can_check_missing === true &&
      <section className="space-y-2 text-sm" aria-label="Missing cases">
        {check ? <CheckSummary check={check} confirmed={result.confirmed} /> : <>
          <p>This optional check uses up to two more model calls. It can add drafts and leaves existing cases unchanged.</p>
          <button type="button" className="btn-secondary" disabled={busy || checkBlocked}
            onClick={() => void start('missing')}>Check for missing cases</button>
          {busy && !error && <p role="status">Checking for missing cases…</p>}
          {alert}
        </>}
      </section>}
    <GenerationReviewPanel
      projectId={projectId}
      reviewReasons={check && new Map(check.created_ids.map((id, i) => [id, check.test_cases[i].review_reason]))}
      result={check ? {
        ...result,
        created_ids: [...result.created_ids, ...check.created_ids],
        test_cases: [...result.test_cases, ...check.test_cases],
      } : result}
    />
    <button type="button" className="btn-secondary" onClick={onClose}>Done</button>
  </div>

  return <div className="space-y-4 text-sm">
    <label className="block font-medium">What to generate test cases for
      <textarea className="input mt-2 h-32 w-full" value={text} maxLength={16000}
        placeholder="Describe a requirement, workflow or defect and the expected outcome."
        disabled={busy || !!review} autoFocus
        onChange={e => { setText(e.target.value); setError('') }} />
    </label>
    {!review && <p>Review the requirements before saving, or save drafts in one step. Each action uses one generation request.</p>}
    {review && <fieldset disabled={busy} className="space-y-4">
      <legend className="font-semibold">Review requirements</legend>
      {review.items.map(r => {
        function edit(patch: Partial<typeof r>) {
          if (review) setReview({ ...review, continue_unanswered: false,
            items: review.items.map(row => row.id === r.id ? { ...row, ...patch } : row) })
        }
        return <div key={r.id} className="space-y-2 rounded-lg border border-[var(--color-border)] p-3 [overflow-wrap:anywhere]">
          <div className="flex items-center justify-between"><strong>{r.id}</strong>
            <button type="button" className="underline" aria-label={`Remove ${r.id}`}
              onClick={() => setReview({ ...review, continue_unanswered: false, items: review.items.filter(row => row.id !== r.id) })}>Remove</button></div>
          <textarea className="input w-full" aria-label={`Requirement ${r.id}`} maxLength={600}
            value={r.ears} onChange={e => edit({ ears: e.target.value })} />
          <p className="text-xs">{r.source_found ? 'From your text' : 'Not found in your text'} {r.source && <q>{r.source}</q>}</p>
          {r.blocking_ambiguity && <p className="font-medium text-[var(--ui-warning-ink)]">Needs an answer · {r.blocking_ambiguity}</p>}
          {r.ambiguity && <p>{r.ambiguity}</p>}
          {(r.ambiguity || r.blocking_ambiguity) && <input className="input w-full" placeholder="Your answer"
            aria-label={`Answer for ${r.id}`} maxLength={600} value={r.answer ?? ''} onChange={e => edit({ answer: e.target.value })} />}
        </div>
      })}
      {review.questions.map(({ question, answer }, i) => <label key={i} className="block">{question}
        <input className="input w-full" maxLength={600} value={answer} placeholder="Optional answer" onChange={e =>
          setReview({ ...review, questions: review.questions.map((q, index) => index === i ? { ...q, answer: e.target.value } : q) })} /></label>)}
      {pending && <label className="flex gap-2"><input type="checkbox" checked={review.continue_unanswered}
        onChange={e => setReview({ ...review, continue_unanswered: e.target.checked })} />Continue without answering all required questions</label>}
      <button type="button" className="underline" onClick={() => { setReview(undefined); setError('') }}>Edit description</button>
    </fieldset>}
    {alert}
    {busy && !error && <p role="status">{sending ? 'Submitting…' : job?.kind === 'extract' ? 'Finding requirements…' : 'Generating draft cases…'}</p>}
    <div className="flex flex-wrap justify-end gap-2">
      <button type="button" className="btn-secondary" onClick={onClose}>{busy ? 'Close' : 'Cancel'}</button>
      {!review && <button type="button" className="btn-secondary" disabled={busy || text.trim().length < 3}
        onClick={() => void start('generate')}>Generate &amp; Save</button>}
      <button type="button" className="btn-primary flex items-center gap-2"
        disabled={busy || text.trim().length < 3 || (!!review && (!review.items.length || review.items.some(r => !r.ears.trim()) || (!!pending && !review.continue_unanswered)))}
        onClick={() => void start(review ? 'generate' : 'extract')}>
        <Sparkles size={16} aria-hidden />{review ? 'Generate test cases' : 'Find requirements'}
      </button>
    </div>
  </div>
}
