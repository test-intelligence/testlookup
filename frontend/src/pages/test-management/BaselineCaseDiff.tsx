/** What changed in one case between two of its versions, read from the server when its row is opened (TM-3 V3). */
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useCaseVersionDiff } from '@/hooks/useTestManagement'
import { errorSentence } from '@/services/testCaseEditingService'
import CaseChangeList from './CaseChangeList'
import { toFieldChanges } from './baselinesModel'

export default function BaselineCaseDiff({ caseId, from, to }: { caseId: string; from: number; to: number }) {
  const { data, error } = useCaseVersionDiff(caseId, from, to)
  if (error) {
    return <p className="m-0 text-xs text-[var(--color-text-muted)]">{errorSentence(error, 'This difference could not be read.')}</p>
  }
  if (!data) return <LoadingSpinner size="sm" />
  const changes = toFieldChanges(data.changes)
  if (changes.length === 0) {
    return <p className="m-0 text-xs text-[var(--color-text-secondary)]">v{from} and v{to} read the same.</p>
  }
  return <CaseChangeList changes={changes} testId="baseline-case-diff" />
}
