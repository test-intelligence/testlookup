/**
 * TM-5 X7 — the defects of a failed result: the list, the form that raises
 * one (filled in from the test case, its steps, the notes and the files), and
 * the search that links one that is already open.
 */
import { useEffect, useId, useState } from 'react'
import { ExternalLink, Search, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import toast from 'react-hot-toast'
import { defectStatusLabel } from '@/components/defects/defectTriage'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import { SEVERITY_ORDER, SEVERITY_STYLE } from '@/components/ui/severity'
import { refreshPlanRuns, useLinkableDefects, usePlanRunDefectDraft } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { DefectPriority, TestPlanRunDefect, TestPlanRunDefectDraft, TestPlanRunOpenDefect } from '@/types/test-management'
import {
  COMPONENT_MAX, DESCRIPTION_MAX, TITLE_MAX, approvalText, createdText, defectBody, formOf, type DefectForm,
} from './runResultModel'

const LABEL = 'mb-1 block text-xs text-[var(--color-text-muted)]'
const SEVERITY_LABELS: Record<DefectPriority, string> = { P0: 'P0 — Blocker', P1: 'P1 — High', P2: 'P2 — Medium', P3: 'P3 — Low' }

/** Severity, title, where it stands, and its Jira issue. */
function DefectLine({ defect }: { defect: TestPlanRunOpenDefect }) {
  const tone = defect.severity ? SEVERITY_STYLE[defect.severity] : null
  const jira = defect.jira_url && /^https?:\/\//i.test(defect.jira_url) ? defect.jira_url : null
  return (
    <span className="min-w-0 flex-1 text-xs">
      {tone && (
        <span className="mr-1.5 inline-flex rounded-full border px-1.5 text-2xs font-semibold" style={{ color: tone.fg, background: tone.bg, borderColor: tone.bd }}>
          {defect.severity}
        </span>
      )}
      <Link to={`/defects?defect=${encodeURIComponent(defect.id)}`} className="text-[var(--color-accent-ink)] hover:underline [overflow-wrap:anywhere]">{defect.title}</Link>
      <span className="ml-1.5 text-[var(--color-text-muted)]">
        {defect.waits_for_review ? 'Waiting for approval' : defectStatusLabel(defect.status)}
        {defect.jira_key && (
          <> · {jira ? (
            <a href={jira} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 text-[var(--color-accent-ink)] hover:underline">
              {defect.jira_key} <ExternalLink aria-hidden="true" className="h-3 w-3" />
            </a>
          ) : defect.jira_key}</>
        )}
      </span>
    </span>
  )
}

function DefectRow({ runId, resultId, defect, removable }: { runId: string; resultId: string; defect: TestPlanRunDefect; removable: boolean }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)

  async function unlink() {
    setBusy(true)
    try {
      await testManagementService.unlinkPlanRunDefect(runId, resultId, defect.id)
      toast.success('Defect taken off the result')
    } catch (error) {
      toast.error(errorSentence(error, 'The defect could not be taken off the result. Try again.'))
      setBusy(false)
      setAsking(false)
    }
    void refreshPlanRuns()
  }

  return (
    <li className="space-y-1" data-run-defect={defect.id}>
      <div className="flex items-center gap-1.5">
        <DefectLine defect={defect} />
        {removable && (
          <button
            type="button" aria-label={`Take ${defect.title} off the result`} title="Take off the result" disabled={busy} onClick={() => setAsking(true)}
            className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-[var(--color-text-muted)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] disabled:opacity-50"
          >
            <X aria-hidden="true" className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      {asking && (
        <InlineConfirm
          message={<>Take <strong className="[overflow-wrap:anywhere]">{defect.title}</strong> off this result? The defect stays on the Defects page.</>}
          confirmLabel="Take off" busy={busy} onConfirm={() => void unlink()} onCancel={() => setAsking(false)} testId="run-defect-unlink"
        />
      )}
    </li>
  )
}

export function RunDefectList({ runId, resultId, defects, editable }: { runId: string; resultId: string; defects: TestPlanRunDefect[]; editable: boolean }) {
  if (defects.length === 0) return null
  return (
    <ul aria-label="Defects" className="m-0 list-none space-y-1 pl-0">
      {defects.map((defect) => <DefectRow key={defect.id} runId={runId} resultId={resultId} defect={defect} removable={editable && defect.can_remove} />)}
    </ul>
  )
}

interface DefectPanelProps {
  runId: string
  resultId: string
  onClose: () => void
}

function DefectFields({ runId, resultId, draft, onClose, onDirty }: DefectPanelProps & { draft: TestPlanRunDefectDraft; onDirty: (dirty: boolean) => void }) {
  const id = useId()
  const [form, setForm] = useState<DefectForm>(() => formOf(draft))
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const body = defectBody(form)
  useEffect(() => () => onDirty(false), [onDirty])
  const change = (patch: Partial<DefectForm>) => { setForm((now) => ({ ...now, ...patch })); setRefusal(null); onDirty(true) }

  async function create() {
    if (!body || busy) return
    setBusy(true)
    setRefusal(null)
    try {
      toast.success(createdText(await testManagementService.createPlanRunDefect(runId, resultId, body)))
      void refreshPlanRuns()
      onClose()
    } catch (error) {
      setRefusal(errorSentence(error, 'The defect could not be created. Try again.'))
      setBusy(false)
    }
  }

  return (
    <InlineFormSection
      title="New defect" headingLevel={3} onClose={onClose} canClose={!busy} busy={busy} testId="run-defect-form"
      onSubmit={(event) => { event.preventDefault(); void create() }}
      footer={(
        <>
          <button type="button" className="btn-secondary btn-sm" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className="btn-primary btn-sm inline-flex items-center gap-2" disabled={!body || busy}>
            {busy && <LoadingSpinner size="sm" />} Create defect
          </button>
        </>
      )}
    >
      <div className="space-y-3">
        <div>
          <label htmlFor={`${id}-title`} className={LABEL}>Title</label>
          <input id={`${id}-title`} className="input w-full" maxLength={TITLE_MAX} value={form.title} disabled={busy} onChange={(e) => change({ title: e.target.value })} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label htmlFor={`${id}-severity`} className={LABEL}>Severity</label>
            <select id={`${id}-severity`} className="input w-full" value={form.severity} disabled={busy} onChange={(e) => change({ severity: e.target.value as DefectPriority })}>
              {SEVERITY_ORDER.map((level) => <option key={level} value={level}>{SEVERITY_LABELS[level]}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor={`${id}-component`} className={LABEL}>Component</label>
            <input id={`${id}-component`} className="input w-full" maxLength={COMPONENT_MAX} value={form.component} disabled={busy} onChange={(e) => change({ component: e.target.value })} />
          </div>
        </div>
        <div>
          <label htmlFor={`${id}-description`} className={LABEL}>Description</label>
          <textarea
            id={`${id}-description`} className="input h-56 w-full resize-y text-xs leading-5" maxLength={DESCRIPTION_MAX} value={form.description} disabled={busy}
            onChange={(e) => change({ description: e.target.value })}
          />
        </div>
        {draft.jira_project_key ? (
          <label className="flex items-center gap-2 text-sm text-[var(--color-text)]">
            <input type="checkbox" checked={form.fileInJira} disabled={busy} onChange={(e) => change({ fileInJira: e.target.checked })} />
            File it in Jira too (project {draft.jira_project_key})
          </label>
        ) : draft.jira_refusal && (
          <p className="m-0 text-xs text-[var(--color-text-muted)]">{draft.jira_refusal}</p>
        )}
        <p className="m-0 text-xs text-[var(--color-text-secondary)]" data-run-defect-approval="">{approvalText(form, draft)}</p>
        {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
      </div>
    </InlineFormSection>
  )
}

export function CreateDefect(props: DefectPanelProps & { onDirty: (dirty: boolean) => void }) {
  const { data, error, isValidating, mutate } = usePlanRunDefectDraft(props.runId, props.resultId)
  if (error) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  // A draft read before (another file or note since) is not what the form starts with.
  if (!data || isValidating) return <div className="py-3"><LoadingSpinner size="sm" /></div>
  return <DefectFields {...props} draft={data} />
}

export function LinkDefect({ runId, resultId, onClose }: DefectPanelProps) {
  const [typed, setTyped] = useState('')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const { data, error, mutate } = useLinkableDefects(runId, resultId, search)

  async function link(defect: TestPlanRunOpenDefect) {
    setBusy(defect.id)
    setRefusal(null)
    try {
      await testManagementService.linkPlanRunDefect(runId, resultId, defect.id)
      toast.success('Defect linked')
      void refreshPlanRuns()
      onClose()
    } catch (problem) {
      setRefusal(errorSentence(problem, 'The defect could not be linked. Try again.'))
      setBusy(null)
      void mutate()
    }
  }

  return (
    <InlineFormSection
      title="Link a defect" headingLevel={3} onClose={onClose} canClose={busy === null} busy={busy !== null} testId="run-defect-link"
      onSubmit={(event) => { event.preventDefault(); setSearch(typed.trim()) }}
    >
      <div className="space-y-2">
        <div className="flex items-center gap-2">
          <input
            type="search" className="input min-w-0 flex-1" aria-label="Search open defects" placeholder="Search title or Jira key" maxLength={200} value={typed}
            onChange={(e) => { setTyped(e.target.value); if (!e.target.value) setSearch('') }}
          />
          <button type="submit" className="btn-secondary btn-sm inline-flex items-center gap-1"><Search aria-hidden="true" className="h-3.5 w-3.5" /> Search</button>
        </div>
        {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal}</p>}
        {error && !data ? (
          <DataUnavailable error={error} onRetry={() => void mutate()} />
        ) : !data ? (
          <LoadingSpinner size="sm" />
        ) : data.items.length === 0 ? (
          <p className="m-0 text-sm text-[var(--color-text-muted)]">{search ? 'No open defect matches.' : 'This project has no other open defect.'}</p>
        ) : (
          <ul aria-label="Open defects" className="m-0 max-h-80 list-none space-y-1.5 overflow-y-auto pl-0">
            {data.items.map((defect) => (
              <li key={defect.id} className="flex items-start gap-2" data-run-linkable={defect.id}>
                <span className="min-w-0 flex-1">
                  <DefectLine defect={defect} />
                  {defect.same_case && <span className="block text-xs text-[var(--color-text-muted)]">Linked to another result of this test case</span>}
                </span>
                <button type="button" className="btn-secondary btn-sm" disabled={busy !== null} onClick={() => void link(defect)}>
                  {busy === defect.id ? <LoadingSpinner size="sm" /> : 'Link'}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </InlineFormSection>
  )
}
