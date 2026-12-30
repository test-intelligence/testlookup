/**
 * The Audit tab (under More ▾ since UX redesign P4): the test-management
 * audit trail, newest first.
 *
 * TM-4 A1: the filters — entity type, action (several), who did it and a day
 * range — narrow the list on the server. TM-4 A2: a QA lead (or an admin)
 * with one project chosen can export what the filters select as CSV or JSON;
 * the tab then states what the file holds (the count, the SHA-256 digest and
 * the newest signed checkpoint), read from the response headers. A refusal
 * (more than 50,000 entries) is shown here in the server's sentence.
 *
 * The export is asked for only by a role the server allows (a lower role is
 * not offered the buttons, so it never meets a 403).
 */
import { useId, useState } from 'react'
import { Download, History, User } from 'lucide-react'
import { clsx } from 'clsx'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import MultiSelect from '@/components/ui/MultiSelect'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { usePermissions } from '@/hooks/usePermissions'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import { useAuditLog } from '@/hooks/useTestManagement'
import { useProjectMembers } from '@/hooks/useUserManagement'
import {
  blobErrorSentence,
  testManagementService,
  type AuditExportFormat,
  type AuditExportManifest,
} from '@/services/testManagementService'
import { downloadBlob } from '@/utils/download'
import {
  AUDIT_ACTION_OPTIONS,
  AUDIT_DIGEST_HELP,
  AUDIT_ENTITY_TYPES,
  AUDIT_EXPORT_FAILED,
  AUDIT_EXPORT_FORMATS,
  AUDIT_EXPORT_HELP,
  AUDIT_EXPORT_NEEDS_PROJECT,
  AUDIT_MAX_ACTIONS,
  AUDIT_RANGE_TEXT,
  EMPTY_AUDIT_FILTERS,
  auditQuery,
  auditWord,
  checkpointLine,
  exportedLine,
  hasAuditFilters,
  rangeIsInvalid,
  type AuditFilterState,
} from './auditTabModel'
import { fmtDateTime } from './format'

interface AuditTabProps { projectId: string | null }

interface ExportResult { fileName: string; manifest: AuditExportManifest }

export default function AuditTab({ projectId }: AuditTabProps) {
  const fieldId = useId()
  const { hasRole } = usePermissions()
  const { holds: canExport } = useRoleInProject('QA_LEAD', projectId, hasRole('QA_LEAD'))
  const [page, setPage] = useState(1)
  const [filters, setFilters] = useState<AuditFilterState>(EMPTY_AUDIT_FILTERS)
  const [exporting, setExporting] = useState<AuditExportFormat | null>(null)
  const [exported, setExported] = useState<ExportResult | null>(null)
  const [exportError, setExportError] = useState<string | null>(null)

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
      setExportError(await blobErrorSentence(error, AUDIT_EXPORT_FAILED))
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
                disabled={!projectId || badRange || exporting !== null}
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
      {exported && (
        <div role="status" data-audit-exported="" className="flex flex-col gap-1 rounded-md border border-[var(--color-border)] px-3 py-2 text-xs text-[var(--color-text-secondary)]">
          <p className="m-0 text-sm text-[var(--color-text)]">{exportedLine(exported.manifest, exported.fileName)}</p>
          {exported.manifest.sha256 && (
            <p className="m-0 [overflow-wrap:anywhere]">
              SHA-256: <code data-audit-sha256="">{exported.manifest.sha256}</code>
            </p>
          )}
          {checkpointLine(exported.manifest) && (
            <p className="m-0 [overflow-wrap:anywhere]" data-audit-checkpoint="">{checkpointLine(exported.manifest)}</p>
          )}
          {exported.manifest.sha256 && <p className="m-0 text-[var(--color-text-muted)]">{AUDIT_DIGEST_HELP}</p>}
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
              <Table>
                <thead>
                  <tr>
                    <Th className="text-left">Timestamp</Th>
                    <Th className="text-left">Entity Type</Th>
                    <Th className="text-left">Record</Th>
                    <Th className="text-left">Action</Th>
                    <Th className="text-left">Actor</Th>
                    <Th className="text-left">Details</Th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map(entry => (
                    <tr key={entry.id} className="table-row">
                      <td className="td text-[var(--color-text-muted)] whitespace-nowrap text-xs">{fmtDateTime(entry.created_at)}</td>
                      <td className="td">
                        <span className="text-xs text-[var(--color-text-muted)] capitalize">{entry.entity_type.replace(/_/g, ' ')}</span>
                      </td>
                      <td className="td text-xs [overflow-wrap:anywhere]">
                        <code>{entry.entity_id}</code>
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
                      <td className="td text-xs text-[var(--color-text-muted)] max-w-xs [overflow-wrap:anywhere]">
                        {entry.details || (() => {
                          const fields = [...new Set([...Object.keys(entry.old_values ?? {}), ...Object.keys(entry.new_values ?? {})])]
                          return fields.length ? `Changed fields: ${fields.map(field => field.replace(/_/g, ' ')).join(', ')}` : 'No change details recorded'
                        })()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            </div>
            {data && <Pagination page={data.page} pages={data.pages} total={data.total} onChange={setPage} />}
          </>
        )}
      </div>
    </div>
  )
}
