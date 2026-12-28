/** What a new test case can start from. A QA engineer adds, edits and deletes the templates, one open form at a time. */
import { Fragment, useState } from 'react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Panel } from '@/components/ui/PanelHeader'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import InlineRowSection from '@/components/ui/inPage/InlineRowSection'
import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { refreshTestCaseFields } from '@/hooks/useTestCaseFields'
import { activeFields } from '@/pages/test-management/customFieldModel'
import { errorSentence } from '@/services/testCaseEditingService'
import { testCaseFieldsService } from '@/services/testCaseFieldsService'
import type { CaseFieldList, CaseTemplate, CaseTemplateList } from '@/types/test-library'
import { NO_TEMPLATES, TEMPLATES_ERROR, TEMPLATES_TITLE, filledInText, templateBody, type TemplateForm as Form } from './caseFieldsModel'
import { ACTION, DANGER_ACTION } from './FieldsPanel'
import TemplateForm from './TemplateForm'

type SlotKey = 'add' | `edit:${string}`

export default function TemplatesPanel({ projectId, canEdit, list: data, fieldList, failed, onRetry }: {
  projectId: string
  canEdit: boolean
  /** Undefined while it is read, or when that failed. */
  list: CaseTemplateList | undefined
  /** The project's own fields: a template can hold a value of each in use. */
  fieldList: CaseFieldList | undefined
  failed: boolean
  onRetry: () => void
}) {
  const fields = activeFields(fieldList?.items)
  const slot = useInlineSlot<SlotKey>()
  const [deleting, setDeleting] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<{ id: string; message: string } | null>(null)
  const templates = data?.items ?? []
  const full = Boolean(data) && templates.length >= (data?.max_templates ?? 0)

  const save = async (template: CaseTemplate | null, form: Form) => {
    const body = templateBody(form, fields)
    if (template) await testCaseFieldsService.updateTemplate(template.id, body)
    else await testCaseFieldsService.createTemplate(projectId, body)
    slot.close()
    await refreshTestCaseFields()
  }
  const remove = async (template: CaseTemplate) => {
    setBusy(true)
    setRefusal(null)
    try {
      await testCaseFieldsService.removeTemplate(template.id)
      setDeleting(null)
      await refreshTestCaseFields()
    } catch (err) {
      setRefusal({ id: template.id, message: errorSentence(err, 'The template could not be deleted.') })
    } finally {
      setBusy(false)
    }
  }
  const open = (key: SlotKey) => {
    setDeleting(null)
    setRefusal(null)
    slot.open(key)
  }

  // A form needs the fields it is to show: it opens once they are read.
  const addButton = canEdit && data && fieldList ? (
    <button
      type="button" className="btn-primary btn-sm" disabled={full} onClick={() => open('add')}
      title={full ? `A project has at most ${data.max_templates} templates.` : undefined}
    >
      Add template
    </button>
  ) : undefined
  const columns = canEdit ? 3 : 2

  return (
    <Panel title={TEMPLATES_TITLE} actions={addButton} data-testid="case-templates-panel">
      {canEdit && slot.openKey === 'add' && (
        <div className="border-b border-[var(--color-border)] p-4">
          <TemplateForm projectId={projectId} template={null} fields={fields} slot={slot} onSave={(form) => save(null, form)} />
        </div>
      )}
      {failed && !data ? (
        <div className="space-y-2 p-4" role="alert">
          <p className="m-0 text-sm font-medium text-[var(--color-text)]">{TEMPLATES_ERROR}</p>
          <button type="button" className="btn-secondary btn-sm" onClick={onRetry}>Retry</button>
        </div>
      ) : !data ? (
        <div className="flex justify-center py-10"><LoadingSpinner size="lg" /></div>
      ) : templates.length === 0 ? (
        <p className="m-0 p-4 text-sm text-[var(--color-text-muted)]" data-case-templates-empty="">{NO_TEMPLATES}</p>
      ) : (
        <Table density="dense" className="table-fixed" aria-label={TEMPLATES_TITLE} data-case-templates="">
          <colgroup>
            <col />
            <col className="w-[260px]" />
            {canEdit && <col className="w-[128px]" />}
          </colgroup>
          <thead>
            <tr>
              <Th>Template</Th>
              <Th>Fills in</Th>
              {canEdit && <Th>Actions</Th>}
            </tr>
          </thead>
          <tbody>
            {templates.map((template) => (
              <Fragment key={template.id}>
                <Tr interactive={false} data-case-template-row={template.name}>
                  <Td className="break-words align-top">
                    <div className="font-medium text-[var(--color-text)]">{template.name}</div>
                    {template.description && <div className="text-xs text-[var(--color-text-muted)]">{template.description}</div>}
                  </Td>
                  <Td className="break-words align-top text-xs">{filledInText(template, fields) || '—'}</Td>
                  {canEdit && (
                    <Td className="align-top">
                      <div className="flex items-center gap-3">
                        <button
                          type="button" className={ACTION} disabled={!fieldList} aria-label={`Edit ${template.name}`}
                          onClick={() => open(`edit:${template.id}`)}
                        >
                          Edit
                        </button>
                        <button
                          type="button" className={DANGER_ACTION} aria-label={`Delete ${template.name}`}
                          onClick={() => slot.guard(() => { slot.close(); setRefusal(null); setDeleting(template.id) })}
                        >
                          Delete
                        </button>
                      </div>
                    </Td>
                  )}
                </Tr>
                {canEdit && slot.openKey === `edit:${template.id}` && (
                  <InlineRowSection colSpan={columns}>
                    <TemplateForm projectId={projectId} template={template} fields={fields} slot={slot} onSave={(form) => save(template, form)} />
                  </InlineRowSection>
                )}
                {canEdit && deleting === template.id && (
                  <InlineRowSection colSpan={columns}>
                    <InlineConfirm
                      message={<>Delete <strong>{template.name}</strong>? Test cases made from it stay as they are.</>} confirmLabel="Delete"
                      tone="danger" busy={busy} onConfirm={() => void remove(template)} onCancel={() => setDeleting(null)}
                    />
                  </InlineRowSection>
                )}
                {refusal?.id === template.id && (
                  <InlineRowSection colSpan={columns}>
                    <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{refusal.message}</p>
                  </InlineRowSection>
                )}
              </Fragment>
            ))}
          </tbody>
        </Table>
      )}
    </Panel>
  )
}
