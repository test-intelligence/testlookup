import { useState } from 'react'
import { usePermissions } from '@/hooks/usePermissions'
import { downloadBlob } from '@/utils/download'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { generatedTests, type GeneratedTest, type DeliveryPreview, type TestJob, type TestReview } from '@/services/generatedTests'

const labels = {
  discovery: 'Build and discovery', stability: 'Repeatability', mutation: 'Fault detection', added_value: 'Added coverage',
} as const
const fields = Object.keys(labels) as (keyof typeof labels)[]
const verdict = { not_checked: 'Not checked', passed: 'Passed', failed: 'Failed' }
const states = {
  possible_bug: 'Possible bug found', ready: 'Ready for review', pending: 'Awaiting checks', failed: 'Checks incomplete', accepted: 'Accepted', rejected: 'Rejected',
}

const jobLabels: Record<TestJob['state'], string> = {
  disabled: '', idle: '', queued: 'Queued for isolated checks. Refresh to see progress.',
  running: 'Checking this case in isolation. Refresh for results.',
  ready: 'The last check passed.', filtered: 'No new file passed all four checks.',
  failed: 'The last request stopped. Check access, budget and worker settings before trying again.',
  expired: 'The last request expired. Check usage before starting again.', possible_bug: 'Review the repeated assertion failure below.',
}

function DraftDelivery({ file }: { file: GeneratedTest }) {
  const { isQaLead } = usePermissions()
  const [preview, setPreview] = useState<DeliveryPreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  async function review(digest?: string) {
    setBusy(true)
    setFailed(false)
    try {
      setPreview(await generatedTests.delivery(file, digest))
    } catch {
      setFailed(true)
      setPreview(null)
    } finally {
      setBusy(false)
    }
  }
  if (!isQaLead) return null
  return <div className="space-y-2">
    {failed && <p role="alert">Delivery unavailable. Refresh to check permissions and the current commit, or download the patch.</p>}
    {!preview ? <button type="button" className="btn-secondary" disabled={busy}
      onClick={() => void review()}>Review draft PR delivery</button> : preview.digest ? <>
      <ul className="break-all font-mono text-xs">{preview.paths.map(path => <li key={path}>{path}</li>)}</ul>
      <p>Authorization expires in 15 minutes. An operator can publish these files to GitHub.
        Existing branches remain unchanged. Additional files are delivered as patches.</p>
      <InlineConfirm message={preview.message} confirmLabel="Authorize delivery" tone="danger" busy={busy}
        onConfirm={() => void review(preview.digest ?? undefined)} onCancel={() => setPreview(null)} />
    </> : <>
      <p role="status">{preview.message}</p>
      {preview.approval_id && <code className="break-all">{preview.approval_id}</code>}
    </>}
  </div>
}

