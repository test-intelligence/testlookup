/** New Test Case: an in-page form (`ModalWrap`) above the cases list, optionally started from one of the project's templates. */
import { useId, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import ScopedLink from '@/components/ui/ScopedLink'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { useTestCaseTemplates } from '@/hooks/useTestCaseFields'
import { usePermissions } from '@/hooks/usePermissions'
import { useProjectPeople } from '@/hooks/useProjectPeople'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { CaseField, CaseTemplate, TestCaseFolder } from '@/types/test-library'
import type { TestStep } from '@/types/test-management'
import { CREATE_FAILED, applyTemplate, createBody, emptyDraft, type CreateCaseDraft } from './caseCreateModel'
import { PRIORITIES, TEST_TYPES, TITLE_TOO_SHORT } from './caseEditModel'
import CustomFieldInputs from './CustomFieldInputs'
import { fieldProblem } from './customFieldModel'
import FolderSelect from './FolderSelect'
import { NO_FOLDER_LABEL, folderById } from './folderModel'
import { ModalWrap } from './tmUi'

export interface CreateCaseFormProps {
  projectId: string
  onClose: () => void
  onCreated: () => void
  slot?: InlineSlot
  /** TM-6 L1: the project's folders (none = no Folder field) and the one the list shows. */
  folders: readonly TestCaseFolder[]
  folder: string | null
  /** TM-6 L3 / L5: whether the project has its own fields and templates on, and its fields in use. */
  fieldsEnabled?: boolean
  fields?: readonly CaseField[]
}

const NO_FIELDS: readonly CaseField[] = []
const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'
const AREA = 'input w-full h-16 resize-none'
const capitalised = (value: string) => value.charAt(0).toUpperCase() + value.slice(1)

export default function CreateCaseForm({
  projectId, onClose, onCreated, slot, folders, folder, fieldsEnabled = false, fields = NO_FIELDS,
}: CreateCaseFormProps) {
  const id = useId()
  const [draft, setDraft] = useState<CreateCaseDraft>(() => emptyDraft(folderById(folders, folder)?.id ?? ''))
  const [template, setTemplate] = useState<CaseTemplate | null>(null)
  const [saving, setSaving] = useState(false)
  const { data: templates } = useTestCaseTemplates(projectId, fieldsEnabled)
  const { isQaEngineer } = usePermissions()
  // The project's active members: who the backend accepts as an assignee.
  // It listed every user on the instance, and the pick was then dropped
  // (browser E2E pass, 2026-10-08).
  const people = useProjectPeople(projectId || null)
  const testTypes = (TEST_TYPES as readonly string[]).includes(draft.testType) ? TEST_TYPES : [...TEST_TYPES, draft.testType]

  const set = <K extends keyof CreateCaseDraft>(key: K, value: CreateCaseDraft[K]) => setDraft((was) => ({ ...was, [key]: value }))
  const numbered = (steps: TestStep[]) => steps.map((step, index) => ({ ...step, step_number: index + 1 }))
  const updateStep = (index: number, key: 'action' | 'expected_result', value: string) =>
    set('steps', draft.steps.map((step, i) => (i === index ? { ...step, [key]: value } : step)))
  const chooseTemplate = (templateId: string) => {
    const next = templates?.items.find((one) => one.id === templateId) ?? null
    setDraft((was) => applyTemplate(was, template, next, fields))
    setTemplate(next)
  }

  const handleSubmit = async () => {
    if (draft.title.trim().length < 3) { toast.error(TITLE_TOO_SHORT); return }
    const problem = fieldProblem(fields, draft.customFields)
    if (problem) { toast.error(problem); return }
    setSaving(true)
    try {
      await testManagementService.createCase(createBody(projectId, {
        ...draft,
        // Only what the lists offer: what was picked may belong to the project that was left.
        assigneeId: people.find((person) => person.id === draft.assigneeId)?.id ?? '',
        folderId: folderById(folders, draft.folderId)?.id ?? '',
      }, fields))
      toast.success('Test case created')
      onCreated()
      onClose()
    } catch (error) {
      toast.error(errorSentence(error, CREATE_FAILED))
    } finally {
      setSaving(false)
    }
  }

  return (
    <ModalWrap onClose={onClose} title="New Test Case" width="max-w-3xl" slot={slot}>
      <div className="space-y-4">
        {templates?.items.length === 0 && isQaEngineer && (
          <p className="m-0 text-xs text-[var(--color-text-muted)]">
            <ScopedLink to="/settings/test-case-fields" className="text-[var(--color-accent)] hover:underline">Add templates and your own fields</ScopedLink>
            {' '}to this form.
          </p>
        )}
        {templates && templates.items.length > 0 && (
          <div data-case-template="">
            <label htmlFor="tm-field-template" className={LABEL}>Template</label>
            <select id="tm-field-template" className="input w-full" value={template?.id ?? ''} onChange={e => chooseTemplate(e.target.value)}>
              <option value="">No template</option>
              {templates.items.map((one) => <option key={one.id} value={one.id}>{one.name}</option>)}
            </select>
            <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)] [overflow-wrap:anywhere]">
              {template?.description || 'A template fills in the form. What you have already typed stays.'}
            </p>
          </div>
        )}
        <div>
          <label htmlFor="tm-field-0" className={LABEL}>Title *</label>
          <input id="tm-field-0" className="input w-full" value={draft.title} onChange={e => set('title', e.target.value)} placeholder="Describe what this test verifies" />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor="tm-field-1" className={LABEL}>Test Type</label>
            <select id="tm-field-1" className="input w-full" value={draft.testType} onChange={e => set('testType', e.target.value)}>
              {testTypes.map(t => <option key={t} value={t}>{capitalised(t)}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="tm-field-2" className={LABEL}>Priority</label>
            <select id="tm-field-2" className="input w-full" value={draft.priority} onChange={e => set('priority', e.target.value)}>
              {PRIORITIES.map(p => <option key={p} value={p}>{capitalised(p)}</option>)}
            </select>
          </div>
        </div>
        <div>
          <label htmlFor="tm-field-3" className={LABEL}>Assignee (optional)</label>
          <select id="tm-field-3" className="input w-full" value={draft.assigneeId} onChange={e => set('assigneeId', e.target.value)}>
            <option value="">Unassigned</option>
            {people.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
          </select>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor="tm-field-4" className={LABEL}>Feature Area</label>
            <input id="tm-field-4" className="input w-full" value={draft.featureArea} onChange={e => set('featureArea', e.target.value)} placeholder="e.g. Authentication, Checkout" />
          </div>
          <div>
            <label htmlFor="tm-field-5" className={LABEL}>Suite Name</label>
            <input id="tm-field-5" className="input w-full" value={draft.suiteName} onChange={e => set('suiteName', e.target.value)} placeholder="e.g. LoginSuite, CheckoutTests" />
          </div>
        </div>
        {folders.length > 0 && (
          <div>
            <label htmlFor="tm-field-folder" className={LABEL}>Folder</label>
            <FolderSelect id="tm-field-folder" folders={folders} value={draft.folderId} onChange={(value) => set('folderId', value)} before={[{ value: '', label: NO_FOLDER_LABEL }]} />
          </div>
        )}
        <div>
          <label htmlFor="tm-field-tags" className={LABEL}>Tags</label>
          <input id="tm-field-tags" className="input w-full" value={draft.tags} onChange={e => set('tags', e.target.value)} placeholder="Comma-separated, e.g. smoke, checkout" />
        </div>
        <CustomFieldInputs
          fields={fields} drafts={draft.customFields} people={people} columns={2} labelClassName={LABEL}
          onChange={(key, value) => setDraft((was) => ({ ...was, customFields: { ...was.customFields, [key]: value } }))}
        />
        <div>
          <label htmlFor="tm-field-6" className={LABEL}>Objective</label>
          <textarea id="tm-field-6" className={AREA} value={draft.objective} onChange={e => set('objective', e.target.value)} placeholder="What is the goal of this test?" />
        </div>
        <div>
          <label htmlFor="tm-field-7" className={LABEL}>Preconditions</label>
          <textarea id="tm-field-7" className={AREA} value={draft.preconditions} onChange={e => set('preconditions', e.target.value)} placeholder="Required state before executing" />
        </div>

        {/* Steps editor */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <span id={`${id}-steps`} className="text-xs text-[var(--color-text-muted)]">Test Steps</span>
            <button
              onClick={() => set('steps', [...draft.steps, { step_number: draft.steps.length + 1, action: '', expected_result: '' }])}
              className="text-xs text-[var(--color-text)] hover:text-[var(--color-text-secondary)] flex items-center gap-1"
            >
              <Plus className="h-3 w-3" /> Add Step
            </button>
          </div>
          <div className="space-y-2" role="group" aria-labelledby={`${id}-steps`}>
            {draft.steps.map((step, i) => (
              <div key={i} className="flex gap-2 items-start bg-[var(--color-bg-secondary)] rounded-lg p-2">
                <span className="text-xs text-[var(--color-text-muted)] w-6 mt-2 flex-shrink-0">#{i + 1}</span>
                <div className="flex-1 grid grid-cols-2 gap-2">
                  <input className="input text-xs" value={step.action} onChange={e => updateStep(i, 'action', e.target.value)} placeholder="Action" />
                  <input className="input text-xs" value={step.expected_result} onChange={e => updateStep(i, 'expected_result', e.target.value)} placeholder="Expected result" />
                </div>
                {draft.steps.length > 1 && (
                  <button
                    onClick={() => set('steps', numbered(draft.steps.filter((_, index) => index !== i)))}
                    className="text-[var(--color-text-faint)] hover:text-[var(--ui-danger)] mt-2"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>

        <div>
          <label htmlFor="tm-field-8" className={LABEL}>Overall Expected Result</label>
          <textarea id="tm-field-8" className={AREA} value={draft.expectedResult} onChange={e => set('expectedResult', e.target.value)} placeholder="Overall expected outcome" />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor="tm-field-9" className={LABEL}>Test Data</label>
            <textarea id="tm-field-9" className={AREA} value={draft.testData} onChange={e => set('testData', e.target.value)} placeholder="Test data or data setup notes" />
          </div>
          <div>
            <label htmlFor="tm-field-10" className={LABEL}>Estimated Duration (min)</label>
            <input id="tm-field-10" className="input w-full" type="number" min="1" step="1" value={draft.estimatedDuration} onChange={e => set('estimatedDuration', e.target.value)} placeholder="e.g. 5" />
          </div>
        </div>

        <div className="flex justify-end gap-3 pt-2 border-t border-[var(--color-border)]">
          <button onClick={onClose} className="btn-secondary">Cancel</button>
          <button onClick={handleSubmit} disabled={saving} className="btn-primary flex items-center gap-2">
            {saving && <LoadingSpinner size="sm" />}
            {saving ? 'Saving…' : 'Create Test Case'}
          </button>
        </div>
      </div>
    </ModalWrap>
  )
}
