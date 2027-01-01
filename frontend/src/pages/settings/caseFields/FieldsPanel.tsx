/**
 * The project's own test case fields, in the order the forms show them. A QA
 * lead adds, edits, orders and removes them, one open form at a time.
 *
 * Widths (CI's DejaVu Sans): the 730 px settings panel at 1280 holds Field (the rest) · Type 120 ("Multiple choice") ·
 * Test cases 96 · Actions 96 under `table-fixed`; a long name wraps inside its column.
 */
import { Fragment, useState } from 'react'
import { ArrowDown, ArrowUp } from 'lucide-react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Panel } from '@/components/ui/PanelHeader'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import InlineRowSection from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { refreshTestCaseFields } from '@/hooks/useTestCaseFields'
import { activeFields, fieldTypeLabel } from '@/pages/test-management/customFieldModel'
import { errorSentence } from '@/services/testCaseEditingService'
import { testCaseFieldsService } from '@/services/testCaseFieldsService'
import type { CaseField, CaseFieldList } from '@/types/test-library'
import {
  FIELDS_ERROR, FIELDS_TITLE, NO_FIELDS, casesWithValue, fieldCreateBody, fieldUpdateBody, movedOrder, removeText,
  type FieldForm as Form,
} from './caseFieldsModel'
import FieldForm from './FieldForm'

export const ACTION = 'block text-left text-xs font-medium text-[var(--color-accent-ink)] hover:underline disabled:opacity-50'
export const DANGER_ACTION = 'block text-left text-xs font-medium text-[var(--ui-danger-ink)] hover:underline disabled:opacity-50'
const MOVE = 'inline-flex h-6 w-6 items-center justify-center rounded-md text-[var(--color-text-secondary)] ' +
  'hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text)] disabled:opacity-30 disabled:pointer-events-none'

type SlotKey = 'add' | `edit:${string}`

