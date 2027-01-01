import { useId, useState } from 'react'
import { ChevronDown, Mail } from 'lucide-react'
import useSWR, { useSWRConfig } from 'swr'
import { Link } from 'react-router-dom'
import DataUnavailable from '@/components/ui/DataUnavailable'
import { roleLabel } from '@/content/roles'
import { extractErrorMessage } from '@/services/apiErrors'
import { emailReportContent, reportSectionLabels, type ReportSection } from '@/services/emailReportContent'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'

interface EditorProps {
  available: ReportSection[]
  selected: ReportSection[]
  usingDefaults?: boolean
  save: (sections: ReportSection[]) => Promise<void>
  reset?: () => Promise<void>
}

function SectionEditor({ available, selected, usingDefaults, save, reset }: EditorProps) {
  const [draft, setDraft] = useState<ReportSection[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const checked = draft ?? selected
  const dirty = available.some(section => selected.includes(section) !== checked.includes(section))

  async function persist(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    setError('')
    try {
      await action()
      setDraft(null)
      setMessage('Report settings saved.')
    } catch (cause) {
      const detail = (cause as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      setError(extractErrorMessage(detail, 'Could not save report settings. Try again.'))
    } finally {
      setBusy(false)
    }
  }

  return <div className="space-y-3">
    <fieldset disabled={busy} className="grid gap-2 sm:grid-cols-2">
      <legend className="sr-only">Email report sections</legend>
      {available.map(section => <label key={section} className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={checked.includes(section)} onChange={event => {
          setMessage('')
          setError('')
          setDraft(event.target.checked ? [...checked, section] : checked.filter(item => item !== section))
        }} />
        {reportSectionLabels[section]}
      </label>)}
    </fieldset>
    {checked.length === 0 && <p className="text-sm text-[var(--color-text-muted)]">Email will include only a delivery notice.</p>}
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" className="btn-primary btn-sm" disabled={busy || !dirty}
        onClick={() => void persist(() => save(available.filter(section => checked.includes(section))))}>Save sections</button>
      {reset && <button type="button" className="btn-secondary btn-sm" disabled={busy || (usingDefaults && !dirty)}
        onClick={() => void persist(reset)}>Use role defaults</button>}
      <span role="status" className="text-xs text-[var(--color-text-muted)]">{message}</span>
    </div>
    {error && <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">{error}</p>}
  </div>
}

const readOptions = { shouldRetryOnError: false }

function PersonalEditor({ projectId, userId }: { projectId: string; userId: string }) {
  const { data, error, mutate } = useSWR(['email-report-content', projectId, userId], () => emailReportContent.personal(projectId), readOptions)
  if (error) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!data) return <p role="status">Loading report sections…</p>
  async function store(sections: ReportSection[] | null) {
    await mutate(await emailReportContent.savePersonal(projectId, sections), { revalidate: false })
  }
  return <div className="space-y-3">
    <p className="text-sm text-[var(--color-text-secondary)]">{data.roles.map(roleLabel).join(' + ')} · {data.using_defaults ? 'Using role defaults' : 'Using your selection'}</p>
    <p className="text-xs text-[var(--color-text-muted)]">Each email includes the selected sections it has data for. Failure messages and summaries can mention related tests or builds.</p>
    <SectionEditor key={data.available_sections.join(',')} available={data.available_sections} selected={data.selected_sections}
      usingDefaults={data.using_defaults} save={store} reset={() => store(null)} />
    {data.can_manage_roles && <Link to="/settings/notifications" className="text-xs text-[var(--color-accent-ink)] underline">Manage sections by role</Link>}
  </div>
}

function RoleEditor({ projectId, userId }: { projectId: string; userId: string }) {
  const { data, error, mutate } = useSWR(['email-report-roles', projectId, userId], () => emailReportContent.roles(projectId), readOptions)
  const { mutate: updateCache } = useSWRConfig()
  const [role, setRole] = useState('')
  if (error) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!data) return <p role="status">Loading project roles…</p>
  const current = data.roles.find(item => item.role === role) ?? data.roles[0]
  if (!current) return <p>No report roles are available.</p>
  return <div className="space-y-3">
    <label className="block text-sm font-medium">Project role
      <select className="input mt-1 block" value={current.role} onChange={event => setRole(event.target.value)}>
        {data.roles.map(item => <option key={item.role} value={item.role}>{roleLabel(item.role)}</option>)}
      </select>
    </label>
    <p className="text-xs text-[var(--color-text-muted)]">Checked sections are available by default. Members can turn them off in My notifications.</p>
    <SectionEditor key={current.role} available={current.supported_sections} selected={current.allowed_sections}
      save={async sections => {
        await mutate(await emailReportContent.saveRole(projectId, current.role, sections), { revalidate: false })
        await updateCache(['email-report-content', projectId, userId], undefined, { revalidate: true })
      }} />
  </div>
}

export default function EmailReportContentCard({ manageRoles = false }: { manageRoles?: boolean }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const projectId = useProjectStore(state => state.activeProjectId)
  const projectName = useProjectStore(state => state.activeProject?.name)
  const userId = useAuthStore(state => state.user?.id)
  const title = manageRoles ? 'Email report sections by role' : 'My email report sections'
  const Editor = manageRoles ? RoleEditor : PersonalEditor
  return <section className="card space-y-3" aria-label={title}>
    <h2><button className="flex w-full items-center gap-2 text-left font-semibold" type="button" aria-expanded={open}
      aria-controls={id} onClick={() => setOpen(!open)}>
      <Mail className="h-4 w-4" aria-hidden />{title}<ChevronDown aria-hidden className={`ml-auto h-4 w-4 ${open ? 'rotate-180' : ''}`} />
    </button></h2>
    <div id={id} hidden={!open}>
      {open && (projectId && projectId !== ALL_PROJECTS_ID && userId ? <div className="space-y-3">
        <p className="text-sm text-[var(--color-text-muted)]">{manageRoles ? 'Choose which sections each role can receive' : 'Choose which sections reach your account email'} for {projectName || 'this project'}.</p>
        <Editor key={`${projectId}/${userId}`} projectId={projectId} userId={userId} />
      </div> : <p className="text-sm text-[var(--color-text-muted)]">Select a project in the top bar to configure its report sections.</p>)}
    </div>
  </section>
}
