/**
 * The Audit tab (under More ▾ since UX redesign P4): the test-management
 * audit trail, newest first.
 *
 * TM-4 A1: the filters — entity type, action (several), who did it and a day
 * range — narrow the list on the server. Each entry names what it is about
 * and links to it; opened, it shows the old and new values and the reason
 * under its row (`AuditEntryDetail`). TM-4 A2: a QA lead (or an admin)
 * with one project chosen can export what the filters select as CSV or JSON;
 * the tab then states what the file holds (the count, the SHA-256 digest and
 * the newest signed checkpoint), read from the response headers. More than
 * 50,000 entries are written in the background (`useCaseExportJob`) and
 * download when they are ready, also after leaving the page. Any other refusal
 * is shown here in the server's sentence.
 *
 * The export is asked for only by a role the server allows (a lower role is
 * not offered the buttons, so it never meets a 403).
 */
import { Fragment, useEffect, useId, useState } from 'react'
import { ChevronDown, ChevronRight, Download, History, User } from 'lucide-react'
import { clsx } from 'clsx'
import { Link } from 'react-router-dom'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import MultiSelect from '@/components/ui/MultiSelect'
import Pagination from '@/components/ui/Pagination'
import { usePermissions } from '@/hooks/usePermissions'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import { useAuditLog } from '@/hooks/useTestManagement'
import { useProjectMembers } from '@/hooks/useUserManagement'
import {
  blobErrorDetail,
  testManagementService,
  type AuditExportFormat,
  type AuditExportManifest,
} from '@/services/testManagementService'
import { downloadBlob } from '@/utils/download'
import AuditEntryDetail from './AuditEntryDetail'
import {
  AUDIT_ACTION_OPTIONS,
  AUDIT_DIGEST_HELP,
  AUDIT_ENTITY_TYPES,
  AUDIT_EXPORT_FAILED,
  AUDIT_EXPORT_FORMATS,
  AUDIT_EXPORT_HELP,
  AUDIT_EXPORT_NEEDS_PROJECT,
  AUDIT_KINDS,
  AUDIT_MAX_ACTIONS,
  AUDIT_RANGE_TEXT,
  EMPTY_AUDIT_FILTERS,
  auditLink,
  auditQuery,
  auditWord,
  checkpointLine,
  exportedLine,
  hasAuditFilters,
  jobManifest,
  rangeIsInvalid,
  type AuditFilterState,
} from './auditTabModel'
import { BACKGROUND_DOWNLOAD_LABEL, exportRefusal, isLive, isReady, statusLine } from './caseExportJobModel'
import { fmtDateTime } from './format'
import { useCaseExportJob } from './useCaseExportJob'

interface AuditTabProps { projectId: string | null }

interface ExportResult { fileName: string; manifest: AuditExportManifest }

const EXPORT_BOX =
  'flex flex-col gap-1 rounded-md border border-[var(--color-border)] px-3 py-2 text-xs text-[var(--color-text-secondary)]'

/** What lets the reader check the file: its digest and the newest signed checkpoint. */
function ManifestLines({ manifest }: { manifest: AuditExportManifest }) {
  const checkpoint = checkpointLine(manifest)
  return (
    <>
      {manifest.sha256 && (
        <p className="m-0 [overflow-wrap:anywhere]">SHA-256: <code data-audit-sha256="">{manifest.sha256}</code></p>
      )}
      {checkpoint && <p className="m-0 [overflow-wrap:anywhere]" data-audit-checkpoint="">{checkpoint}</p>}
      {manifest.sha256 && <p className="m-0 text-[var(--color-text-muted)]">{AUDIT_DIGEST_HELP}</p>}
    </>
  )
}

