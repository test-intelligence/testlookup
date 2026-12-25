import { useEffect, useRef, useState } from 'react'
import { Sparkles } from 'lucide-react'
import toast from 'react-hot-toast'
import GenerationReviewPanel from '@/components/rag/GenerationReviewPanel'
import { testManagementService as service } from '@/services/testManagementService'
import type { ConfirmedRequirements, Extraction, RagGenerateResponse } from '@/types/rag-generation'

type Job = { id: string; kind: 'extract' | 'generate' }
type Props = {
  projectId: string
  onClose: () => void
  /** A generation whose end this form does not show: it closes as soon as the job is queued. */
  onBackground?: (taskId: string) => void
  /** Reviewed drafts were saved. */
  onGenerated?: () => void
}

export default function DescriptionGeneration({ projectId, onClose, onBackground, onGenerated }: Props) {
  const [text, setText] = useState('')
  const [review, setReview] = useState<ConfirmedRequirements>()
  const [result, setResult] = useState<RagGenerateResponse>()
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
        const task = await service.aiTaskStatus<Extraction | RagGenerateResponse>(current.id)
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
          setError(task.error || 'Generation failed. Try again.')
        } else if (current.kind === 'extract' && data && 'requirements' in data) {
          if (!data.requirements.length) {
            setError('No requirements found. Describe an action and its expected outcome.')
          } else {
            setReview({ items: data.requirements, questions: data.open_questions.map(question => ({ question, answer: '' })), continue_unanswered: false })
          }
        } else if (data && 'batch_id' in data && data.test_cases?.length) {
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
      setError(status === 429 ? 'Hourly generation limit reached. Try again later.'
        : status === 422 ? 'Check the length of your description, requirements and answers.'
        : 'Could not start generation. Check model availability and your access.')
    } finally { setSending(false) }
  }

  if (result) return <div className="space-y-4">
    <GenerationReviewPanel result={result} />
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
    {error && <p role="alert">{error} {job && <button type="button" className="underline"
      onClick={() => { setError(''); setAttempt(v => v + 1) }}>Check status</button>}</p>}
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
