/** TM-6 L1 — one folder of the project, chosen from a list of their full paths. */
import type { Ref } from 'react'
import type { TestCaseFolder } from '@/types/test-library'
import { shownPath } from './folderModel'

export interface FolderSelectProps {
  folders: readonly TestCaseFolder[]
  value: string
  onChange: (value: string) => void
  /** The entries before the folders, e.g. "No folder" with its value. */
  before: ReadonlyArray<{ value: string; label: string }>
  id?: string
  'aria-label'?: string
  className?: string
  disabled?: boolean
  selectRef?: Ref<HTMLSelectElement>
}

export default function FolderSelect({ folders, value, onChange, before, selectRef, className = 'input w-full', ...rest }: FolderSelectProps) {
  // A folder deleted since is still the value: it is listed, so that the control does not say something else.
  const gone = value !== '' && !before.some((entry) => entry.value === value) && !folders.some((folder) => folder.id === value)
  return (
    <select ref={selectRef} className={className} value={value} onChange={(event) => onChange(event.target.value)} {...rest}>
      {before.map((entry) => <option key={entry.value} value={entry.value}>{entry.label}</option>)}
      {folders.map((folder) => <option key={folder.id} value={folder.id}>{shownPath(folder.path)}</option>)}
      {gone && <option value={value}>Deleted folder</option>}
    </select>
  )
}
