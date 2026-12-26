import { useState } from 'react'
import { InlineConfirm } from '@/components/ui/inPage/InlineConfirm'
import { generatedTests, type GeneratedTest, type TestReview } from '@/services/generatedTests'

const labels = {
  discovery: 'Build and discovery', stability: 'Repeatability', mutation: 'Fault detection', added_value: 'Added coverage',
} as const
const fields = Object.keys(labels) as (keyof typeof labels)[]
const verdict = { not_checked: 'Not checked', passed: 'Passed', failed: 'Failed' }
const states = {
  ready: 'Ready for review', pending: 'Awaiting checks', failed: 'Checks incomplete', accepted: 'Accepted', rejected: 'Rejected',
}

function FileReview({ file, writable, replace }: {
  file: GeneratedTest; writable: boolean; replace: (next: GeneratedTest) => void
}) {
  const [source, setSource] = useState<string | null>(null)
  const [rejecting, reject] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const ready = file.state === 'ready' && fields.every(field => file.checks[field] === 'passed')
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
    {writable && file.can_review && (rejecting
      ? <InlineConfirm message="Reject this test file?" confirmLabel="Confirm rejection" tone="danger" busy={busy}
          onConfirm={() => void submit({ action: 'reject' })} onCancel={() => reject(false)} />
      : <fieldset className="flex flex-wrap gap-2" disabled={busy}>
        {source === null ? <>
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
export default function GeneratedTestFiles({ caseId, title, writable }: {
  caseId: string; title: string; writable: boolean
}) {
  const [rows, setRows] = useState<GeneratedTest[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)
  const open = loading || !!rows || error
  async function load() {
    setLoading(true)
    setRows(null)
    setError(false)
    try {
      setRows((await generatedTests.forCase(caseId)).filter(file => file.case_id === caseId))
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }
  return <section aria-label="Generated test files" className="min-w-0 space-y-3 text-sm">
    <button type="button" className="btn-secondary" aria-expanded={open} disabled={loading}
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
    {rows?.length === 0 && <p>No test files available for review.</p>}
    {rows?.map(file => <FileReview key={`${file.id}-${file.revision}`} file={file} writable={writable}
      replace={next => setRows(current => current?.map(row => row.id === next.id ? next : row) ?? null)} />)}
    {(rows || error) && <button type="button" className="btn-ghost" onClick={() => void load()}>Refresh test files</button>}
  </section>
}