function FileReview({ file, writable, replace, recheck, hidden }: {
  hidden: boolean
  recheck?: () => void
  file: GeneratedTest; writable: boolean; replace: (next: GeneratedTest) => void
}) {
  const [source, setSource] = useState<string | null>(null)
  const [rejecting, reject] = useState(false)
  const [createDefect, setCreateDefect] = useState(false)
  const [decision, decide] = useState<'confirm' | 'dismiss' | null>(null)
  const report = file.state === 'possible_bug' ? file.checks.bug : null
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const ready = file.state === 'ready' && fields.every(field => file.checks[field] === 'passed')
  async function download() {
    setBusy(true)
    setError('')
    try {
      const blob = await generatedTests.patch(file)
      downloadBlob(blob, `testlookup-${file.id}.patch`)
    } catch {
      setError('Could not download this accepted revision. Refresh to check access and availability.')
    } finally {
      setBusy(false)
    }
  }
  async function submit(decision: TestReview) {
    setBusy(true)
    setError('')
    try {
      replace(await generatedTests.review(file, decision))
    } catch {
      setError('Could not save this review. Check the code for sensitive values and refresh to check for changes.')
    } finally {
      setBusy(false)
    }
  }
  return <article aria-label={file.path} className="min-w-0 space-y-3 rounded-md border border-[var(--color-border)] p-3">
    <div className="space-y-1">
      <h5 className="break-all font-mono text-sm">{file.path}</h5>
      <p className="text-xs">{file.language} · {file.framework} · {file.head_sha.slice(0, 10)} · Revision {file.revision}</p>
      <strong role="status">{states[file.state]}</strong>
    </div>
    {report && <div className="space-y-2 break-words">
      <p>This test failed an assertion in each of three runs on this change. Check the test against the original intent.</p>
      <p>Base commit {file.base_sha.slice(0, 10)} · {verdict[report.base_result]}</p>
      {file.intent ? <>
        <p className="text-xs">Intent from {file.intent.kind} · {file.intent.source} · lines {file.intent.first_line}–{file.intent.last_line}</p>
        <blockquote className="whitespace-pre-wrap border-l-2 border-[var(--color-border)] pl-3">{file.intent.excerpt}</blockquote>
      </> : <p>The original intent is no longer available.</p>}
      {report.decision && <strong>{report.decision === 'confirmed' ? 'Confirmed by a reviewer' : 'Dismissed by a reviewer'}</strong>}
      {report.defect_id && <p>Defect created · {report.defect_id}</p>}
    </div>}
    {source === null
      ? <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-all rounded bg-[var(--color-bg-secondary)] p-3 text-xs leading-5"><code>{file.content}</code></pre>
      : <label className="block">Edit Python source
        <textarea spellCheck={false} className="input block w-full font-mono text-xs" rows={12} maxLength={65536}
          disabled={busy} value={source} onChange={event => setSource(event.target.value)} />
        <span className="text-xs">Saving clears the results below. All four checks must pass again.</span>
      </label>}
    <dl className="grid grid-cols-2 gap-1 text-xs">
      {fields.map(key => <div key={key}>
        <dt>{labels[key]}</dt><dd className="font-semibold">{verdict[file.checks[key]] ?? 'Not checked'}</dd>
      </div>)}
    </dl>
    {([['Caught', file.checks.caught], ['Missed', file.checks.missed], ['Missed by existing tests', file.checks.additional]] as const)
      .map(([label, ids]) => ids.length > 0 && <p key={label} className="text-xs"><strong>{label}</strong> · {ids.join(', ')}</p>)}
    {error && <p role="alert">{error}</p>}
    {writable && !hidden && file.state === 'accepted' && <div className="space-y-2">
      <p>Review the patch before applying it. Use this download for forks and for closed or changed branches.</p>
      <button type="button" className="btn-secondary" disabled={busy} onClick={() => void download()}>Download patch</button>
      <DraftDelivery file={file} />
    </div>}
    {writable && file.can_review && report && !report.decision && file.intent && (decision
      ? <InlineConfirm message={decision === 'dismiss' ? 'Dismiss this report?' :
          createDefect ? 'Confirm this bug and create a project defect?' : 'Confirm this bug?'}
          confirmLabel={decision === 'dismiss' ? 'Dismiss report' : 'Confirm report'} tone="danger" busy={busy}
          onConfirm={() => void submit({ action: decision === 'dismiss' ? 'dismiss_bug' :
            createDefect ? 'confirm_with_defect' : 'confirm_bug' })} onCancel={() => decide(null)} />
      : <fieldset disabled={busy} className="space-y-2">
        <p>Only confirmed bugs count toward the project’s optional PR comment. The comment omits code and excerpts.</p>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={createDefect} onChange={e => setCreateDefect(e.target.checked)} />
          Create a medium-severity project defect on confirmation
        </label>
        <button type="button" className="btn-primary" onClick={() => decide('confirm')}>Confirm bug</button>
        <button type="button" className="btn-ghost" onClick={() => decide('dismiss')}>Dismiss bug</button>
      </fieldset>)}
    {writable && file.can_review && file.state !== 'possible_bug' && (rejecting
      ? <InlineConfirm message="Reject this test file?" confirmLabel="Confirm rejection" tone="danger" busy={busy}
          onConfirm={() => void submit({ action: 'reject' })} onCancel={() => reject(false)} />
      : <fieldset className="flex flex-wrap gap-2" disabled={busy}>
        {source === null ? <>
          {file.state === 'pending' && recheck && <button type="button" className="btn-secondary"
            onClick={recheck}>Recheck saved file</button>}
          <button type="button" className="btn-primary" disabled={!ready}
            onClick={() => void submit({ action: 'accept' })}>Accept file</button>
          <button type="button" className="btn-secondary" onClick={() => setSource(file.content)}>Edit file</button>
          <button type="button" className="btn-ghost" onClick={() => reject(true)}>Reject file</button>
        </> : <>
          <button type="button" className="btn-primary" disabled={!source.trim() || source === file.content}
            onClick={() => void submit({ action: 'edit', content: source })}>Save edit</button>
          <button type="button" className="btn-ghost" onClick={() => setSource(null)}>Cancel</button>
        </>}
      </fieldset>)}
  </article>
}

