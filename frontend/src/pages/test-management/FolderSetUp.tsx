/**
 * TM-6 — the first folders of a library, made from the suites or the feature
 * areas its test cases have. The report is read first (nothing is written);
 * the button then does what it says.
 */
import { useState } from 'react'
import useSWR from 'swr'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Table, Td, Th, Tr } from '@/components/ui/Table'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import { errorSentence } from '@/services/testCaseEditingService'
import { testCaseFoldersService } from '@/services/testCaseFoldersService'
import type { FolderSetUpSource } from '@/types/test-library'
import { formatNumber } from '@/utils/formatters'
import { SET_UP_CHECK_FAILED, SET_UP_FAILED, SET_UP_SOURCES, SET_UP_TEXT, SET_UP_TITLE, setUpDone, setUpLine, shownPath } from './folderModel'

export interface FolderSetUpProps {
  projectId: string
  onClose: () => void
  onDone: () => void
}

export default function FolderSetUp({ projectId, onClose, onDone }: FolderSetUpProps) {
  const [source, setSource] = useState<FolderSetUpSource>('suite')
  const [refusal, setRefusal] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const { data: report, error, isValidating } = useSWR(
    ['tm-folder-set-up', projectId, source],
    () => testCaseFoldersService.setUp(projectId, source, true),
    { revalidateOnFocus: false, revalidateOnReconnect: false, shouldRetryOnError: false },
  )
  const problem = refusal ?? (error ? errorSentence(error, SET_UP_CHECK_FAILED) : null)

  async function create() {
    setSaving(true)
    setRefusal(null)
    try {
      const done = await testCaseFoldersService.setUp(projectId, source, false)
      toast.success(setUpDone(done))
      onDone()
      onClose()
    } catch (failure) {
      setRefusal(errorSentence(failure, SET_UP_FAILED))
      setSaving(false)
    }
  }

  const nothing = !report || (report.cases === 0 && report.folders_new === 0)
  return (
    <InlineFormSection
      title={SET_UP_TITLE}
      titleId="tm-folder-set-up-title"
      onClose={onClose}
      canClose={!saving}
      busy={saving}
      dataAttributes={{ 'data-folder-set-up': '' }}
      footer={(
        <>
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="button" className="btn-primary inline-flex items-center gap-2" onClick={() => void create()} disabled={nothing || saving || isValidating}>
            {saving && <LoadingSpinner size="sm" />} Create folders
          </button>
        </>
      )}
    >
      <div className="flex flex-col gap-3">
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">{SET_UP_TEXT}</p>
        <fieldset className="m-0 flex flex-wrap gap-4 border-0 p-0 text-sm text-[var(--color-text)]">
          <legend className="sr-only">Create one folder for each of the</legend>
          {SET_UP_SOURCES.map((option) => (
            <label key={option.value} className="flex items-center gap-2">
              <input type="radio" name="tm-folder-source" checked={source === option.value} disabled={saving} onChange={() => { setSource(option.value); setRefusal(null) }} />
              {option.label}
            </label>
          ))}
        </fieldset>
        {problem && <p role="alert" className="m-0 text-sm text-[var(--ui-danger-ink)]">{problem}</p>}
        {!report && !problem && <LoadingSpinner size="sm" />}
        {report && (
          <>
            <p role="status" className="m-0 text-sm text-[var(--color-text)]" data-folder-set-up-line="">{setUpLine(report)}</p>
            {report.folders.length > 0 && (
              <div className="max-h-80 overflow-y-auto rounded-md border border-[var(--color-border)]">
                <Table density="dense">
                  <thead><tr><Th>Folder</Th><Th className="w-32">Folder is</Th><Th numeric className="w-28">Test cases</Th></tr></thead>
                  <tbody>
                    {report.folders.map((folder) => (
                      <Tr key={folder.path} interactive={false}>
                        <Td className="[overflow-wrap:anywhere]">{shownPath(folder.path)}</Td>
                        <Td>{folder.new ? 'New' : 'Already there'}</Td>
                        <Td numeric>{formatNumber(folder.cases)}</Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
              </div>
            )}
            {report.left_out.length > 0 && (
              <div className="text-xs text-[var(--color-text-muted)]" data-folder-left-out="">
                <p className="m-0 font-medium">Left out:</p>
                <ul className="m-0 mt-0.5 list-disc space-y-0.5 pl-4">
                  {report.left_out.map((entry) => (
                    <li key={entry.value} className="[overflow-wrap:anywhere]">
                      {entry.value} ({formatNumber(entry.cases)}): {entry.reason}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </div>
    </InlineFormSection>
  )
}
