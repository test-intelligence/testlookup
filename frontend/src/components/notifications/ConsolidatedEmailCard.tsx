import { useId, useState, type FormEvent } from 'react'
import { ChevronDown, Mail } from 'lucide-react'
import useSWR from 'swr'
import DataUnavailable from '@/components/ui/DataUnavailable'
import { extractErrorMessage } from '@/services/apiErrors'
import { emailConsolidatedReport, type ConsolidatedScope } from '@/services/consolidatedEmailService'
import { emailReportContent } from '@/services/emailReportContent'
import { projectsService } from '@/services/projectsService'
import { testManagementService } from '@/services/testManagementService'
import { useAuthStore } from '@/store/authStore'
import { collectSuiteOptions } from '@/utils/suiteFilters'

const MAX_PROJECTS = 10
const MAX_SUITES = 50
const WINDOW_DAYS = [7, 14, 30]
const readOptions = { shouldRetryOnError: false }
const muted = 'text-sm text-[var(--color-text-muted)]'

function invalidSuites(names: string[]) {
  const normalized = names.map(name => name.trim().toLowerCase())
  return normalized.some(name => !name) || new Set(normalized).size !== normalized.length
}

function ProjectSuites({ id, userId, suites, onChange }: {
  id: string; userId: string; suites: string[]; onChange: (names: string[]) => void
}) {
  const listId = useId()
  const policy = useSWR(['email-report-content', id, userId], () => emailReportContent.personal(id), readOptions)
  const eligible = policy.data?.available_sections.includes('suites') === true
  const allowed = !policy.error && eligible && policy.data?.selected_sections.includes('suites') === true
  const filtered = suites.length > 0
  const options = useSWR(allowed && filtered ? ['consolidated-suite-options', userId, id] : null,
    () => testManagementService.listSuites(id, { suppressToast: true }), readOptions)
  const names = collectSuiteOptions((options.data ?? []).map(suite => suite.suite_name))
  return <div className="space-y-2">
    <label className="flex items-center gap-2 text-sm">
      Suite scope
      <select className="input min-w-0" required value={filtered && !allowed ? '' : filtered ? 'selected' : 'all'}
        onChange={event => onChange(event.target.value === 'all' ? [] : [''])}>
        {filtered && !allowed && <option value="" disabled>Choose a new scope</option>}
        <option value="all">All suites</option>
        <option value="selected" disabled={!allowed}>Selected suites</option>
      </select>
    </label>
    {policy.error ? <p className={muted}>Suite settings could not be loaded. <button type="button"
      className="underline" onClick={() => void policy.mutate()}>Retry suite settings</button></p>
      : policy.data && !allowed && <p className={muted}>{eligible
        ? 'Enable Suite breakdown in My email report sections to select individual suites.'
        : 'Suite breakdown is unavailable for this project.'}</p>}
    {filtered && !allowed && <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">
      The selected suites cannot be included with your current settings. Choose All suites or remove this project.
    </p>}
    {filtered && <>
      <datalist id={listId}>{names.map(name => <option key={name} value={name} />)}</datalist>
      {suites.map((name, index) => <div key={index} className="flex items-center gap-2">
        <label className="min-w-0 flex-1"><span className="sr-only">Suite name {index + 1}</span>
          <input className="input w-full" list={listId} value={name} maxLength={500} required disabled={!allowed}
            placeholder="Enter an exact suite name" onChange={event => {
              onChange(suites.map((value, i) => i === index ? event.target.value : value))
            }} /></label>
        <button type="button" className="btn-ghost btn-sm" aria-label={'Remove suite ' + (index + 1)}
          onClick={() => onChange(suites.filter((_, i) => i !== index))}>Remove</button>
      </div>)}
      <button type="button" className="btn-secondary btn-sm" disabled={!allowed || invalidSuites(suites) || suites.length >= MAX_SUITES}
        onClick={() => onChange([...suites, ''])}>Add suite</button>
      {options.error && <p className={muted}>Suggestions are unavailable. You can still enter an exact suite name.</p>}
      {new Set(suites.map(name => name.trim().toLowerCase())).size !== suites.length &&
        <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">Each suite name must be unique within this project.</p>}
    </>}
  </div>
}

function ConsolidatedForm({ userId, email }: { userId: string; email: string }) {
  const projects = useSWR(['consolidated-project-options', userId], projectsService.list, readOptions)
  const [scopes, setScopes] = useState<ConsolidatedScope[]>([])
  const [days, setDays] = useState(7)
  const [busy, setBusy] = useState(false)
  const [success, setSuccess] = useState('')
  const [error, setError] = useState('')
  const list = projects.data ?? []
  const usable = scopes.length >= 2 && scopes.length <= MAX_PROJECTS && scopes.every(scope =>
    list.some(project => project.id === scope.project_id) && !invalidSuites(scope.suites))
  function clearFeedback() {
    setSuccess('')
    setError('')
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !usable || !event.currentTarget.checkValidity()) return
    clearFeedback()
    setBusy(true)
    try {
      const selected = scopes.map(scope => ({ project_id: scope.project_id, suites: scope.suites.map(name => name.trim()) }))
      await emailConsolidatedReport(selected, days)
      setSuccess('Report sent to ' + (email || 'your account email') + '.')
    } catch (cause) {
      const response = (cause as { response?: { data?: { detail?: unknown; message?: unknown } } }).response?.data
      setError(extractErrorMessage(response?.message ?? response?.detail, 'Could not confirm delivery. Check your inbox before retrying.'))
    } finally {
      setBusy(false)
    }
  }
  if (projects.error) return <DataUnavailable error={projects.error} onRetry={() => void projects.mutate()} />
  if (!projects.data) return <p role="status" className={muted}>Loading projects…</p>
  return <form onSubmit={submit} className="space-y-3">
    <p className={muted}>Email results from 2–10 projects to {email || 'your account email'}. Each project includes all its suites unless you select specific names. The window covers UTC calendar days, including today up to the time of the report.</p>
    <fieldset disabled={busy} className="space-y-3">
      <legend className="sr-only">Report scope</legend>
      <div className="flex flex-wrap gap-4">
        <label className="text-sm font-medium">Report window
          <select className="input mt-1 block" value={days} onChange={event => { clearFeedback(); setDays(Number(event.target.value)) }}>
            {WINDOW_DAYS.map(value => <option key={value} value={value}>Last {value} days</option>)}
          </select>
        </label>
        <label className="min-w-0 text-sm font-medium">Add project
          <select className="input mt-1 block max-w-full" value="" disabled={scopes.length >= MAX_PROJECTS} onChange={event => {
            const project_id = event.target.value
            if (project_id) { clearFeedback(); setScopes([...scopes, { project_id, suites: [] }]) }
          }}>
            <option value="">Choose a project</option>
            {list.filter(p => !scopes.some(scope => scope.project_id === p.id)).map(project =>
              <option key={project.id} value={project.id}>{project.name}</option>)}
          </select>
        </label>
      </div>
      {list.length < 2 && <p className={muted}>This report requires access to at least two projects.</p>}
      {scopes.map(scope => {
        const project = list.find(p => p.id === scope.project_id)
        return <fieldset key={scope.project_id} className="rounded-md border border-[var(--color-border)] p-3">
          <legend className="px-1 text-sm font-semibold">{project?.name ?? 'Unavailable project'}</legend>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <ProjectSuites id={scope.project_id} suites={scope.suites} userId={userId}
              onChange={suites => { clearFeedback(); setScopes(scopes.map(s => s === scope ? { ...s, suites } : s)) }} />
            <button type="button" className="btn-ghost btn-sm" aria-label={'Remove project ' + (project?.name ?? '')}
              onClick={() => { clearFeedback(); setScopes(scopes.filter(s => s !== scope)) }}>Remove project</button>
          </div>
        </fieldset>
      })}
      <button type="submit" className="btn-primary btn-sm" disabled={!usable || busy}>
        {busy ? 'Sending…' : 'Send consolidated report'}
      </button>
    </fieldset>
    {success && <p role="status" className={muted}>{success}</p>}
    {error && <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">{error}</p>}
  </form>
}

export default function ConsolidatedEmailCard() {
  const [open, setOpen] = useState(false)
  const [opened, setOpened] = useState(false)
  const id = useId()
  const user = useAuthStore(state => state.user)
  if (!user || user.role === 'AGENT') return null
  return <section id="consolidated-email-report" className="card space-y-3" aria-label="Consolidated email report">
    <h2><button type="button" className="flex w-full items-center gap-2 text-left font-semibold"
      aria-expanded={open} aria-controls={id} onClick={() => { setOpened(true); setOpen(!open) }}>
      <Mail aria-hidden className="h-4 w-4" />Consolidated email report
      <ChevronDown aria-hidden className={'ml-auto h-4 w-4 ' + (open ? 'rotate-180' : '')} />
    </button></h2>
    <div hidden={!open} id={id}>{opened && <ConsolidatedForm key={user.id} userId={user.id} email={user.email} />}</div>
  </section>
}