// Keep source only for this view. A fresh open always rechecks permission and retention.
export default function GeneratedTestFiles({ caseId, title, writable, hidden = false }: {
  hidden?: boolean
  caseId: string; title: string; writable: boolean
}) {
  const [rows, setRows] = useState<GeneratedTest[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)
  const [job, setJob] = useState<TestJob | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [submitting, submit] = useState(false)
  const [jobError, setJobError] = useState('')
  async function start(file?: GeneratedTest) {
    if (!job?.token || !writable || submitting) return
    submit(true)
    setJobError('')
    try {
      setJob(await generatedTests.start(caseId, job.token, file))
    } catch {
      setJob(null)
      setJobError('Could not confirm this request. Refresh to check its status before trying again.')
    } finally {
      submit(false)
      setConfirming(false)
    }
  }
  const open = loading || !!rows || error
  async function load() {
    setLoading(true)
    setConfirming(false)
    setJob(null)
    setJobError('')
    setRows(null)
    setError(false)
    try {
      const files = await generatedTests.forCase(caseId)
      if (writable) {
        try {
          setJob(await generatedTests.job(caseId))
        } catch {
          setJobError('Generation and checks are unavailable for this case.')
        }
      }
      setRows(files.filter(file => file.case_id === caseId))
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }
  return <section aria-label="Generated test files" className="min-w-0 space-y-3 text-sm">
    <button type="button" className="btn-secondary" aria-expanded={open} disabled={loading || submitting}
      onClick={() => {
        if (open) {
          setRows(null)
          setError(false)
        } else void load()
      }}>
      {open ? 'Hide generated tests' : 'Show generated tests'}
    </button>
    {loading && <p role="status">Loading test files…</p>}
    {error && <p role="alert">Could not load test files.</p>}
    {rows && <h4 className="font-semibold">Test files for {title}</h4>}
    {rows && writable && jobError && <p role="alert">{jobError}</p>}
    {rows && writable && job && job.state !== 'disabled' && <div className="space-y-2">
      {jobLabels[job.state] && <p role="status">{jobLabels[job.state]}</p>}
      {job.fork && job.token && <p>This change comes from a fork. Starting checks runs its code in isolation.</p>}
      {job.token && job.can_generate && (confirming
        ? <InlineConfirm message="Send this case and selected code to the configured model? One draft and one possible correction cost up to $0.50 each."
            confirmLabel="Generate and check" tone="danger" busy={submitting} onConfirm={() => void start()} onCancel={() => setConfirming(false)} />
        : <button type="button" className="btn-secondary" disabled={submitting} onClick={() => setConfirming(true)}>Draft pytest file</button>)}
    </div>}
    {rows?.length === 0 && <p>No test files available for review.</p>}
    {rows?.map(file => <FileReview hidden={hidden} key={`${file.id}-${file.revision}`} file={file} writable={writable && !submitting}
      recheck={job?.token ? () => void start(file) : undefined}
      replace={next => setRows(current => current?.map(row => row.id === next.id ? next : row) ?? null)} />)}
    {(rows || error) && <button type="button" className="btn-ghost" disabled={submitting} onClick={() => void load()}>Refresh test files</button>}
  </section>
}
