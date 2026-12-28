/**
 * Settings › Project › Test case fields (TM-6 L3 / L5): `/settings/test-case-fields`.
 *
 * One project's own test case fields and its case templates (All Projects shows the project prompt). Everyone reads
 * both; a QA lead changes the fields and a QA engineer the templates, by their role in this project. Every form opens
 * in the page, and a refusal is said where it happened.
 */
import { useMemo } from 'react'
import { helpTopicParam } from '@/components/help/helpTopics'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import PageHeader from '@/components/ui/PageHeader'
import ProjectRequiredEmptyState from '@/components/ui/ProjectRequiredEmptyState'
import { useFeatureEnabled, useFeatureFlagStatus } from '@/hooks/useFeatureFlags'
import { usePermissions } from '@/hooks/usePermissions'
import { useRoleInProject } from '@/hooks/useRoleInProject'
import { useTestCaseFields, useTestCaseTemplates } from '@/hooks/useTestCaseFields'
import { CaseContentContext } from '@/pages/test-management/caseContent'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { FLAG_OFF, PAGE_SUBTITLE, PAGE_TITLE, PROJECT_PROMPT } from './caseFields/caseFieldsModel'
import FieldsPanel from './caseFields/FieldsPanel'
import TemplatesPanel from './caseFields/TemplatesPanel'

const HELP_TOPIC = helpTopicParam('/settings/test-case-fields')

export default function TestCaseFieldsPage() {
  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const projectId = activeProjectId && activeProjectId !== ALL_PROJECTS_ID ? activeProjectId : null
  return (
    <div className="space-y-4">
      <PageHeader compact title={PAGE_TITLE} subtitle={PAGE_SUBTITLE} helpTopic={HELP_TOPIC} />
      {projectId
        ? <FieldsAndTemplates key={projectId} projectId={projectId} />
        : <ProjectRequiredEmptyState description={PROJECT_PROMPT} />}
    </div>
  )
}

function FieldsAndTemplates({ projectId }: { projectId: string }) {
  const { isQaLead, isQaEngineer } = usePermissions()
  const lead = useRoleInProject('QA_LEAD', projectId, isQaLead)
  const engineer = useRoleInProject('QA_ENGINEER', projectId, isQaEngineer)
  const enabled = useFeatureFlagStatus('test_case_custom_fields')
  // A template can hold shared steps; it holds no files.
  const sharedSteps = useFeatureEnabled('test_case_shared_steps')
  const content = useMemo(() => ({ sharedSteps, files: false }), [sharedSteps])
  const fields = useTestCaseFields(projectId, enabled === true, true)
  const templates = useTestCaseTemplates(projectId, enabled === true)

  if (enabled === undefined) return <div className="flex justify-center py-10"><LoadingSpinner size="lg" /></div>
  if (!enabled) return <p className="card m-0 text-sm text-[var(--color-text-muted)]" data-case-fields-off="">{FLAG_OFF}</p>
  return (
    <div className="space-y-4" data-test-case-fields="">
      <FieldsPanel
        projectId={projectId} canEdit={lead.holds} list={fields.data} failed={Boolean(fields.error)} onRetry={() => void fields.mutate()}
      />
      <CaseContentContext.Provider value={content}>
        <TemplatesPanel
          projectId={projectId} canEdit={engineer.holds} list={templates.data} fieldList={fields.data}
          failed={Boolean(templates.error)} onRetry={() => void templates.mutate()}
        />
      </CaseContentContext.Provider>
    </div>
  )
}