export default function FieldsPanel({ projectId, canEdit, list: data, failed, onRetry }: {
  projectId: string
  canEdit: boolean
  /** Undefined while it is read, or when that failed. */
  list: CaseFieldList | undefined
  failed: boolean
  onRetry: () => void
}) {
  const slot = useInlineSlot<SlotKey>()
  const [removing, setRemoving] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<{ id: string; message: string } | null>(null)
  const fields = activeFields(data?.items)
  const removed = (data?.items ?? []).filter((field) => field.removed)
  const full = Boolean(data) && fields.length >= (data?.max_fields ?? 0)

  const save = async (field: CaseField | null, form: Form) => {
    if (field) {
      const change = fieldUpdateBody(field, form)
      if (Object.keys(change).length > 0) await testCaseFieldsService.update(field.id, change)
    } else {
      await testCaseFieldsService.create(projectId, fieldCreateBody(form))
    }
    slot.close()
    await refreshTestCaseFields()
  }

  const act = async (id: string, send: () => Promise<unknown>, fallback: string) => {
    setBusy(true)
    setRefusal(null)
    try {
      await send()
      setRemoving(null)
      await refreshTestCaseFields()
    } catch (err) {
      setRefusal({ id, message: errorSentence(err, fallback) })
    } finally {
      setBusy(false)
    }
  }
  const move = (field: CaseField, by: -1 | 1) => (
    act(field.id, () => testCaseFieldsService.reorder(projectId, movedOrder(fields, field.id, by)), 'The order could not be changed.')
  )
  const open = (key: SlotKey) => {
    setRemoving(null)
    setRefusal(null)
    slot.open(key)
  }

  const addButton = canEdit && data ? (
    <button
      type="button" className="btn-primary btn-sm" disabled={full} onClick={() => open('add')}
      title={full ? `A project has at most ${data.max_fields} fields. Remove one first.` : undefined}
    >
      Add field
    </button>
  ) : undefined
  const columns = canEdit ? 4 : 3
  const refused = (id: string) => refusal?.id === id && (
    <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal.message}</p>
  )

  return (
    <Panel title={FIELDS_TITLE} actions={addButton} data-testid="case-fields-panel">
      {canEdit && slot.openKey === 'add' && (
        <div className="border-b border-[var(--color-border)] p-4">
          <FieldForm field={null} slot={slot} onSave={(form) => save(null, form)} />
        </div>
      )}
      {failed && !data ? (
        <div className="space-y-2 p-4" role="alert">
          <p className="m-0 text-sm font-medium text-[var(--color-text)]">{FIELDS_ERROR}</p>
          <button type="button" className="btn-secondary btn-sm" onClick={onRetry}>Retry</button>
        </div>
      ) : !data ? (
        <div className="flex justify-center py-10"><LoadingSpinner size="lg" /></div>
      ) : fields.length === 0 ? (
        <p className="m-0 p-4 text-sm text-[var(--color-text-muted)]" data-case-fields-empty="">{NO_FIELDS}</p>
      ) : (
        <Table density="dense" className="table-fixed" aria-label={FIELDS_TITLE} data-case-fields="">
          <colgroup>
            <col />
            <col className="w-[120px]" />
            <col className="w-[124px]" />
            {canEdit && <col className="w-[190px]" />}
          </colgroup>
          <thead>
            <tr>
              <Th>Field</Th>
              <Th>Type</Th>
              <Th className="whitespace-nowrap">Test cases</Th>
              {canEdit && <Th>Actions</Th>}
            </tr>
          </thead>
          <tbody>
            {fields.map((field, index) => (
              <Fragment key={field.id}>
                <Tr interactive={false} data-case-field-row={field.key}>
                  <Td className="break-words align-top">
                    <div className="font-medium text-[var(--color-text)]">
                      {field.name}
                      {field.required && (
                        <span className="ml-2 rounded-full border border-[var(--color-border-light)] bg-[var(--color-bg-hover)] px-1.5 py-0.5 text-2xs font-semibold text-[var(--color-text-secondary)]">
                          Required
                        </span>
                      )}
                    </div>
                    {field.options.length > 0 && <div className="text-xs text-[var(--color-text-secondary)]">{field.options.join(', ')}</div>}
                    {field.help_text && <div className="text-xs text-[var(--color-text-muted)]">{field.help_text}</div>}
                  </Td>
                  <Td className="break-words align-top">{fieldTypeLabel(field.type)}</Td>
                  <Td className="align-top tabular-nums">{casesWithValue(field)}</Td>
                  {canEdit && (
                    <Td className="align-top">
                      <div className="flex items-center gap-3">
                        <div className="-ml-1.5 flex shrink-0">
                          <button
                            type="button" className={MOVE} title="Move up" aria-label={`Move ${field.name} up`}
                            disabled={busy || index === 0} onClick={() => void move(field, -1)}
                          >
                            <ArrowUp aria-hidden="true" className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button" className={MOVE} title="Move down" aria-label={`Move ${field.name} down`}
                            disabled={busy || index === fields.length - 1} onClick={() => void move(field, 1)}
                          >
                            <ArrowDown aria-hidden="true" className="h-3.5 w-3.5" />
                          </button>
                        </div>
                        <button type="button" className={ACTION} aria-label={`Edit ${field.name}`} onClick={() => open(`edit:${field.id}`)}>Edit</button>
                        <button
                          type="button" className={DANGER_ACTION} aria-label={`Remove ${field.name}`}
                          onClick={() => slot.guard(() => { slot.close(); setRefusal(null); setRemoving(field.id) })}
                        >
                          Remove
                        </button>
                      </div>
                    </Td>
                  )}
                </Tr>
                {canEdit && slot.openKey === `edit:${field.id}` && (
                  <InlineRowSection colSpan={columns}><FieldForm field={field} slot={slot} onSave={(form) => save(field, form)} /></InlineRowSection>
                )}
                {canEdit && removing === field.id && (
                  <InlineRowSection colSpan={columns}>
                    <InlineConfirm
                      message={<>Remove <strong>{field.name}</strong>? {removeText(field)}</>} confirmLabel="Remove" tone="danger" busy={busy}
                      onConfirm={() => void act(field.id, () => testCaseFieldsService.remove(field.id), 'The field could not be removed.')}
                      onCancel={() => setRemoving(null)}
                    />
                  </InlineRowSection>
                )}
                {refusal?.id === field.id && <InlineRowSection colSpan={columns}>{refused(field.id)}</InlineRowSection>}
              </Fragment>
            ))}
          </tbody>
        </Table>
      )}
      {removed.length > 0 && (
        <div className="border-t border-[var(--color-border)] px-4 py-3" data-case-fields-removed="">
          <h3 className="m-0 text-xs font-semibold text-[var(--color-text-muted)]">Removed fields</h3>
          <ul className="m-0 mt-1 flex list-none flex-col gap-1 p-0 text-sm">
            {removed.map((field) => (
              <li key={field.id}>
                <div className="flex items-baseline gap-3">
                  <span className="min-w-0 text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">{field.name}</span>
                  <span className="shrink-0 text-xs text-[var(--color-text-muted)]">{fieldTypeLabel(field.type)}</span>
                  {canEdit && (
                    <button
                      type="button" className={`${ACTION} ml-auto shrink-0`} disabled={busy} aria-label={`Bring back ${field.name}`}
                      onClick={() => void act(field.id, () => testCaseFieldsService.update(field.id, { removed: false }), 'The field could not be brought back.')}
                    >
                      Bring back
                    </button>
                  )}
                </div>
                {refused(field.id)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  )
}
