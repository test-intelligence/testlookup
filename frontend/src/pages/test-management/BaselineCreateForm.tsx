/**
 * New baseline (TM-3 V3): a name, a release if there is one, and what to
 * freeze: the test cases some filters select, one suite, one folder, or a test plan. The
 * form says how many cases that is before anything is saved, and a refusal is
 * shown here in the server's sentence. In a project that requires electronic
 * signatures (TM-4 A5) the one who creates it signs the cases it counted.
 */
import { useId, useMemo, useState } from 'react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import MultiSelect from '@/components/ui/MultiSelect'
import SignatureFields from '@/components/testManagement/SignatureFields'
import { useSigning } from '@/components/testManagement/useSigning'
import { useFeatureEnabled } from '@/hooks/useFeatureFlags'
import { useProjectPeople } from '@/hooks/useProjectPeople'
import { useReleases } from '@/hooks/useReleases'
import { useTestCaseFields } from '@/hooks/useTestCaseFields'
import { useTestCaseFolders } from '@/hooks/useTestCaseFolders'
import { useLibraryHealth } from '@/hooks/useTestLibrary'
import { refreshBaselines, useBaselinePreview, useBaselines, useTestPlans } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import { testManagementService } from '@/services/testManagementService'
import type { TestBaselineDetail, TestBaselineSourceKind } from '@/types/test-management'
import { LIFECYCLE_STATUS_OPTIONS } from '@/utils/testCaseLifecycleUi'
import { CASE_FILTER_PRIORITIES, CASE_TYPE_OPTIONS } from './caseFilterState'
import CustomFieldFilter, { FieldFilterChips } from './CustomFieldFilter'
import { activeFields } from './customFieldModel'
import FolderSelect from './FolderSelect'
import { SUBFOLDERS_LABEL } from './folderModel'
import { INITIAL_SOURCE, SOURCE_OPTIONS, SOURCE_WORDS, count, previewLine, sourceOf, type BaselineSourceState } from './baselinesModel'
import { ModalWrap } from './tmUi'

const PRIORITY_OPTIONS = CASE_FILTER_PRIORITIES.map((value) => ({ value, label: value.charAt(0).toUpperCase() + value.slice(1) }))
const LABEL = 'block text-xs text-[var(--color-text-muted)] mb-1'

interface BaselineCreateFormProps {
  projectId: string
  /** The baseline the new one replaces, when the form was opened from it. */
  replaces?: { id: string; name: string } | null
  onClose: () => void
  onCreated: (baseline: TestBaselineDetail) => void
}

