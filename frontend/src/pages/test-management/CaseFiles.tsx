/** TM-6 L4 — the files of a test case, or of a version of it, to read. */
import type { TestCaseFile } from '@/types/test-library'
import { FileRow } from './StoredFiles'
import { readCaseFile } from './fileActions'

export default function CaseFiles({ files, labelClassName }: { files?: readonly TestCaseFile[] | null; labelClassName: string }) {
  if (!files?.length) return null
  return (
    <div data-case-files="">
      <p className={labelClassName}>Files</p>
      <ul aria-label="Files" className="m-0 list-none space-y-1 pl-0">
        {files.map((file) => <FileRow key={file.id} file={file} read={() => readCaseFile(file)} />)}
      </ul>
    </div>
  )
}