export default function AuditTab({ projectId }: AuditTabProps) {
  const fieldId = useId()
  const { hasRole } = usePermissions()
  const { holds: canExport } = useRoleInProject('QA_LEAD', projectId, hasRole('QA_LEAD'))
  const [page, setPage] = useState(1)
  const [filters, setFilters] = useState<AuditFilterState>(EMPTY_AUDIT_FILTERS)
  const [exporting, setExporting] = useState<AuditExportFormat | null>(null)
  const [exported, setExported] = useState<ExportResult | null>(null)
  const [exportError, setExportError] = useState<string | null>(null)
  const { job, working, start: startInBackground, download: downloadAgain, resume } = useCaseExportJob(projectId, AUDIT_KINDS)
  // An export started before this visit is offered again.
  useEffect(() => { if (canExport) resume() }, [canExport, resume])
  /** The entry whose old and new values show under its row. */
  const [openEntry, setOpenEntry] = useState<string | null>(null)

  const badRange = rangeIsInvalid(filters)
  const query = auditQuery(filters)
  // A range the server would refuse is not sent: the list keeps the last good answer and the tab says why.
  const { data, error, isLoading, mutate } = useAuditLog(badRange ? { page, size: 25, entity_type: filters.entityType || undefined } : { page, size: 25, ...query })
  // The people who can appear as an actor: this project's members (All Projects has no one list).
  const { data: members } = useProjectMembers(projectId)
  const actorOptions = (members ?? [])
    .map((member) => ({ value: member.user_id, label: member.full_name || member.username }))
    .sort((a, b) => a.label.localeCompare(b.label))

  /** Any filter change starts again at page 1, and what an earlier export said no longer describes the list. */
  function change(patch: Partial<AuditFilterState>) {
    setFilters((current) => ({ ...current, ...patch }))
    setPage(1)
    setExported(null)
    setExportError(null)
  }

  async function runExport(format: AuditExportFormat) {
    if (!projectId || exporting || badRange) return
    setExporting(format)
    setExported(null)
    setExportError(null)
    try {
      const file = await testManagementService.exportAuditLog(projectId, format, query)
      const mime = AUDIT_EXPORT_FORMATS.find((option) => option.id === format)?.mime ?? 'application/octet-stream'
      downloadBlob(new Blob([file.blob], { type: mime }), file.fileName)
      setExported({ fileName: file.fileName, manifest: file.manifest })
    } catch (error) {
      const refusal = exportRefusal(await blobErrorDetail(error))
      if (refusal.code === 'export_too_large') await startInBackground('audit', format, { ...query })
      else setExportError(refusal.message ?? AUDIT_EXPORT_FAILED)
    } finally {
      setExporting(null)
    }
  }

  const entries = data?.items ?? []

  const ACTION_COLORS: Record<string, string> = {
    created:          'text-[var(--status-passed)]',
    updated:          'text-[var(--color-text)]',
    deleted:          'text-[var(--status-failed)]',
    status_changed:   'text-[var(--status-broken)]',
    review_requested: 'text-[var(--color-purple)]',
    approved:         'text-[var(--status-passed)]',
    rejected:         'text-[var(--status-failed)]',
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3" data-audit-filters="">
        <div className="flex flex-col gap-1">
          <label htmlFor={`${fieldId}-entity`} className="text-xs text-[var(--color-text-muted)]">Entity type</label>
          <select
            id={`${fieldId}-entity`}
            className="input"
            value={filters.entityType}
            onChange={(e) => change({ entityType: e.target.value })}
          >
            <option value="">All entity types</option>
            {AUDIT_ENTITY_TYPES.map((t) => (
              <option key={t} value={t}>{auditWord(t)}</option>
            ))}
          </select>
        </div>
        {/* The trigger is a little shorter than a select: stretch the column so its label lines up with the others. */}
        <div className="flex flex-col justify-between gap-1 self-stretch">
          <span className="text-xs text-[var(--color-text-muted)]">Action</span>
          <MultiSelect
            label="Action"
            options={AUDIT_ACTION_OPTIONS}
            value={filters.actions}
            onChange={(next) => change({ actions: next })}
            max={AUDIT_MAX_ACTIONS}
          />
        </div>
        {projectId && (
          <div className="flex flex-col gap-1">
            <label htmlFor={`${fieldId}-actor`} className="text-xs text-[var(--color-text-muted)]">Actor</label>
            <select
              id={`${fieldId}-actor`}
              className="input"
              value={filters.actorId}
              onChange={(e) => change({ actorId: e.target.value })}
            >
              <option value="">Anyone</option>
              {actorOptions.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>
        )}
        <div className="flex flex-col gap-1">
          <label htmlFor={`${fieldId}-from`} className="text-xs text-[var(--color-text-muted)]">From</label>
          <input
            id={`${fieldId}-from`}
            type="date"
            className="input"
            value={filters.fromDate}
            max={filters.toDate || undefined}
            onChange={(e) => change({ fromDate: e.target.value })}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${fieldId}-to`} className="text-xs text-[var(--color-text-muted)]">To</label>
          <input
            id={`${fieldId}-to`}
            type="date"
            className="input"
            value={filters.toDate}
            min={filters.fromDate || undefined}
            onChange={(e) => change({ toDate: e.target.value })}
          />
        </div>
        {hasAuditFilters(filters) && (
          <button type="button" className="btn-ghost btn-sm" data-audit-clear="" onClick={() => change(EMPTY_AUDIT_FILTERS)}>
            Clear filters
          </button>
        )}
        {canExport && (
          <div className="ml-auto flex items-center gap-2" data-audit-export="">
            <span className="text-xs text-[var(--color-text-muted)]">Export</span>
            {AUDIT_EXPORT_FORMATS.map((option) => (
              <button
                key={option.id}
                type="button"
                data-audit-export-format={option.id}
                className="btn-secondary btn-sm inline-flex items-center gap-1.5"
                disabled={!projectId || badRange || exporting !== null || isLive(job)}
                title={projectId ? AUDIT_EXPORT_HELP : AUDIT_EXPORT_NEEDS_PROJECT}
                onClick={() => void runExport(option.id)}
              >
                {exporting === option.id
                  ? <LoadingSpinner size="sm" />
                  : <Download aria-hidden="true" className="h-3.5 w-3.5" />}
                {option.label}
              </button>
            ))}
          </div>
        )}
      </div>
      {badRange && (
        <p role="alert" data-audit-range-error="" className="m-0 text-sm text-[var(--ui-danger-ink)]">{AUDIT_RANGE_TEXT}</p>
      )}
      {canExport && !projectId && (
        <p className="m-0 text-xs text-[var(--color-text-muted)]">{AUDIT_EXPORT_NEEDS_PROJECT}</p>
      )}
      {exportError && (
        <p role="alert" data-audit-export-error="" className="m-0 text-sm text-[var(--ui-danger-ink)]">{exportError}</p>
      )}
      {statusLine(job) && (
        <div role="status" data-audit-background="" className={EXPORT_BOX}>
          <p className="m-0 flex items-center gap-3 text-sm text-[var(--color-text)]">
            {isLive(job) && <LoadingSpinner size="sm" />}
            {statusLine(job)}
            {isReady(job) && (
              <button type="button" className="btn-secondary btn-sm" disabled={working} onClick={() => void downloadAgain()}>
                {BACKGROUND_DOWNLOAD_LABEL}
              </button>
            )}
          </p>
          {job && isReady(job) && <ManifestLines manifest={jobManifest(job)} />}
        </div>
      )}
      {exported && (
        <div role="status" data-audit-exported="" className={EXPORT_BOX}>
          <p className="m-0 text-sm text-[var(--color-text)]">{exportedLine(exported.manifest, exported.fileName)}</p>
          <ManifestLines manifest={exported.manifest} />
        </div>
      )}

      <div className="card p-0">
        {isLoading ? (
          <div className="flex items-center justify-center h-48"><LoadingSpinner size="lg" /></div>
        ) : error && !data ? (
          <DataUnavailable error={error} onRetry={() => { void mutate() }} />
        ) : entries.length === 0 ? (
          <EmptyState
            icon={<History className="h-10 w-10" />}
            title={hasAuditFilters(filters) ? 'No entries match the filters' : 'No audit log entries'}
            description={hasAuditFilters(filters)
              ? 'Change or clear the filters to see more of the audit trail'
              : 'All changes to test cases, plans and strategies are tracked here'}
          />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr>
                    <th className="th w-8"><span className="sr-only">Old and new values</span></th>
                    <th className="th text-left">Timestamp</th>
                    <th className="th text-left">Entity Type</th>
                    <th className="th text-left">Name</th>
                    <th className="th text-left">Action</th>
                    <th className="th text-left">Actor</th>
                    <th className="th text-left">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map(entry => {
                    const open = openEntry === entry.id
                    const link = auditLink(entry, projectId)
                    const toggle = () => setOpenEntry(open ? null : entry.id)
                    return (
                      <Fragment key={entry.id}>
                        <tr className="table-row cursor-pointer" data-audit-entry={entry.id} onClick={toggle}>
                          <td className="td pr-0">
                            <button
                              type="button"
                              className="flex text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
                              aria-expanded={open}
                              aria-label={open ? 'Hide old and new values' : 'Show old and new values'}
                              onClick={(e) => { e.stopPropagation(); toggle() }}
                            >
                              {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                            </button>
                          </td>
                          <td className="td text-[var(--color-text-muted)] whitespace-nowrap text-xs">{fmtDateTime(entry.created_at)}</td>
                          <td className="td">
                            <span className="text-xs text-[var(--color-text-muted)] capitalize">{entry.entity_type.replace(/_/g, ' ')}</span>
                          </td>
                          <td className="td max-w-xs text-xs [overflow-wrap:anywhere]" data-audit-subject="">
                            {link ? (
                              <Link className="text-[var(--color-accent-ink)] hover:underline" to={link} onClick={(e) => e.stopPropagation()}>
                                {entry.subject_name ?? 'Open'}
                              </Link>
                            ) : entry.subject_name ?? '—'}
                          </td>
                          <td className="td">
                            <span className={clsx('text-xs font-medium capitalize', ACTION_COLORS[entry.action] ?? 'text-[var(--color-text-muted)]')}>
                              {entry.action.replace(/_/g, ' ')}
                            </span>
                          </td>
                          <td className="td">
                            <div className="flex items-center gap-1.5 text-xs text-[var(--color-text-muted)]">
                              <User className="h-3.5 w-3.5" />
                              {entry.actor_name ?? entry.actor_id?.slice(0, 8) ?? 'System'}
                            </div>
                          </td>
                          <td className="td text-xs text-[var(--color-text-muted)] max-w-xs truncate">{entry.reason ?? entry.details ?? '—'}</td>
                        </tr>
                        {open && (
                          <tr>
                            <td colSpan={7} className="border-b border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-0">
                              <AuditEntryDetail entry={entry} />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
            </div>
            {data && <Pagination page={data.page} pages={data.pages} total={data.total} onChange={setPage} />}
          </>
        )}
      </div>
    </div>
  )
}