export default function BaselineCreateForm({ projectId, replaces = null, onClose, onCreated }: BaselineCreateFormProps) {
  const id = useId()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [releaseId, setReleaseId] = useState('')
  const [replacesId, setReplacesId] = useState(replaces?.id ?? '')
  const [source, setSource] = useState<BaselineSourceState>(INITIAL_SOURCE)
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  const { data: releases } = useReleases()
  const { data: health } = useLibraryHealth(projectId)
  const { data: plans } = useTestPlans({ size: 100 })
  const { data: existing } = useBaselines(projectId, 1, 200)
  const foldersOn = useFeatureEnabled('test_case_folders')
  const { data: folders } = useTestCaseFolders(projectId, foldersOn)
  const folderItems = folders?.items ?? []
  const fieldsOn = useFeatureEnabled('test_case_custom_fields')
  const { data: fieldList } = useTestCaseFields(projectId, fieldsOn)
  const fields = useMemo(() => activeFields(fieldList?.items), [fieldList])
  const people = useProjectPeople(fields.some((field) => field.type === 'user') ? projectId : null)
  const wanted = sourceOf(source)
  const preview = useBaselinePreview(projectId, wanted)
  const signing = useSigning(projectId, 'create')

  const replaceable = (existing?.items ?? []).filter((baseline) => !baseline.superseded_by_id)
  const change = (patch: Partial<BaselineSourceState>) => {
    setSource((current) => ({ ...current, ...patch }))
    setRefusal(null)
  }
  const ready = Boolean(name.trim()) && Boolean(wanted) && (preview.data?.count ?? 0) > 0 && !preview.isLoading && signing.ready

  async function submit() {
    if (!wanted || !ready || saving) return
    setSaving(true)
    setRefusal(null)
    try {
      const made = await testManagementService.createBaseline({
        project_id: projectId,
        name: name.trim(),
        description: description.trim() || undefined,
        release_id: releaseId || undefined,
        supersedes_id: replacesId || undefined,
        source: wanted,
        ...(signing.signature ? { signature: signing.signature, expected_digest: preview.data?.content_digest } : {}),
      })
      toast.success(`${count(made.item_count, 'test case')} frozen in ${made.name}`)
      void refreshBaselines()
      onCreated(made)
    } catch (error) {
      setRefusal(errorSentence(error, 'The baseline could not be created. Try again.'))
      if (signing.required) {
        signing.settled()
        // The cases may have changed after they were counted: the number shown is the one signed next.
        await preview.mutate().catch(() => undefined)
      }
      setSaving(false)
    }
  }

  return (
    <ModalWrap title="New baseline" onClose={onClose} width="max-w-3xl">
      <div className="space-y-4" data-baseline-form="">
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor={`${id}-name`} className={LABEL}>Name *</label>
            <input
              id={`${id}-name`} className="input w-full" maxLength={200} value={name} placeholder="e.g. Release 2.4"
              onChange={(e) => { setName(e.target.value); setRefusal(null) }}
            />
          </div>
          <div>
            <label htmlFor={`${id}-release`} className={LABEL}>Release (optional)</label>
            <select id={`${id}-release`} className="input w-full" value={releaseId} onChange={(e) => setReleaseId(e.target.value)}>
              <option value="">No release</option>
              {(releases?.items ?? []).map((release) => <option key={release.id} value={release.id}>{release.name}</option>)}
            </select>
          </div>
        </div>
        <div>
          <label htmlFor={`${id}-description`} className={LABEL}>Description (optional)</label>
          <textarea
            id={`${id}-description`} className="input w-full h-16 resize-none" maxLength={2000} value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label htmlFor={`${id}-source`} className={LABEL}>What to freeze</label>
            <select
              id={`${id}-source`} className="input w-full" value={source.kind}
              onChange={(e) => change({ kind: e.target.value as TestBaselineSourceKind })}
            >
              {SOURCE_OPTIONS.filter((option) => option.value !== 'folder' || folderItems.length > 0).map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </div>
          {source.kind === 'suite' && (
            <div>
              <label htmlFor={`${id}-suite`} className={LABEL}>Suite</label>
              <select id={`${id}-suite`} className="input w-full" value={source.suite} onChange={(e) => change({ suite: e.target.value })}>
                <option value="">Choose a suite</option>
                {(health?.suite_names ?? []).map((suite) => <option key={suite} value={suite}>{suite}</option>)}
              </select>
            </div>
          )}
          {source.kind === 'folder' && (
            <div>
              <label htmlFor={`${id}-folder`} className={LABEL}>Folder</label>
              <FolderSelect
                id={`${id}-folder`} folders={folderItems} value={source.folder} onChange={(folder) => change({ folder })}
                before={[{ value: '', label: 'Choose a folder' }]}
              />
              <label className="mt-1.5 flex items-center gap-1.5 text-xs text-[var(--color-text-secondary)]">
                <input type="checkbox" checked={source.subfolders} onChange={(e) => change({ subfolders: e.target.checked })} />
                {SUBFOLDERS_LABEL}
              </label>
            </div>
          )}
          {source.kind === 'plan' && (
            <div>
              <label htmlFor={`${id}-plan`} className={LABEL}>Test plan</label>
              <select id={`${id}-plan`} className="input w-full" value={source.planId} onChange={(e) => change({ planId: e.target.value })}>
                <option value="">Choose a plan</option>
                {(plans?.items ?? []).map((plan) => <option key={plan.id} value={plan.id}>{plan.name}</option>)}
              </select>
            </div>
          )}
        </div>
        {source.kind === 'plan' ? (
          <p className="m-0 text-xs text-[var(--color-text-muted)]">
            Every test case in the plan is frozen at the version the plan is pinned to.
          </p>
        ) : (
          <div className="flex flex-wrap items-center gap-2" data-baseline-filters="">
            <MultiSelect label="Status" options={LIFECYCLE_STATUS_OPTIONS} value={source.statuses} onChange={(statuses) => change({ statuses })} />
            <MultiSelect label="Type" options={[...CASE_TYPE_OPTIONS]} value={source.types} onChange={(types) => change({ types })} />
            <MultiSelect label="Priority" options={PRIORITY_OPTIONS} value={source.priorities} onChange={(priorities) => change({ priorities })} />
            <select
              className="input w-auto" aria-label="Automation" value={source.automation}
              onChange={(e) => change({ automation: e.target.value })}
            >
              <option value="">Automated or not</option>
              <option value="automated">Automated</option>
              <option value="not_automated">Not automated</option>
            </select>
            {fields.length > 0 && (
              <CustomFieldFilter fields={fields} people={people} filters={source.customFields} onChange={(customFields) => change({ customFields })} />
            )}
            {source.customFields.length > 0 && (
              <div className="flex w-full flex-wrap items-center gap-2">
                <FieldFilterChips fields={fields} people={people} filters={source.customFields} onChange={(customFields) => change({ customFields })} />
              </div>
            )}
          </div>
        )}
        {(replaceable.length > 0 || replaces) && (
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label htmlFor={`${id}-replaces`} className={LABEL}>Replaces (optional)</label>
              <select id={`${id}-replaces`} className="input w-full" value={replacesId} onChange={(e) => { setReplacesId(e.target.value); setRefusal(null) }}>
                <option value="">Nothing</option>
                {replaces && !replaceable.some((baseline) => baseline.id === replaces.id) && (
                  <option value={replaces.id}>{replaces.name}</option>
                )}
                {replaceable.map((baseline) => <option key={baseline.id} value={baseline.id}>{baseline.name}</option>)}
              </select>
            </div>
          </div>
        )}
        <p role="status" className="m-0 min-h-5 text-sm text-[var(--color-text)]" data-baseline-preview="">
          {!wanted
            ? <span className="text-[var(--color-text-muted)]">Choose the {SOURCE_WORDS[source.kind]} to see how many test cases will be frozen.</span>
            : preview.error
              ? <span className="text-[var(--ui-danger-ink)]">{errorSentence(preview.error, 'The number of test cases could not be read.')}</span>
              : preview.data
                ? previewLine(preview.data)
                : <span className="text-[var(--color-text-muted)]">Counting test cases…</span>}
        </p>
        <SignatureFields signing={signing} disabled={saving} onEnter={() => void submit()} className="mt-4" />
        {refusal && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]" data-baseline-refusal="">{refusal}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="button" className="btn-primary flex items-center gap-2" onClick={() => void submit()} disabled={!ready || saving}>
            {saving && <LoadingSpinner size="sm" />} Create baseline
          </button>
        </div>
      </div>
    </ModalWrap>
  )
}
